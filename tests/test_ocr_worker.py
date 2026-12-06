import sqlite3

import pytest

from docmanager import db, ocr_worker, scanner, search, settings
from ocr_helpers import TESS, TEXTS, make_scanned_pdf, make_text_pdf, needs_tesseract


@pytest.fixture
def indexed(tmp_path):
    """A database file with a scanned PDF, a text PDF and a corrupt PDF, already scanned."""
    path = tmp_path / "ocr.db"
    conn = db.connect(path)
    root = tmp_path / "docs"
    root.mkdir()
    make_scanned_pdf(root / "scan.pdf", [TEXTS["de"]])
    make_text_pdf(root / "text.pdf", TEXTS["en"])
    (root / "broken.pdf").write_bytes(b"this is not a pdf")
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s',?)", (str(root),))
    conn.commit()
    scanner.scan_local_source(conn, 1)
    settings.set_value(conn, "ocr.tesseract_path", TESS)
    return path, conn, root


@needs_tesseract
def test_worker_end_to_end_search_and_failures(indexed):
    path, conn, root = indexed
    assert ocr_worker.counts(conn)["pending"] == 3
    assert ocr_worker.start(path, wait=True) == "started"
    st = ocr_worker.get_status()
    assert st["error"] is None and st["ocr_done"] == 1 and st["skipped"] == 1 and st["failed"] == 1
    rows = {r["name"]: r for r in conn.execute("SELECT * FROM documents")}
    assert rows["scan.pdf"]["ocr_status"] == "done" and rows["text.pdf"]["ocr_status"] == "skipped"
    assert rows["broken.pdf"]["ocr_status"] == "failed" and "Cannot open" in rows["broken.pdf"]["ocr_note"]
    # OCR text is searchable (diacritics folded, prefix match), also from the text layer
    assert [i["name"] for i in search.search_documents(conn, q="zahnarzt")["items"]] == ["scan.pdf"]
    assert [i["name"] for i in search.search_documents(conn, q="quarterly")["items"]] == ["text.pdf"]
    assert ocr_worker.requeue(conn) == 1  # a failed document can be queued again
    assert ocr_worker.counts(conn)["pending"] == 1


def test_worker_stops_cleanly_when_tesseract_missing(indexed):
    path, conn, _ = indexed
    settings.set_value(conn, "ocr.tesseract_path", r"C:\nope\tesseract.exe")
    ocr_worker.start(path, wait=True)
    assert "Tesseract not found" in ocr_worker.get_status()["error"]
    rows = {r["name"]: r["ocr_status"] for r in conn.execute("SELECT name, ocr_status FROM documents")}
    assert rows["scan.pdf"] == "pending"  # not marked failed: retried once Tesseract works
    assert rows["text.pdf"] == "skipped"  # the text PDF never needed Tesseract


def test_changed_file_during_ocr_is_not_overwritten(indexed):
    path, conn, root = indexed
    row = conn.execute("SELECT id, name, modified_at FROM documents WHERE name='text.pdf'").fetchone()
    conn.execute("UPDATE documents SET modified_at='2099-01-01T00:00:00+00:00' WHERE id=?", (row["id"],))
    conn.commit()
    ok = ocr_worker.store(conn, row["id"], row["modified_at"], row["name"], "done", "x", "stale", True)
    assert ok is False
    assert conn.execute("SELECT ocr_status FROM documents WHERE id=?", (row["id"],)).fetchone()[0] == "pending"


def test_disabled_and_already_running(indexed):
    path, conn, _ = indexed
    settings.set_value(conn, "ocr.enabled", False)
    assert ocr_worker.start(path) == "disabled"
    settings.set_value(conn, "ocr.enabled", True)
    assert ocr_worker._lock.acquire(blocking=False)
    try:
        assert ocr_worker.start(path) == "already_running"
    finally:
        ocr_worker._lock.release()


def test_ocr_settings_validation(conn):
    for key, bad in [("ocr.dpi", 50), ("ocr.dpi", True), ("ocr.max_pages", 0),
                     ("ocr.languages", []), ("ocr.languages", ["deu; rm"]),
                     ("ocr.auto_after_scan", "yes")]:
        with pytest.raises(ValueError):
            settings.set_value(conn, key, bad)
    settings.set_value(conn, "ocr.languages", ["deu", "eng"])
    settings.set_value(conn, "ocr.dpi", 200)


def test_migration_v2_moves_fts_rowids(tmp_path):
    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.executescript(db._SCHEMA_A + db.TAGS_DDL.format(name="tags") + ";" + db._SCHEMA_B)
    old.execute("INSERT INTO sources(type,name,root) VALUES('local','s','x')")
    for i, n in ((1, "alpha.pdf"), (2, "beta.pdf")):
        old.execute("INSERT INTO documents(id,source_id,path,name,size,first_seen_at) VALUES(?,1,?,?,1,'t')",
                    (i, n, n))
        old.execute("INSERT INTO documents_fts(doc_id,name,text) VALUES(?,?,?)", (i, n, ""))
    old.execute("INSERT INTO documents_fts(doc_id,name,text) VALUES(99,'orphan','')")  # no document
    old.execute("PRAGMA user_version = 1")
    old.commit()
    old.close()
    conn = db.connect(path)
    assert tuple(conn.execute("SELECT rowid, name FROM documents_fts ORDER BY rowid").fetchone()) == (1, "alpha.pdf")
    assert conn.execute("SELECT COUNT(*) FROM documents_fts").fetchone()[0] == 2  # orphan dropped
    assert [i["name"] for i in search.search_documents(conn, q="beta")["items"]] == ["beta.pdf"]
    assert {r["name"] for r in conn.execute("PRAGMA table_info(documents)")} >= {"ocr_note", "ocr_at"}
