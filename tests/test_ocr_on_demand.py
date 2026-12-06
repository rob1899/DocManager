import json

from docmanager import db, filetypes, ocr_worker, scanner, settings


def make_source(conn, root):
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s',?)", (str(root),))
    conn.commit()


def status_of(conn):
    return {r["name"]: (r["ocr_status"], r["ocr_note"]) for r in conn.execute("SELECT * FROM documents")}


def test_only_pdfs_are_queued_by_default(conn, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    for n in ("a.pdf", "B.PDF", "c.docx", "d.png", "e.txt"):
        (root / n).write_bytes(b"x")
    make_source(conn, root)
    scanner.scan_local_source(conn, 1)
    st = status_of(conn)
    assert st["a.pdf"][0] == "pending" and st["B.PDF"][0] == "pending"
    assert st["d.png"] == ("skipped", scanner.ON_DEMAND_NOTE)  # images: Tesseract only on demand
    for n in ("c.docx", "e.txt"):  # stored text: read by the text queue, Tesseract not needed
        assert st[n] == ("skipped", filetypes.NO_OCR_NOTE)
    texts = {r["name"]: r["text_status"] for r in conn.execute("SELECT name, text_status FROM documents")}
    assert texts == {"a.pdf": "pending", "B.PDF": "pending", "c.docx": "pending",
                     "d.png": "skipped", "e.txt": "pending"}


def test_setting_widens_the_automatic_types_and_changed_files_follow_it(conn, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "d.png").write_bytes(b"x")
    make_source(conn, root)
    settings.set_value(conn, "ocr.auto_extensions", [".pdf", ".png"])
    scanner.scan_local_source(conn, 1)
    assert status_of(conn)["d.png"][0] == "pending"
    settings.set_value(conn, "ocr.auto_extensions", [".pdf"])
    (root / "d.png").write_bytes(b"changed content")  # a changed file is re-evaluated
    scanner.scan_local_source(conn, 1)
    assert status_of(conn)["d.png"] == ("skipped", scanner.ON_DEMAND_NOTE)


def test_on_demand_requeue_processes_a_non_pdf(conn, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "note.txt").write_text("quarterly invoice")
    make_source(conn, root)
    scanner.scan_local_source(conn, 1)
    doc_id = conn.execute("SELECT id FROM documents").fetchone()[0]
    assert ocr_worker.counts(conn)["pending"] == 0
    assert ocr_worker.requeue(conn, [doc_id]) == 1
    row = conn.execute("SELECT ocr_status, ocr_note FROM documents").fetchone()
    assert (row[0], row[1]) == ("pending", None)


def test_v4_migration_demotes_only_untouched_pending_non_pdfs(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("PRAGMA user_version = 3")
    conn.execute("INSERT INTO sources(type,name,root) VALUES('local','s','C:/x')")
    rows = [("a.pdf", "pending", None), ("b.docx", "pending", None), ("noext", "pending", None),
            ("c.docx", "done", "2026-01-01"), ("d.docx", "failed", "2026-01-01"),
            ("e.docx", "pending", "2026-01-01")]  # pending again after a change: keeps its turn
    for n, s, at in rows:
        conn.execute("INSERT INTO documents(source_id, path, name, size, first_seen_at, ocr_status, ocr_at) "
                     "VALUES(1, ?, ?, 1, 'x', ?, ?)", ("C:/x/" + n, n, s, at))
    conn.commit()
    conn.close()
    conn = db.connect(path)
    st = status_of(conn)
    assert st["a.pdf"][0] == "pending"
    assert st["b.docx"] == ("skipped", filetypes.NO_OCR_NOTE)  # v4 demotion, then relabelled by v5
    assert st["noext"][0] == "skipped"
    assert st["c.docx"][0] == "done" and st["d.docx"][0] == "failed" and st["e.docx"][0] == "pending"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()
