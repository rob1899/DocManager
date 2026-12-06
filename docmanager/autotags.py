"""Automatically generated tags: file year and folder location (hierarchical, ':' separated)."""
import os

from . import settings

COLOR_KEYS = {"fileyear": "tags.fileyear_color", "docyear": "tags.docyear_color",
              "location": "tags.location_color"}
_LOCATION_TAGS = "SELECT id FROM tags WHERE kind = 'location'"


def ensure_tag(conn, name, kind="user", color=None) -> int:
    row = conn.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    if row:
        return row["id"]
    if color is None:
        color = settings.get(conn, COLOR_KEYS[kind]) if kind in COLOR_KEYS else "#6b7280"
    return conn.execute(
        "INSERT INTO tags(name, color, kind) VALUES(?, ?, ?)", (name, color, kind)).lastrowid


def apply_fileyear(conn, doc_id, modified_iso) -> None:
    tag_id = ensure_tag(conn, f"fileyear:{modified_iso[:4]}", kind="fileyear")
    conn.execute(
        "INSERT OR IGNORE INTO document_tags(document_id, tag_id, origin) VALUES(?, ?, 'auto')",
        (doc_id, tag_id))


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(path))


def _clean(segment) -> str:
    return segment.replace(":", "-").strip()


def location_ancestors(path, roots) -> list:
    """Tag names for a file's folder, one per level: ['OneDrive', 'OneDrive:Ramiere 7', ...].

    The longest matching root from the settings supplies the first label. Files outside every
    root are labelled 'Local' followed by the drive letter and folders.
    """
    folder = os.path.normpath(os.path.dirname(path))
    nfolder = _norm(folder)
    best = None
    for root in roots:
        nroot = _norm(root["path"])
        inside = nfolder == nroot or nfolder.startswith(nroot.rstrip("\\/") + os.sep)
        if inside and (best is None or len(nroot) > len(best[0])):
            best = (nroot, root["label"])
    if best:
        label = _clean(best[1])
        parts = [p for p in folder[len(best[0]):].split(os.sep) if p]
    else:
        label = "Local"
        drive, tail = os.path.splitdrive(folder)
        parts = ([drive.rstrip(":")] if drive else []) + [p for p in tail.split(os.sep) if p]
    names, current = [], label
    names.append(current)
    for part in parts:
        part = _clean(part)
        if part:
            current = f"{current}:{part}"
            names.append(current)
    return names


def apply_location_tags(conn, doc_id, path, roots, color) -> None:
    """Replace a document's automatic location tags (all ancestor levels get tagged)."""
    conn.execute(
        "DELETE FROM document_tags WHERE document_id = ? AND origin = 'auto' "
        f"AND tag_id IN ({_LOCATION_TAGS})", (doc_id,))
    for name in location_ancestors(path, roots):
        tag_id = ensure_tag(conn, name, kind="location", color=color)
        conn.execute(
            "INSERT OR IGNORE INTO document_tags(document_id, tag_id, origin) VALUES(?, ?, 'auto')",
            (doc_id, tag_id))


def backfill_locations(conn, source_id, roots, color) -> int:
    """Tag active documents of a source that have no location tag yet."""
    rows = conn.execute(
        "SELECT id, path FROM documents WHERE source_id = ? AND status = 'active' AND id NOT IN ("
        "SELECT dt.document_id FROM document_tags dt JOIN tags t ON t.id = dt.tag_id "
        "WHERE t.kind = 'location')", (source_id,)).fetchall()
    for row in rows:
        apply_location_tags(conn, row["id"], row["path"], roots, color)
    return len(rows)


def retag_locations(conn) -> int:
    """Recompute location tags for all documents (e.g. after the roots setting changed)."""
    roots = settings.get(conn, "location.roots")
    color = settings.get(conn, "tags.location_color")
    docs = conn.execute("SELECT id, path FROM documents").fetchall()
    for row in docs:
        apply_location_tags(conn, row["id"], row["path"], roots, color)
    conn.execute(f"DELETE FROM tags WHERE kind = 'location' AND id NOT IN "
                 "(SELECT tag_id FROM document_tags)")
    conn.commit()
    return len(docs)
