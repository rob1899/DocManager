import re
from datetime import datetime, timedelta, timezone

from . import settings

SORTS = {
    "name": "d.name COLLATE NOCASE",
    "modified": "d.modified_at",
    "first_seen": "d.first_seen_at",
    "size": "d.size",
}
# Markers wrapped around matches in snippets; the frontend turns them into <mark>.
MARK_START, MARK_END = "\u0001", "\u0002"


def build_fts_query(q: str) -> str:
    """Turn free text into a safe FTS5 query: every word is a prefix match, all must match."""
    tokens = re.findall(r"\w+", q or "", re.UNICODE)
    return " ".join(f'"{t}"*' for t in tokens)


def search_documents(conn, q="", tag_ids=(), logic=None, status="active", sort=None,
                     descending=True, since_days=None, limit=100, offset=0) -> dict:
    logic = logic or settings.get(conn, "tags.filter_logic")
    if logic not in ("and", "or"):
        raise ValueError("logic must be 'and' or 'or'")
    fts = build_fts_query(q)
    tag_ids = list(dict.fromkeys(tag_ids))

    params: list = []
    if fts:
        source = "documents_fts JOIN documents d ON d.id = documents_fts.rowid"
        where = ["documents_fts MATCH ?"]
        params.append(fts)
        select_extra = f", snippet(documents_fts, 2, '{MARK_START}', '{MARK_END}', '…', 16) AS snippet"
    else:
        source = "documents d"
        where = []
        select_extra = ", NULL AS snippet"

    if status != "all":
        where.append("d.status = ?")
        params.append(status)
    if tag_ids:
        needed = len(tag_ids) if logic == "and" else 1
        where.append(
            "d.id IN (SELECT document_id FROM document_tags "
            f"WHERE tag_id IN ({','.join('?' * len(tag_ids))}) "
            "GROUP BY document_id HAVING COUNT(DISTINCT tag_id) >= ?)")
        params.extend(tag_ids)
        params.append(needed)
    if since_days:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=since_days)).isoformat(timespec="seconds")
        where.append("d.first_seen_at >= ?")
        params.append(cutoff)

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM {source}{where_sql}", params).fetchone()[0]

    direction = "DESC" if descending else "ASC"
    if sort in (None, "relevance"):
        order = ("bm25(documents_fts, 0, 5, 1), d.id DESC" if fts
                 else "d.first_seen_at DESC, d.id DESC")
    elif sort in SORTS:
        order = f"{SORTS[sort]} {direction}, d.id DESC"
    else:
        raise ValueError(f"Unknown sort: {sort}")

    rows = conn.execute(
        f"SELECT d.id, d.source_id, d.path, d.name, d.size, d.mime, d.created_at, d.modified_at, "
        f"d.first_seen_at, d.status, d.ocr_status, d.ocr_note, d.text_status, d.doc_date{select_extra} "
        f"FROM {source}{where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()
    items = [dict(r) for r in rows]

    if items:
        ids = [i["id"] for i in items]
        by_doc: dict[int, list] = {i: [] for i in ids}
        for r in conn.execute(
                "SELECT dt.document_id, t.id, t.name, t.color, t.kind, dt.origin "
                "FROM document_tags dt JOIN tags t ON t.id = dt.tag_id "
                f"WHERE dt.document_id IN ({','.join('?' * len(ids))}) "
                "ORDER BY t.sort_order, t.name COLLATE NOCASE", ids):
            by_doc[r["document_id"]].append(
                {"id": r["id"], "name": r["name"], "color": r["color"],
                 "kind": r["kind"], "origin": r["origin"]})
        for item in items:
            item["tags"] = by_doc[item["id"]]
    return {"total": total, "items": items}
