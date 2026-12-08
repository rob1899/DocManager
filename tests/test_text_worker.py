import zipfile

import pytest

from docmanager import db, filetypes, ocr_worker, scanner, search, settings, text_worker
from ocr_helpers import TEXTS, make_scanned_pdf, make_text_pdf


def make_docx(path, text):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:t>{text}</w:t></w:document>")


@pytest.fixture
def indexed(tmp_path):
    """Scanned database with a Word file, a text file, a text PDF, a scanned PDF and an image."""
    path = tmp_path / "t.db"
    conn = db.connect(path)
    root = tmp_path / "docs"
    root.mkdir()
    make_docx(root / "letter.docx", "Kündigung Mietvertrag")
    (root / "notes.txt").write_text("einkaufsliste butter")
    make_text_pdf(root / "text.pdf", TEXTS["en"])
    make_scanned_pdf(root / "scan.pdf", [TEXTS["de"]])
    (root / "photo.png").write_bytes(b"not really a png")
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s',?)", (str(root),))
    conn.commit()
    scanner.scan_local_source(conn, 1)
    settings.set_value(conn, "ocr.tesseract_path", r"C:\nope\tesseract.exe")  # must not matter
    return path, conn


def rows(conn):
    return {r["name"]: r for r in conn.execute("SELECT * FROM documents")}


def source_root(conn):
    return scanner.Path(conn.execute("SELECT root FROM sources").fetchone()[0])


def test_text_queue_reads_stored_text_without_tesseract(indexed):
    path, conn = indexed
    assert text_worker.counts(conn)["pending"] == 4  # everything but the image
    assert text_worker.start(path, wait=True, then_ocr=False) == "started"
    r = rows(conn)
    for name in ("letter.docx", "notes.txt", "text.pdf"):
        assert r[name]["text_status"] == "done", name
        assert r[name]["ocr_status"] == "skipped"  # complete text: Tesseract has nothing to do
    assert r["scan.pdf"]["text_status"] == "skipped" and "need OCR" in r["scan.pdf"]["text_note"]
    assert r["scan.pdf"]["ocr_status"] == "pending"  # left for the OCR queue
    assert r["photo.png"]["text_status"] == "skipped" and r["photo.png"]["ocr_status"] == "skipped"
    found = lambda q: [i["name"] for i in search.search_documents(conn, q=q)["items"]]
    assert found("kündigung") == ["letter.docx"] and found("kuendigung") == []
    assert found("butter") == ["notes.txt"] and found("quarterly") == ["text.pdf"]
    assert ocr_worker.get_status()["running"] is False  # Tesseract never started
    assert text_worker.get_status()["done"] == 3


def test_ocr_starts_only_after_the_text_queue_finished(indexed, monkeypatch):
    path, conn = indexed
    seen = []
    monkeypatch.setattr(ocr_worker, "start",
                        lambda p, wait=False: seen.append(text_worker.get_status()["running"]) or "started")
    text_worker.start(path, wait=True)
    assert seen == [False]  # called once, when the text queue was no longer running
    text_worker.start(path, wait=True, then_ocr=False)
    assert seen == [False]  # then_ocr=False: no second call


def test_ocr_text_is_not_replaced_by_text_queue_result(indexed):
    path, conn = indexed
    r = rows(conn)["letter.docx"]
    conn.execute("UPDATE documents SET ocr_status='done' WHERE id=?", (r["id"],))
    conn.commit()
    assert text_worker.store(conn, r["id"], r["modified_at"], r["name"], "done", "x", "ersatztext", True)
    assert search.search_documents(conn, q="ersatztext")["items"] == []


def test_changed_file_is_not_overwritten(indexed):
    path, conn = indexed
    r = rows(conn)["notes.txt"]
    conn.execute("UPDATE documents SET modified_at='2099-01-01T00:00:00+00:00' WHERE id=?", (r["id"],))
    conn.commit()
    assert text_worker.store(conn, r["id"], r["modified_at"], r["name"], "done", "x", "stale", True) is False
    assert rows(conn)["notes.txt"]["text_status"] == "pending"


def test_broken_and_missing_files_fail_individually(indexed):
    path, conn = indexed
    root = source_root(conn)
    (root / "letter.docx").write_bytes(b"not a zip")
    (root / "notes.txt").unlink()
    text_worker.start(path, wait=True, then_ocr=False)
    r = rows(conn)
    assert r["letter.docx"]["text_status"] == "failed" and "Cannot read" in r["letter.docx"]["text_note"]
    assert r["notes.txt"]["text_status"] == "failed"
    assert r["text.pdf"]["text_status"] == "done"  # the rest of the queue still ran
    assert text_worker.requeue_failed(conn) == 2
    assert text_worker.counts(conn)["pending"] == 2


