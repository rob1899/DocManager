import os

from . import db

DB_PATH = os.environ.get("DOCMANAGER_DB") or None


def get_conn():
    """FastAPI dependency: one short-lived connection per request (thread-safe)."""
    conn = db.open_conn(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()
