import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import autotags, backup, db, scan_service, settings, text_worker
from .deps import DB_PATH, get_conn
from .routes_docs import router as docs_router
from .routes_fs import router as fs_router
from .routes_ocr import router as ocr_router

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
AUTO_SCAN = os.environ.get("DOCMANAGER_NO_AUTOSCAN") != "1"


@asynccontextmanager
async def lifespan(_app):
    db.connect(DB_PATH).close()  # create / migrate the schema once at start-up
    if AUTO_SCAN:
        threading.Thread(target=_startup_jobs, daemon=True).start()
    yield


def _startup_jobs():
    """Daily scan (which OCRs afterwards); if no scan was due, resume pending OCR work."""
    if not scan_service.maybe_auto_scan(DB_PATH):
        conn = db.open_conn(DB_PATH)
        try:
            resume = settings.get(conn, "ocr.auto_after_scan")
        finally:
            conn.close()
        if resume:
            text_worker.start(DB_PATH)  # chains into the OCR worker afterwards


app = FastAPI(title="DocManager", lifespan=lifespan)
app.include_router(docs_router)
app.include_router(ocr_router)
app.include_router(fs_router)


class ScanIn(BaseModel):
    source_ids: list[int] = []  # empty = all enabled sources


class BulkSourcesIn(BaseModel):
    roots: list[str]


class SourceIn(BaseModel):
    type: str = "local"
    name: str
    root: str
    enabled: bool = True


class SourcePatch(BaseModel):
    enabled: bool | None = None
    name: str | None = None


# ---- settings -------------------------------------------------------------
@app.get("/api/settings")
def read_settings(conn=Depends(get_conn)):
    return settings.get_all(conn)


@app.put("/api/settings")
def write_settings(values: dict, conn=Depends(get_conn)):
    try:
        for key in values:  # validate everything first so a bad value saves nothing
            settings.validate(key, values[key])
    except KeyError as exc:
        raise HTTPException(400, f"Unknown setting: {exc.args[0]}")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    before = settings.get_all(conn)
    for key, value in values.items():
        settings.set_value(conn, key, value)
    if "location.roots" in values and values["location.roots"] != before["location.roots"]:
        autotags.retag_locations(conn)
    for kind, key in autotags.COLOR_KEYS.items():  # recolor existing automatic tags
        if key in values and values[key] != before[key]:
            conn.execute("UPDATE tags SET color = ? WHERE kind = ?", (values[key].lower(), kind))
    conn.commit()
    return settings.get_all(conn)


# ---- sources --------------------------------------------------------------
@app.get("/api/sources")
def list_sources(conn=Depends(get_conn)):
    return [dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id")]


@app.post("/api/sources")
def add_source(src: SourceIn, conn=Depends(get_conn)):
    if src.type != "local":
        raise HTTPException(400, "Only local sources are supported (cloud folders are scanned "
                                 "through their local mirror)")
    if not Path(src.root).is_dir():
        raise HTTPException(400, "Folder does not exist")
    cur = conn.execute(
        "INSERT INTO sources(type, name, root, enabled) VALUES(?,?,?,?)",
        (src.type, src.name, src.root, int(src.enabled)))
    conn.commit()
    return {"id": cur.lastrowid}


@app.post("/api/backup/run")
def backup_now():
    try:
        return backup.run_backup(DB_PATH)
    except (OSError, ValueError) as exc:
        raise HTTPException(500, f"Backup failed: {exc}")


@app.post("/api/sources/bulk")
def add_sources_bulk(body: BulkSourcesIn, conn=Depends(get_conn)):
    """Add several folders at once (from the folder picker); the folder name becomes the source name."""
    known = {os.path.normcase(os.path.normpath(r["root"])) for r in conn.execute("SELECT root FROM sources")}
    added, skipped = [], []
    for root in body.roots:
        key = os.path.normcase(os.path.normpath(root))
        if not Path(root).is_dir():
            skipped.append({"root": root, "reason": "Folder does not exist"})
        elif key in known:
            skipped.append({"root": root, "reason": "Already added"})
        else:
            name = Path(root).name or root
            cur = conn.execute("INSERT INTO sources(type, name, root, enabled) VALUES('local',?,?,1)",
                               (name, root))
            added.append({"id": cur.lastrowid, "name": name, "root": root})
            known.add(key)
    conn.commit()
    return {"added": added, "skipped": skipped}


@app.patch("/api/sources/{source_id}")
def patch_source(source_id: int, patch: SourcePatch, conn=Depends(get_conn)):
    if patch.enabled is not None:
        conn.execute("UPDATE sources SET enabled = ? WHERE id = ?", (int(patch.enabled), source_id))
    if patch.name:
        conn.execute("UPDATE sources SET name = ? WHERE id = ?", (patch.name, source_id))
    conn.commit()
    return {"ok": True}


@app.delete("/api/sources/{source_id}")
def remove_source(source_id: int, conn=Depends(get_conn)):
    conn.execute("DELETE FROM documents_fts WHERE rowid IN "
                 "(SELECT id FROM documents WHERE source_id = ?)", (source_id,))
    conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
    conn.execute("DELETE FROM tags WHERE kind IN ('location', 'fileyear') AND id NOT IN "
                 "(SELECT tag_id FROM document_tags)")
    conn.commit()
    return {"ok": True}


# ---- scanning ---------------------------------------------------------------
@app.post("/api/scan")
def scan_now(body: ScanIn | None = None):
    """Scan all enabled sources, or only the given ones (even if they are disabled)."""
    started = scan_service.start(DB_PATH, "manual", body.source_ids if body else None)
    return {"started": started, **scan_service.get_status()}


@app.get("/api/scan/status")
def scan_status():
    return scan_service.get_status()


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
