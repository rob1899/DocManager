"""Background text worker: reads text that is stored in files (PDF text layers, Word, Excel, plain
text). Never calls Tesseract. Afterwards it starts the OCR worker for what still needs OCR."""
import os
import threading
from datetime import datetime, timezone

from . import console, db, extract, fts, ocr, ocr_worker, scanner, settings

_lock = threading.Lock()
_stop = threading.Event()
_status = {"running": False, "current": None, "processed": 0, "done": 0, "skipped": 0,
           "failed": 0, "needs_ocr": 0, "left_cloud": 0, "retried": 0, "started_at": None,
           "finished_at": None, "stopping": False}


def get_status() -> dict:
    return dict(_status)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def store(conn, doc_id, expected_modified, name, status, note, text, has_layer,
          needs_ocr=False) -> bool:
    """Save a result unless the file changed meanwhile (then it stays pending for a re-run)."""
    cur = conn.execute(
        "UPDATE documents SET text_status=?, text_note=?, has_text_layer=? "
        "WHERE id=? AND modified_at IS ?",
        (status, note[:500], None if has_layer is None else int(has_layer), doc_id,
         expected_modified))
    if cur.rowcount == 0:
        conn.rollback()
        return False
    if status == "done" and not needs_ocr:  # a complete text layer: Tesseract has nothing to do
        conn.execute("UPDATE documents SET ocr_status='skipped', ocr_note=? "
                     "WHERE id=? AND ocr_status='pending'", (note[:500], doc_id))
    ocr_done = conn.execute("SELECT ocr_status = 'done' FROM documents WHERE id=?",
                            (doc_id,)).fetchone()[0]
    if text is not None and not ocr_done:  # never replace the fuller text Tesseract produced
        fts.set_text(conn, doc_id, name, text[:ocr.MAX_TEXT_CHARS])
    conn.commit()
    return True


def requeue_failed(conn) -> int:
    n = conn.execute("UPDATE documents SET text_status='pending', text_note=NULL "
                     "WHERE status='active' AND text_status='failed'").rowcount
    conn.commit()
    return n


def _process(conn, cfg, row, deferred=None) -> None:
    """Read one document. A cloud file that fails is appended to `deferred` (if given) and stays
    pending, so it gets one more try at the end of the run; without `deferred` it is marked failed."""
    doc_id, path, name = row["id"], row["path"], row["name"]
    cloud = False
    try:
        if not os.path.isfile(path):
            store(conn, doc_id, row["modified_at"], name, "failed", "file not found", None, None)
            _status["failed"] += 1
            console.info("TEXT", f"FAILED   {name}: file not found")
            return
        cloud = scanner.is_cloud_placeholder(os.stat(path))  # before opening: that may download it
        if not cfg.download_placeholders and cloud:
            _status["left_cloud"] += 1  # stays pending until the file is available offline
            console.info("TEXT", f"cloud    {name} (not available offline, left pending)")
            return
        console.info("TEXT", f"working  {name}")
        res = extract.extract_text_only(path, cfg, _stop)
        if store(conn, doc_id, row["modified_at"], name, res.status, res.note, res.text,
                 res.has_text_layer, res.needs_ocr):
            _status["done" if res.status == "done" else "skipped"] += 1
            _status["needs_ocr"] += int(res.needs_ocr)
            console.info("TEXT", f"{res.status:<8} {name}  ({res.note})")
    except ocr.Stopped:
        raise
    except Exception as exc:  # one broken file must not stop the queue
        conn.rollback()
        note = f"{type(exc).__name__}: {exc}"
        if deferred is not None and cloud:
            deferred.append(row)  # still downloading? try again after the rest of the queue
            _status["retried"] += 1
            console.info("TEXT", f"retry    {name}: {note} (cloud file, one more try at the end)")
            return
        store(conn, doc_id, row["modified_at"], name, "failed", note, None, None)
        _status["failed"] += 1
        console.info("TEXT", f"FAILED   {name}: {note}")


def _run(db_path, then_ocr) -> None:
    """Process pending documents. The caller must hold _lock; it is released here."""
    _stop.clear()
    _status.update(running=True, current=None, processed=0, done=0, skipped=0, failed=0,
                   needs_ocr=0, left_cloud=0, retried=0, started_at=_now(), finished_at=None,
                   stopping=False)
    try:
        conn = db.open_conn(db_path)
        try:
            cfg = ocr.load_config(conn)
            last_id = 0  # ascending cursor: each document is attempted once per run
            deferred = []  # cloud files that failed once: second and last try at the back
            while not _stop.is_set():
                row = conn.execute(
                    "SELECT id, path, name, modified_at FROM documents "
                    "WHERE status = 'active' AND text_status = 'pending' AND id > ? "
                    "ORDER BY id LIMIT 1", (last_id,)).fetchone()
                if row is None:
                    break
                last_id = row["id"]
                _status["current"] = row["name"]
                _process(conn, cfg, row, deferred)
                _status["processed"] += 1
                if _status["processed"] % 200 == 0:
                    console.info("TEXT", f"progress {_status['processed']} documents so far")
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
        console.info("TEXT", f"ERROR    {type(exc).__name__}: {exc}")
    finally:
        stopped = _stop.is_set()
        console.info("TEXT", "finished " + ", ".join(
            f"{_status[k]} {k}" for k in ("processed", "done", "skipped", "failed", "needs_ocr")))
        _status.update(running=False, current=None, finished_at=_now(), stopping=False)
        _lock.release()
    if then_ocr and not stopped:  # OCR strictly after the text queue
        ocr_worker.start(db_path)


def start(db_path, wait=False, then_ocr=True) -> str:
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
        _run(db_path, then_ocr)
    else:
        threading.Thread(target=_run, args=(db_path, then_ocr), daemon=True).start()
    return "started"


def stop() -> bool:
    if not _status["running"]:
        return False
    _stop.set()
    _status["stopping"] = True
    return True


def counts(conn) -> dict:
    out = {"pending": 0, "done": 0, "skipped": 0, "failed": 0}
    for r in conn.execute("SELECT text_status, COUNT(*) n FROM documents "
                          "WHERE status = 'active' GROUP BY text_status"):
        out[r["text_status"]] = r["n"]
    return out