def test_disabled_and_already_running(indexed):
    path, conn = indexed
    settings.set_value(conn, "ocr.enabled", False)
    assert text_worker.start(path) == "disabled"
    settings.set_value(conn, "ocr.enabled", True)
    assert text_worker._lock.acquire(blocking=False)
    try:
        assert text_worker.start(path) == "already_running"
    finally:
        text_worker._lock.release()


def test_changed_file_is_queued_again(indexed):
    path, conn = indexed
    text_worker.start(path, wait=True, then_ocr=False)
    (source_root(conn) / "notes.txt").write_text("brand new content that is longer")
    scanner.scan_local_source(conn, 1)
    assert rows(conn)["notes.txt"]["text_status"] == "pending"


def test_v5_migration_backfills_text_queue(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("PRAGMA user_version = 4")
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s','C:/x')")
    data = [("a.docx", "pending", None), ("b.pdf", "done", None),
            ("c.png", "skipped", filetypes.ON_DEMAND_NOTE),
            ("d.docx", "skipped", filetypes.ON_DEMAND_NOTE), ("e.xyz", "skipped", None),
            ("f.pdf", "pending", None)]
    for n, s, note in data:
        conn.execute("INSERT INTO documents(source_id, path, name, size, first_seen_at, ocr_status, ocr_note) "
                     "VALUES(1, ?, ?, 1, 'x', ?, ?)", ("C:/x/" + n, n, s, note))
    conn.commit()
    conn.close()
    r = rows(db.connect(path))
    assert [r[n]["text_status"] for n in ("a.docx", "d.docx", "f.pdf")] == ["pending"] * 3
    assert r["b.pdf"]["text_status"] == "done" and r["b.pdf"]["text_note"] == "covered by OCR"
    assert r["c.png"]["text_status"] == "skipped" and r["e.xyz"]["text_status"] == "skipped"
    assert r["d.docx"]["ocr_note"] == filetypes.NO_OCR_NOTE  # relabelled
    assert r["c.png"]["ocr_note"] == filetypes.ON_DEMAND_NOTE  # images keep "on demand"
    assert r["f.pdf"]["ocr_status"] == "pending"


def test_office_lock_files_are_not_scanned(indexed):
    path, conn = indexed
    (source_root(conn) / "~$letter.docx").write_bytes(b"x" * 162)
    scanner.scan_local_source(conn, 1)
    assert "~$letter.docx" not in rows(conn)


def test_cloud_file_gets_one_retry_at_the_back_then_fails(indexed, monkeypatch):
    path, conn = indexed
    calls = []
    real = text_worker.extract.extract_text_only

    def flaky(p, cfg, stop):
        calls.append(p.rsplit("\\", 1)[-1])
        if p.endswith(("letter.docx", "notes.txt")):
            raise RuntimeError("still downloading")
        return real(p, cfg, stop)

    monkeypatch.setattr(text_worker.extract, "extract_text_only", flaky)
    monkeypatch.setattr(text_worker.scanner, "is_cloud_placeholder", lambda st: True)
    text_worker.start(path, wait=True, then_ocr=False)
    r = rows(conn)
    assert calls.count("letter.docx") == 2 and calls.count("notes.txt") == 2  # once more, at the end
    assert calls[-2:] == ["letter.docx", "notes.txt"] or calls[-2:] == ["notes.txt", "letter.docx"]
    assert r["letter.docx"]["text_status"] == "failed" and r["notes.txt"]["text_status"] == "failed"
    assert r["text.pdf"]["text_status"] == "done"
    assert text_worker.get_status()["retried"] == 2 and text_worker.get_status()["failed"] == 2


def test_cloud_file_that_works_on_the_retry_succeeds(indexed, monkeypatch):
    path, conn = indexed
    real = text_worker.extract.extract_text_only
    seen = []

    def once(p, cfg, stop):
        if p.endswith("notes.txt") and not seen:
            seen.append(1)
            raise OSError(22, "Invalid argument")
        return real(p, cfg, stop)

    monkeypatch.setattr(text_worker.extract, "extract_text_only", once)
    monkeypatch.setattr(text_worker.scanner, "is_cloud_placeholder", lambda st: True)
    text_worker.start(path, wait=True, then_ocr=False)
    assert rows(conn)["notes.txt"]["text_status"] == "done"
    assert text_worker.get_status()["failed"] == 0
