import json
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "docmanager.db"
SCHEMA_VERSION = 5  # 5: separate text queue (text_status/text_note) next to the OCR queue; 1: tags.kind allows 'location'; 2: fts rowid = document id, ocr_note/ocr_at;
#                     3: location labels OneDrive/GoogleDrive abbreviated to OD/GD;
#                     4: automatic OCR only for PDFs, other pending files become on-demand

FTS_DDL = """CREATE VIRTUAL TABLE {name} USING fts5(
    doc_id UNINDEXED, name, text, tokenize = 'unicode61 remove_diacritics 2'
)"""

TAGS_DDL = """CREATE TABLE {name} (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    color TEXT NOT NULL DEFAULT '#6b7280',
    kind TEXT NOT NULL DEFAULT 'user'
        CHECK (kind IN ('user','fileyear','docyear','location')),
    sort_order INTEGER NOT NULL DEFAULT 0
)"""

_SCHEMA_A = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('local','gdrive','onedrive')),
    name TEXT NOT NULL,
    root TEXT NOT NULL,
    cursor TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_scan_at TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    external_id TEXT,
    path TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    mime TEXT,
    content_hash TEXT,
    created_at TEXT,
    modified_at TEXT,
    first_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','deleted')),
    has_text_layer INTEGER,
    ocr_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (ocr_status IN ('pending','done','failed','skipped')),
    doc_date TEXT,
    UNIQUE (source_id, path)
);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);
CREATE INDEX IF NOT EXISTS idx_documents_name_size ON documents(name, size);
CREATE INDEX IF NOT EXISTS idx_documents_first_seen ON documents(first_seen_at);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_id UNINDEXED, name, text, tokenize = 'unicode61 remove_diacritics 2'
);

"""

_SCHEMA_B = """

CREATE TABLE IF NOT EXISTS document_tags (
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    origin TEXT NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual','auto','suggested')),
    PRIMARY KEY (document_id, tag_id)
);

