import logging

from docmanager import console, db, ocr_worker, scan_service, settings


def test_scan_and_ocr_log_file_names(tmp_path, caplog):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "invoice März.txt").write_text("hello world, this is a test invoice")
    path = tmp_path / "t.db"
    conn = db.connect(path)
    conn.execute("INSERT INTO sources(name, type, root, enabled) VALUES('docs', 'local', ?, 1)",
                 (str(root),))
    conn.commit()
    settings.set_value(conn, "ocr.auto_after_scan", False)
    settings.set_value(conn, "ocr.auto_extensions", [".txt"])  # .txt is on demand by default
    conn.close()
    caplog.set_level(logging.INFO, logger="docmanager")

    scan_service.run_sync(path, "manual")
    assert ocr_worker.start(path, wait=True) == "started"

    lines = [r.getMessage() for r in caplog.records if r.name == "docmanager"]
    assert any(l.startswith("SCAN") and "new" in l and "invoice März.txt" in l for l in lines)
    assert any(l.startswith("OCR") and "working" in l and "invoice März.txt" in l for l in lines)
    assert any(l.startswith("OCR") and "finished" in l for l in lines)


def test_setup_is_idempotent():
    logger = logging.getLogger("docmanager")
    before = list(logger.handlers)
    try:
        console.setup()
        console.setup()
        assert len(logger.handlers) == len(before) + 1
    finally:
        logger.handlers[:] = before
        logger.propagate = True
