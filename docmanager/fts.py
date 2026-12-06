"""Search index helpers. The FTS row id always equals the document id (fast lookups)."""


def set_text(conn, doc_id: int, name: str, text=None) -> None:
    """Create or replace a document's index row. text=None keeps the already indexed text."""
    if text is None:
        row = conn.execute("SELECT text FROM documents_fts WHERE rowid = ?", (doc_id,)).fetchone()
        text = row["text"] if row else ""
    conn.execute("DELETE FROM documents_fts WHERE rowid = ?", (doc_id,))
    conn.execute("INSERT INTO documents_fts(rowid, doc_id, name, text) VALUES(?, ?, ?, ?)",
                 (doc_id, doc_id, name, text))
