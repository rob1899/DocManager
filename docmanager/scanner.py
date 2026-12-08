import hashlib
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path

from . import autotags, console, filetypes, fts, settings

# Windows attributes of cloud placeholders (OneDrive / Drive "files on demand"): reading such a
# file downloads it, so they are recorded without a content hash.
_PLACEHOLDER = 0x400000 | 0x40000 | 0x1000  # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE


LOCK_PREFIX = "~$"  # Word / Excel / LibreOffice owner files, ignored by the scan
COMMIT_EVERY = 100  # new files per commit; deletions are only decided after the full walk
ON_DEMAND_NOTE = filetypes.ON_DEMAND_NOTE


def ocr_initial(name: str, auto_exts) -> tuple:
    """(ocr_status, ocr_note) for a new or changed file: Tesseract only for the automatic types."""
    ext = Path(name).suffix.lower()
    if ext in auto_exts:
        return "pending", None
    if ext in filetypes.TEXT_EXTENSIONS:
        return "skipped", filetypes.NO_OCR_NOTE  # text is read directly by the text queue
    if ext in filetypes.IMAGE_EXTENSIONS:
        return "skipped", filetypes.ON_DEMAND_NOTE
    return "skipped", filetypes.UNSUPPORTED_NOTE


def text_initial(name: str) -> tuple:
    """(text_status, text_note): files that store text are read by the text queue."""
    if Path(name).suffix.lower() in filetypes.TEXT_EXTENSIONS:
        return "pending", None
    return "skipped", filetypes.UNSUPPORTED_NOTE


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path, chunk=1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def is_cloud_placeholder(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & _PLACEHOLDER)


def _hash_unless_placeholder(fp, st):
    return None if is_cloud_placeholder(st) else sha256_file(fp)


def _raise(err):
    raise err


def _walk(root: Path, extensions):
    """Yield matching files. Any unreadable folder aborts the scan, so that files in it are
    never mistaken for deleted ones."""
    exts = {e.lower() for e in extensions}
    for dirpath, _dirs, files in os.walk(root, onerror=_raise):
        for fname in files:
            if fname.startswith(LOCK_PREFIX):
                continue  # Office lock file of an open document: a few bytes, never real content
            if Path(fname).suffix.lower() in exts:
                yield Path(dirpath) / fname


def _move_key(content_hash, name, size):
    if content_hash:
        return ("hash", content_hash, size)
    return ("name", name.lower(), size)  # unhashed placeholders: match on name and size


def scan_local_source(conn, source_id: int) -> dict:
    """Scan a local source. Detects new, changed, moved and deleted files."""
    src = conn.execute("SELECT * FROM sources WHERE id = ? AND type = 'local'",
                       (source_id,)).fetchone()
    if src is None:
        raise ValueError(f"No local source with id {source_id}")
    root = Path(src["root"])
    if not root.is_dir():
        raise FileNotFoundError(f"Source root not found: {root}")
    stats = {"new": 0, "changed": 0, "moved": 0, "deleted": 0, "restored": 0}
    roots = settings.get(conn, "location.roots")
    loc_color = settings.get(conn, "tags.location_color")
    auto_exts = {e.lower() for e in settings.get(conn, "ocr.auto_extensions")}

    known = {r["path"]: r for r in conn.execute(
        "SELECT * FROM documents WHERE source_id = ?", (source_id,))}
    seen, new_files = set(), []
    console.info("SCAN", f"start    {root}")

    for fp in _walk(root, settings.get(conn, "scan.extensions")):
        path = str(fp)
        seen.add(path)
        st = fp.stat()
        modified = _iso(st.st_mtime)
        rec = known.get(path)
        if rec is None:
            new_files.append((path, fp, st))
        elif rec["size"] != st.st_size or rec["modified_at"] != modified:
            ocr_status, ocr_note = ocr_initial(fp.name, auto_exts)
            text_status, text_note = text_initial(fp.name)
            conn.execute(
                "UPDATE documents SET size=?, modified_at=?, content_hash=?, "
                "ocr_status=?, ocr_note=?, text_status=?, text_note=?, status='active' WHERE id=?",
                (st.st_size, modified, _hash_unless_placeholder(fp, st), ocr_status, ocr_note,
                 text_status, text_note, rec["id"]))
            stats["changed"] += 1
            console.info("SCAN", f"changed  {fp.name}")
        else:
            if rec["status"] == "deleted":
                conn.execute("UPDATE documents SET status='active' WHERE id=?", (rec["id"],))
                stats["restored"] += 1
                console.info("SCAN", f"restored {fp.name}")
            if rec["content_hash"] is None and not is_cloud_placeholder(st):
                conn.execute("UPDATE documents SET content_hash=? WHERE id=?",
                             (sha256_file(fp), rec["id"]))  # file became local: fill the hash

    # Active records whose file vanished are candidates for "moved" or "deleted".
    vanished = [r for p, r in known.items() if p not in seen and r["status"] == "active"]
    by_key = {}
    for r in vanished:
        by_key.setdefault(_move_key(r["content_hash"], r["name"], r["size"]), []).append(r)

    for path, fp, st in new_files:
        digest = _hash_unless_placeholder(fp, st)
        candidates = by_key.get(_move_key(digest, fp.name, st.st_size))
        if candidates:
            rec = candidates.pop(0)
            conn.execute(
                "UPDATE documents SET path=?, name=?, modified_at=?, content_hash=?, "
                "status='active' WHERE id=?",
                (path, fp.name, _iso(st.st_mtime), digest or rec["content_hash"], rec["id"]))
            fts.set_text(conn, rec["id"], fp.name)
            autotags.apply_location_tags(conn, rec["id"], path, roots, loc_color)
            vanished = [v for v in vanished if v["id"] != rec["id"]]
            stats["moved"] += 1
            console.info("SCAN", f"moved    {fp.name}  <- {rec['path']}")
            continue
        modified = _iso(st.st_mtime)
        ocr_status, ocr_note = ocr_initial(fp.name, auto_exts)
        text_status, text_note = text_initial(fp.name)
        doc_id = conn.execute(
            "INSERT INTO documents(source_id, path, name, size, mime, content_hash, "
            "created_at, modified_at, first_seen_at, ocr_status, ocr_note, text_status, text_note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (source_id, path, fp.name, st.st_size, mimetypes.guess_type(fp.name)[0],
             digest, _iso(st.st_ctime), modified, now_iso(), ocr_status, ocr_note,
             text_status, text_note)).lastrowid
        fts.set_text(conn, doc_id, fp.name)
        autotags.apply_fileyear(conn, doc_id, modified)
        autotags.apply_location_tags(conn, doc_id, path, roots, loc_color)
        stats["new"] += 1
        console.info("SCAN", f"new      {fp.name}")
        if stats["new"] % COMMIT_EVERY == 0:
            conn.commit()  # show progress in the UI and keep it if the scan is interrupted

    for rec in vanished:
        conn.execute("UPDATE documents SET status='deleted' WHERE id=?", (rec["id"],))
        stats["deleted"] += 1
        console.info("SCAN", f"deleted  {rec['name']}")

    autotags.backfill_locations(conn, source_id, roots, loc_color)
    conn.execute("UPDATE sources SET last_scan_at=? WHERE id=?", (now_iso(), source_id))
    conn.commit()
    console.info("SCAN", "done     " + ", ".join(f"{v} {k}" for k, v in stats.items()))
    return stats

