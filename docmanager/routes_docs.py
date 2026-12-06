"""API routes for tags and documents (split from main.py to keep files small)."""
import os
import subprocess

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from . import search, settings, tags
from .deps import get_conn

router = APIRouter()


class TagIn(BaseModel):
    name: str
    color: str = tags.DEFAULT_COLOR


class TagPatch(BaseModel):
    name: str | None = None
    color: str | None = None
    sort_order: int | None = None


class BatchIn(BaseModel):
    document_ids: list[int]
    add: list[int] = []
    remove: list[int] = []


class AddByNameIn(BaseModel):
    document_ids: list[int]
    name: str
    color: str = tags.DEFAULT_COLOR


@router.get("/api/tags")
def get_tags(conn=Depends(get_conn)):
    return tags.list_tags(conn)


@router.post("/api/tags")
def post_tag(body: TagIn, conn=Depends(get_conn)):
    try:
        return {"id": tags.create_tag(conn, body.name, body.color)}
    except tags.TagError as exc:
        raise HTTPException(409 if "exists" in str(exc) else 400, str(exc))


@router.patch("/api/tags/{tag_id}")
def patch_tag(tag_id: int, body: TagPatch, conn=Depends(get_conn)):
    try:
        tags.update_tag(conn, tag_id, body.name, body.color, body.sort_order)
    except LookupError:
        raise HTTPException(404, "Tag not found")
    except tags.TagError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


@router.delete("/api/tags/{tag_id}")
def remove_tag(tag_id: int, conn=Depends(get_conn)):
    tags.delete_tag(conn, tag_id)
    return {"ok": True}


@router.post("/api/tags/batch")
def batch_tags(body: BatchIn, conn=Depends(get_conn)):
    try:
        return tags.batch_update(conn, body.document_ids, body.add, body.remove)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except tags.TagError as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/tags/add-by-name")
def add_tag_by_name(body: AddByNameIn, conn=Depends(get_conn)):
    """Create the tag if it does not exist yet, then add it to the documents."""
    try:
        return tags.add_by_name(conn, body.document_ids, body.name, body.color)
    except tags.TagError as exc:
        raise HTTPException(400, str(exc))


@router.get("/api/documents")
def list_documents(q: str = "", tag_ids: str = "", logic: str | None = None,
                   status: str = "active", sort: str | None = None, desc: bool = True,
                   since_days: int | None = None,
                   limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                   conn=Depends(get_conn)):
    try:
        ids = [int(x) for x in tag_ids.split(",") if x.strip()]
        return search.search_documents(conn, q, ids, logic, status, sort, desc,
                                       since_days, limit, offset)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def open_with_viewer(path: str, viewer: str) -> None:
    if path.lower().endswith(".pdf") and viewer:
        if not os.path.isfile(viewer):
            raise HTTPException(400, f"PDF viewer not found: {viewer} (see Settings)")
        subprocess.Popen([viewer, path], close_fds=True)  # argument list: no shell involved
    else:
        os.startfile(path)  # Windows default application


@router.post("/api/documents/{doc_id}/open")
def open_document(doc_id: int, conn=Depends(get_conn)):
    row = conn.execute("SELECT path FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found")
    if not os.path.isfile(row["path"]):
        raise HTTPException(404, "File no longer exists at its recorded location")
    try:
        open_with_viewer(row["path"], settings.get(conn, "viewer.pdf_path"))
    except OSError as exc:
        raise HTTPException(500, f"Could not launch viewer: {exc}")
    return {"ok": True}
