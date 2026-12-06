import re
import sqlite3

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_COLOR = "#6b7280"
RESERVED_ROOTS = ("fileyear", "docyear")  # first segment is reserved for automatic tags


class TagError(ValueError):
    pass


def _clean_name(name: str) -> str:
    # Normalise whitespace around the ':' hierarchy separator, e.g. "tax : 2025" -> "tax:2025".
    parts = [re.sub(r"\s+", " ", p).strip() for p in (name or "").split(":")]
    if not all(parts):
        raise TagError("Tag name must not be empty (and must not contain empty ':' levels)")
    return ":".join(parts)


def _check_user_name(name: str) -> str:
    name = _clean_name(name)
    if name.split(":")[0].lower() in RESERVED_ROOTS:
        raise TagError("'fileyear' and 'docyear' are reserved for automatic tags")
    return name


def _check_color(color: str) -> str:
    if not COLOR_RE.match(color or ""):
        raise TagError("Color must look like #rrggbb")
    return color.lower()


def list_tags(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT t.id, t.name, t.color, t.kind, t.sort_order, COUNT(d.id) AS count "
        "FROM tags t "
        "LEFT JOIN document_tags dt ON dt.tag_id = t.id "
        "LEFT JOIN documents d ON d.id = dt.document_id AND d.status = 'active' "
        "GROUP BY t.id ORDER BY t.sort_order, t.name COLLATE NOCASE")
    return [dict(r) for r in rows]


def create_tag(conn, name: str, color: str = DEFAULT_COLOR) -> int:
    name, color = _check_user_name(name), _check_color(color)
    try:
        cur = conn.execute("INSERT INTO tags(name, color) VALUES(?, ?)", (name, color))
    except sqlite3.IntegrityError:
        raise TagError(f"Tag '{name}' already exists")
    conn.commit()
    return cur.lastrowid


def get_or_create_tag(conn, name: str, color: str = DEFAULT_COLOR) -> tuple[int, bool]:
    """Return (tag_id, created). Matches existing tags case-insensitively."""
    clean = _clean_name(name)
    row = conn.execute("SELECT id FROM tags WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
    if row:
        return row["id"], False
    return create_tag(conn, clean, color), True


def update_tag(conn, tag_id: int, name=None, color=None, sort_order=None) -> None:
    row = conn.execute("SELECT kind FROM tags WHERE id = ?", (tag_id,)).fetchone()
    if row is None:
        raise LookupError("Tag not found")
    try:
        if name is not None:
            if row["kind"] != "user":
                raise TagError("Automatic tags cannot be renamed")
            conn.execute("UPDATE tags SET name = ? WHERE id = ?", (_check_user_name(name), tag_id))
        if color is not None:
            conn.execute("UPDATE tags SET color = ? WHERE id = ?", (_check_color(color), tag_id))
        if sort_order is not None:
            conn.execute("UPDATE tags SET sort_order = ? WHERE id = ?", (int(sort_order), tag_id))
    except sqlite3.IntegrityError:
        conn.rollback()
        raise TagError("A tag with that name already exists")
    except TagError:
        conn.rollback()
        raise
    conn.commit()


def delete_tag(conn, tag_id: int) -> None:
    conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
    conn.commit()


def batch_update(conn, document_ids, add=(), remove=()) -> dict:
    """Add and/or remove tags for many documents in one transaction."""
    document_ids = list(dict.fromkeys(document_ids))
    add, remove = list(dict.fromkeys(add)), list(dict.fromkeys(remove))
    if set(add) & set(remove):
        raise TagError("A tag cannot be added and removed at the same time")
    valid_tags = {r["id"] for r in conn.execute("SELECT id FROM tags")}
    if any(t not in valid_tags for t in add + remove):
        raise LookupError("Unknown tag id")
    valid_docs = set()
    for i in range(0, len(document_ids), 500):  # stay below SQLite's variable limit
        chunk = document_ids[i:i + 500]
        valid_docs.update(r["id"] for r in conn.execute(
            f"SELECT id FROM documents WHERE id IN ({','.join('?' * len(chunk))})", chunk))
    added = removed = 0
    for doc_id in valid_docs:
        for t in add:
            added += conn.execute(
                "INSERT OR IGNORE INTO document_tags(document_id, tag_id, origin) "
                "VALUES(?, ?, 'manual')", (doc_id, t)).rowcount
        for t in remove:
            removed += conn.execute(
                "DELETE FROM document_tags WHERE document_id = ? AND tag_id = ?",
                (doc_id, t)).rowcount
    conn.commit()
    return {"documents": len(valid_docs), "added": added, "removed": removed}


def add_by_name(conn, document_ids, name: str, color: str = DEFAULT_COLOR) -> dict:
    """Create the tag if needed (case-insensitive) and add it to the documents."""
    tag_id, created = get_or_create_tag(conn, name, color)
    result = batch_update(conn, document_ids, add=[tag_id])
    result.update(tag_id=tag_id, created=created)
    return result
