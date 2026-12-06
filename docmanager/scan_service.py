"""Runs scans in the background (one at a time) and implements the once-per-day auto scan."""
import threading
from datetime import date, datetime, timezone

from . import backup, console, db, scanner, settings, text_worker

_lock = threading.Lock()
_status = {"running": False, "trigger": None, "started_at": None,
           "finished_at": None, "results": None, "error": None, "backup_error": None}


def get_status() -> dict:
    return dict(_status)


def scan_all(conn, source_ids=None) -> dict:
    """Scan every enabled local source (or only `source_ids`, enabled or not).

    A failing source is reported, not fatal."""
    results = {}
    if source_ids:
        marks = ",".join("?" * len(source_ids))
        rows = conn.execute(f"SELECT id, name FROM sources WHERE type = 'local' AND id IN ({marks}) "
                            "ORDER BY id", list(source_ids)).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, name FROM sources WHERE enabled = 1 AND type = 'local' ORDER BY id").fetchall()
    for src in rows:
        try:
            results[src["name"]] = scanner.scan_local_source(conn, src["id"])
        except (OSError, ValueError) as exc:
            conn.rollback()
            results[src["name"]] = {"error": str(exc)}
            console.info("SCAN", f"ERROR    {src['name']}: {exc}")
    return results


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _execute(db_path, trigger, source_ids=None) -> None:
    """Run a scan. The caller must hold _lock; it is released here."""
    _status.update(running=True, trigger=trigger, started_at=_now(),
                   finished_at=None, results=None, error=None, backup_error=None)
    auto_ocr = auto_backup = False
    try:
        conn = db.open_conn(db_path)
        try:
            _status["results"] = scan_all(conn, source_ids)
            auto_ocr = settings.get(conn, "ocr.auto_after_scan")
            auto_backup = trigger == "auto" and settings.get(conn, "backup.auto_after_scan")
        finally:
            conn.close()
    except Exception as exc:  # keep the app alive whatever goes wrong in a background scan
        _status["error"] = f"{type(exc).__name__}: {exc}"
        console.info("SCAN", f"ERROR    {_status['error']}")
    finally:
        _status.update(running=False, finished_at=_now())
        _lock.release()
    if auto_backup and _status["error"] is None:  # daily backup of the freshly scanned state
        try:
            backup.run_backup(db_path)
        except Exception as exc:  # a failed backup must never block OCR or crash the app
            _status["backup_error"] = f"{type(exc).__name__}: {exc}"
            console.info("BACKUP", f"ERROR    {_status['backup_error']}")
    if auto_ocr:  # new and changed documents: read text first, then OCR what is left
        text_worker.start(db_path)


def start(db_path, trigger="manual", source_ids=None) -> bool:
    """Start a scan in a background thread. False if one is already running."""
    if not _lock.acquire(blocking=False):
        return False
    threading.Thread(target=_execute, args=(db_path, trigger, source_ids), daemon=True).start()
    return True


def run_sync(db_path, trigger="manual") -> bool:
    if not _lock.acquire(blocking=False):
        return False
    _execute(db_path, trigger)
    return True


def maybe_auto_scan(db_path) -> bool:
    """Scan once on the first app start of each calendar day (if enabled)."""
    conn = db.open_conn(db_path)
    try:
        enabled = settings.get(conn, "scan.auto_daily")
        last = settings.get(conn, "scan.last_auto_date")
    finally:
        conn.close()
    today = date.today().isoformat()
    if not enabled or last == today:
        return False
    if not run_sync(db_path, "auto"):
        return False
    if _status["error"] is None:  # a crashed scan is retried on the next start
        conn = db.open_conn(db_path)
        try:
            settings.set_value(conn, "scan.last_auto_date", today)
        finally:
            conn.close()
    return True
