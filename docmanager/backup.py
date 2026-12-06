"""Database backups: a consistent timestamped copy, optionally mirrored to a second folder."""
import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import console, db, settings

PREFIX, SUFFIX = "docmanager-", ".db"


def default_dir(db_path) -> Path:
    """Used when no local backup folder is configured: 'backups' next to the database."""
    return Path(db_path or db.DEFAULT_DB_PATH).resolve().parent / "backups"


def _prune(folder: Path, keep: int) -> int:
    files = sorted(p for p in folder.glob(f"{PREFIX}*{SUFFIX}") if p.is_file())  # names sort by time
    old = files[:-keep] if keep > 0 else []
    for p in old:
        p.unlink(missing_ok=True)
    return len(old)


def _copy_atomic(src: Path, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / src.name
    tmp = folder / (src.name + ".part")
    shutil.copy2(src, tmp)
    os.replace(tmp, final)
    return final


def run_backup(db_path=None) -> dict:
    """Back up the database. Returns {'files': [...], 'pruned': n, 'errors': [...], 'at': iso}.

    The local copy is mandatory (its failure raises); a failing mirror folder is only reported,
    because cloud mirrors can be offline."""
    if str(db_path) == ":memory:":
        raise ValueError("An in-memory database cannot be backed up")
    conn = db.open_conn(db_path)
    try:
        cfg = settings.get_all(conn)
        local = Path(cfg["backup.local_dir"].strip() or default_dir(db_path))
        mirror = cfg["backup.gdrive_folder"].strip()
        keep = cfg["backup.retention"]
        local.mkdir(parents=True, exist_ok=True)
        name = f"{PREFIX}{datetime.now().strftime('%Y%m%d-%H%M%S')}{SUFFIX}"
        final, tmp = local / name, local / (name + ".part")
        dest = sqlite3.connect(str(tmp))
        try:
            conn.backup(dest)  # consistent even while the app writes (WAL mode)
        finally:
            dest.close()
        os.replace(tmp, final)
    finally:
        conn.close()

    result = {"files": [str(final)], "pruned": _prune(local, keep), "errors": [],
              "at": datetime.now().isoformat(timespec="seconds")}
    if mirror:
        try:
            result["files"].append(str(_copy_atomic(final, Path(mirror))))
            result["pruned"] += _prune(Path(mirror), keep)
        except OSError as exc:
            result["errors"].append(f"Mirror folder: {exc}")
    for f in result["files"]:
        console.info("BACKUP", f"written  {f}")
    for e in result["errors"]:
        console.info("BACKUP", f"WARNING  {e}")
    conn = db.open_conn(db_path)
    try:
        settings.set_value(conn, "backup.last", f"{result['at']} ({len(result['files'])} copies)"
                           + (f" - {result['errors'][0]}" if result["errors"] else ""))
    finally:
        conn.close()
    return result