CREATE TABLE IF NOT EXISTS duplicate_candidates (
    id INTEGER PRIMARY KEY,
    doc_a INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    doc_b INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    reason TEXT NOT NULL CHECK (reason IN ('hash','name_size')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','dismissed')),
    verified_hash TEXT,
    UNIQUE (doc_a, doc_b)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error TEXT
);
"""

SCHEMA = _SCHEMA_A + TAGS_DDL.format(name="IF NOT EXISTS tags") + ";" + _SCHEMA_B


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """OCR columns, and an FTS table whose rowid equals the document id (fast updates)."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    for col in ("ocr_note", "ocr_at"):
        if col not in cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {col} TEXT")
    conn.commit()
    conn.executescript(
        "BEGIN;" + FTS_DDL.format(name="documents_fts_new") + ";"
        "INSERT INTO documents_fts_new(rowid, doc_id, name, text) "
        "SELECT doc_id, doc_id, name, text FROM documents_fts "
        "WHERE doc_id IN (SELECT id FROM documents) GROUP BY doc_id;"
        "DROP TABLE documents_fts;"
        "ALTER TABLE documents_fts_new RENAME TO documents_fts;"
        "COMMIT;")


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return
    if version < 1:
        _migrate_v1(conn)
    if version < 2:
        _migrate_v2(conn)
    if version < 3:
        _migrate_v3(conn)
    if version < 4:
        _migrate_v4(conn)
    if version < 5:
        _migrate_v5(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


_LABEL_ABBREVIATIONS = {"OneDrive": "OD", "GoogleDrive": "GD"}


def _migrate_v3(conn: sqlite3.Connection) -> None:
    """Abbreviate the location labels OneDrive -> OD and GoogleDrive -> GD.

    Renames the saved labels and the existing location tags in place, so every document keeps
    its tags (a rescan would otherwise create a second, parallel tag tree)."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'location.roots'").fetchone()
    if row:
        roots = json.loads(row["value"])
        for r in roots:
            r["label"] = _LABEL_ABBREVIATIONS.get(r.get("label"), r.get("label"))
        conn.execute("UPDATE settings SET value = ? WHERE key = 'location.roots'", (json.dumps(roots),))
    for old, new in _LABEL_ABBREVIATIONS.items():
        exists = conn.execute("SELECT 1 FROM tags WHERE name = ? COLLATE NOCASE", (new,)).fetchone()
        if exists:
            continue  # an 'OD' / 'GD' tree already exists: do not merge automatically
        conn.execute(
            "UPDATE tags SET name = :new || substr(name, :cut) WHERE kind = 'location' "
            "AND (name = :old COLLATE NOCASE OR substr(name, 1, :cut) = :prefix COLLATE NOCASE)",
            {"new": new, "old": old, "cut": len(old) + 1, "prefix": old + ":"})
    conn.commit()


def _migrate_v4(conn: sqlite3.Connection) -> None:
    """Automatic OCR is limited to PDFs: other files still waiting in the queue become on-demand.

    Finished and failed documents are left alone."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'ocr.auto_extensions'").fetchone()
    exts = json.loads(row["value"]) if row else [".pdf"]
    auto = {e.lower() for e in exts}
    ids = [r["id"] for r in conn.execute(
        "SELECT id, name FROM documents WHERE ocr_status='pending' AND ocr_at IS NULL")
        if Path(r["name"]).suffix.lower() not in auto]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        conn.execute("UPDATE documents SET ocr_status='skipped', ocr_note='not queued: OCR on demand' "
                     f"WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    conn.commit()


def _migrate_v5(conn: sqlite3.Connection) -> None:
    """Text queue: documents that store text are read directly (no Tesseract), once, at next start.

    Documents Tesseract has already processed keep their (fuller) text and are not re-read."""
    from . import filetypes
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
    if "text_status" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN text_status TEXT NOT NULL DEFAULT 'skipped'")
    if "text_note" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN text_note TEXT")
    pending, covered, relabel = [], [], []
    for r in conn.execute("SELECT id, name, ocr_status, ocr_note FROM documents"):
        ext = Path(r["name"]).suffix.lower()
        if ext not in filetypes.TEXT_EXTENSIONS:
            continue
        (covered if r["ocr_status"] == "done" else pending).append(r["id"])
        if r["ocr_status"] == "skipped" and r["ocr_note"] == filetypes.ON_DEMAND_NOTE and ext != ".pdf":
            relabel.append(r["id"])  # v4 called these "OCR on demand"; they are read directly now

    def update(sql, ids, *args):
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            conn.execute(sql.format(",".join("?" * len(chunk))), (*args, *chunk))

    update("UPDATE documents SET text_status='pending' WHERE id IN ({})", pending)
    update("UPDATE documents SET text_status='done', text_note='covered by OCR' WHERE id IN ({})",
           covered)
    update("UPDATE documents SET ocr_note=? WHERE id IN ({})", relabel, filetypes.NO_OCR_NOTE)
    conn.commit()


def _migrate_v1(conn: sqlite3.Connection) -> None:
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tags'").fetchone()["sql"]
    if "'location'" not in sql:
        # SQLite cannot alter a CHECK constraint, so rebuild the table. Foreign keys must be
        # off meanwhile, otherwise DROP TABLE would cascade-delete every document_tags row.
        conn.commit()
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(
            "BEGIN;" + TAGS_DDL.format(name="tags_new") + ";"
            "INSERT INTO tags_new (id, name, color, kind, sort_order) "
            "SELECT id, name, color, kind, sort_order FROM tags;"
            "DROP TABLE tags;"
            "ALTER TABLE tags_new RENAME TO tags;"
            "COMMIT;")
        conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()


def open_conn(path=None) -> sqlite3.Connection:
    """Open a connection without touching the schema (cheap; use one per request/thread)."""
    path = path or DEFAULT_DB_PATH
    memory = str(path) == ":memory:"
    if not memory:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not memory:
        conn.execute("PRAGMA journal_mode = WAL")  # lets the scan thread and the API coexist
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def connect(path=None) -> sqlite3.Connection:
    """Open the database and create / migrate the schema. Use ':memory:' or a Path."""
    conn = open_conn(path)
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn
