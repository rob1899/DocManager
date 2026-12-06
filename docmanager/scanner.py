import hashlib
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path

from . import settings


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


def ensure_tag(conn, name, kind="user", color=None) -> int:
    row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    if color is None:
        color = settings.get(conn, "tags.fileyear_color") if kind == "fileyear" else "#6b7280"
    return conn.execute(
        "INSERT INTO tags(name, color, kind) VALUES(?, ?, ?)", (name, color, kind)
    ).lastrowid


def _index_name(conn, doc_id, name):
    conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
    conn.execute("INSERT INTO documents_fts(doc_id, name, text) VALUES(?, ?, '')", (doc_id, name))


def _apply_fileyear(conn, doc_id, modified_iso):
    tag_id = ensure_tag(conn, f"fileyear:{modified_iso[:4]}", kind="fileyear")
    conn.execute(
        "INSERT OR IGNORE INTO document_tags(document_id, tag_id, origin) VALUES(?, ?, 'auto')",
        (doc_id, tag_id),
    )


def _walk(root: Path, extensions):
    exts = {e.lower() for e in extensions}
    for dirpath, _dirs, files in os.walk(root):
        for fname in files:
            if Path(fname).suffix.lower() in exts:
                yield Path(dirpath) / fname


def scan_local_source(conn, source_id: int) -> dict:
    """Scan a local source. Detects new, changed, moved and deleted files."""
    src = conn.execute("SELECT * FROM sources WHERE id = ? AND type = 'local'", (source_id,)).fetchone()
    if src is None:
        raise ValueError(f"No local source with id {source_id}")
    root = Path(src["root"])
    stats = {"new": 0, "changed": 0, "moved": 0, "deleted": 0, "restored": 0}
    if not root.is_dir():
        raise FileNotFoundError(f"Source root not found: {root}")

    known = {r["path"]: r for r in conn.execute(
        "SELECT * FROM documents WHERE source_id = ?", (source_id,))}
    seen = set()
    new_files = []

    for fp in _walk(root, settings.get(conn, "scan.extensions")):
        path = str(fp)
        seen.add(path)
        st = fp.stat()
        modified = _iso(st.st_mtime)
        rec = known.get(path)
        if rec is None:
            new_files.append((path, fp, st))
            continue
        if rec["size"] != st.st_size or rec["modified_at"] != modified:
            conn.execute(
                "UPDATE documents SET size=?, modified_at=?, content_hash=?, "
                "ocr_status='pending', status='active' WHERE id=?",
                (st.st_size, modified, sha256_file(fp), rec["id"]))
            stats["changed"] += 1
        elif rec["status"] == "deleted":
            conn.execute("UPDATE documents SET status='active' WHERE id=?", (rec["id"],))
            stats["restored"] += 1

    # Active records whose file vanished: candidates for "moved" or "deleted".
    vanished = [r for p, r in known.items() if p not in seen and r["status"] == "active"]
    by_key = {}
    for r in vanished:
        by_key.setdefault((r["content_hash"], r["size"]), []).append(r)

    for path, fp, st in new_files:
        digest = sha256_file(fp)
        candidates = by_key.get((digest, st.st_size))
        if candidates:
            rec = candidates.pop(0)
            conn.execute(
                "UPDATE documents SET path=?, name=?, modified_at=?, status='active' WHERE id=?",
                (path, fp.name, _iso(st.st_mtime), rec["id"]))
            _index_name_only(conn, rec["id"], fp.name)
            vanished = [v for v in vanished if v["id"] != rec["id"]]
            stats["moved"] += 1
            continue
        modified = _iso(st.st_mtime)
        created = _iso(st.st_ctime)
        doc_id = conn.execute(
            "INSERT INTO documents(source_id, path, name, size, mime, content_hash, "
            "created_at, modified_at, first_seen_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (source_id, path, fp.name, st.st_size, mimetypes.guess_type(fp.name)[0],
             digest, created, modified, now_iso())).lastrowid
        _index_name(conn, doc_id, fp.name)
        _apply_fileyear(conn, doc_id, modified)
        stats["new"] += 1

    for rec in vanished:
        conn.execute("UPDATE documents SET status='deleted' WHERE id=?", (rec["id"],))
        stats["deleted"] += 1

    conn.execute("UPDATE sources SET last_scan_at=? WHERE id=?", (now_iso(), source_id))
    conn.commit()
    return stats


def _index_name_only(conn, doc_id, name):
    """Update the file name in the FTS index while keeping any extracted text."""
    row = conn.execute("SELECT text FROM documents_fts WHERE doc_id = ?", (doc_id,)).fetchone()
    text = row["text"] if row else ""
    conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
    conn.execute("INSERT INTO documents_fts(doc_id, name, text) VALUES(?, ?, ?)", (doc_id, name, text))
