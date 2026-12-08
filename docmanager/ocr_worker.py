"""Background OCR worker: one thread, one document at a time, stoppable, resumable."""
import os
import threading
from datetime import datetime, timezone

from . import console, db, fts, ocr, scanner, settings

_lock = threading.Lock()
_stop = threading.Event()
_status = {"running": False, "current": None, "processed": 0, "ocr_done": 0, "skipped": 0,
           "failed": 0, "left_cloud": 0, "retried": 0, "waiting_for_tesseract": 0, "error": None,
           "started_at": None, "finished_at": None, "stopping": False}


def get_status() -> dict:
    return dict(_status)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def store(conn, doc_id, expected_modified, name, status, note, text, has_layer) -> bool:
    """Save a result unless the file changed meanwhile (then it stays pending for a re-run)."""
    cur = conn.execute(
        "UPDATE documents SET ocr_status=?, ocr_note=?, ocr_at=?, has_text_layer=? "
        "WHERE id=? AND modified_at IS ?",
        (status, note[:500], _now(), None if has_layer is None else int(has_layer),
         doc_id, expected_modified))
    if cur.rowcount == 0:
        conn.rollback()
        return False
    if text is not None:
        fts.set_text(conn, doc_id, name, text[:ocr.MAX_TEXT_CHARS])
    conn.commit()
    return True


def _process(conn, cfg, row, deferred=None) -> None:
    """OCR one document. A cloud file that fails is appended to `deferred` (if given) and stays
    pending, so it gets one more try at the end of the run; without `deferred` it is marked failed."""
    doc_id, path, name = row["id"], row["path"], row["name"]
    cloud = False
    try:
        if not os.path.isfile(path):
            store(conn, doc_id, row["modified_at"], name, "failed", "file not found", None, None)
            _status["failed"] += 1
            console.info("OCR", f"FAILED   {name}: file not found")
            return
        cloud = scanner.is_cloud_placeholder(os.stat(path))  # before opening: that may download it
        if not cfg.download_placeholders and cloud:
            _status["left_cloud"] += 1  # stays pending until the file is available offline
            console.info("OCR", f"cloud    {name} (not available offline, left pending)")
            return
        console.info("OCR", f"working  {name}")
        res = ocr.extract(path, cfg, _stop)
        if store(conn, doc_id, row["modified_at"], name, res.status, res.note,
                 res.text, res.has_text_layer):
            _status["ocr_done" if res.status == "done" else "skipped"] += 1
            console.info("OCR", f"{res.status:<8} {name}" + (f"  ({res.note})" if res.note else ""))
    except ocr.Stopped:
        raise
    except ocr.OcrUnavailable as exc:
        # Leave the document pending (retried once Tesseract works) but keep going: documents
        # with a text layer or plain text further down the queue do not need Tesseract.
        _status["error"] = str(exc)
        _status["waiting_for_tesseract"] += 1
        console.info("OCR", f"waiting  {name}: {exc}")
    except Exception as exc:  # one broken file must not stop the queue
        conn.rollback()
        note = f"{type(exc).__name__}: {exc}"
        if deferred is not None and cloud:
            deferred.append(row)  # still downloading? try again after the rest of the queue
            _status["retried"] += 1
            console.info("OCR", f"retry    {name}: {note} (cloud file, one more try at the end)")
            return
        store(conn, doc_id, row["modified_at"], name, "failed", note, None, None)
        _status["failed"] += 1
        console.info("OCR", f"FAILED   {name}: {note}")


def _run(db_path) -> None:
    """Process pending documents. The caller must hold _lock; it is released here."""
    _stop.clear()
    _status.update(running=True, current=None, processed=0, ocr_done=0, skipped=0, failed=0,
                   left_cloud=0, retried=0, waiting_for_tesseract=0, error=None,
                   started_at=_now(), finished_at=None, stopping=False)
    try:
        conn = db.open_conn(db_path)
        try:
            cfg = ocr.load_config(conn)
            last_id = 0  # ascending cursor: each document is attempted once per run
            deferred = []  # cloud files that failed once: second and last try at the back
            while not _stop.is_set():
                row = conn.execute(
                    "SELECT d.id, d.path, d.name, d.modified_at FROM documents d "
                    "WHERE d.status = 'active' AND d.ocr_status = 'pending' AND d.id > ? "
                    "ORDER BY d.id LIMIT 1", (last_id,)).fetchone()
                if row is None:
                    break
                last_id = row["id"]
                _status["current"] = row["name"]
                _process(conn, cfg, row, deferred)
                _status["processed"] += 1
            for row in deferred:
                if _stop.is_set():
                    break  # still pending: picked up by the next run
                _status["current"] = row["name"]
                _process(conn, cfg, row)
        finally:
            conn.close()
    except ocr.Stopped:
        pass
    except Exception as exc:
        _status["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        console.info("OCR", "finished " + ", ".join(
            f"{_status[k]} {k}" for k in ("processed", "ocr_done", "skipped", "failed")))
        _status.update(running=False, current=None, finished_at=_now(), stopping=False)
        _lock.release()


def start(db_path, wait=False) -> str:
    """Start the worker. Returns 'started', 'already_running' or 'disabled'."""
    conn = db.open_conn(db_path)
    try:
        if not settings.get(conn, "ocr.enabled"):
            return "disabled"
    finally:
        conn.close()
    if not _lock.acquire(blocking=False):
        return "already_running"
    if wait:
        _run(db_path)
    else:
        threading.Thread(target=_run, args=(db_path,), daemon=True).start()
    return "started"


def stop() -> bool:
    if not _status["running"]:
        return False
    _stop.set()
    _status["stopping"] = True
    return True


def counts(conn) -> dict:
    out = {"pending": 0, "done": 0, "skipped": 0, "failed": 0}
    for r in conn.execute("SELECT ocr_status, COUNT(*) n FROM documents "
                          "WHERE status = 'active' GROUP BY ocr_status"):
        out[r["ocr_status"]] = r["n"]
    return out


def requeue(conn, document_ids=None) -> int:
    """Mark documents pending again: the given ones (any state) or, by default, all failed."""
    if document_ids:
        total = 0
        ids = list(dict.fromkeys(document_ids))
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            total += conn.execute(
                f"UPDATE documents SET ocr_status='pending', ocr_note=NULL WHERE status='active' "
                f"AND id IN ({','.join('?' * len(chunk))})", chunk).rowcount
    else:
        total = conn.execute("UPDATE documents SET ocr_status='pending', ocr_note=NULL "
                             "WHERE status='active' AND ocr_status='failed'").rowcount
    conn.commit()
    return total
