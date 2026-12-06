"""API routes for the OCR worker."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import ocr_check, ocr_worker
from .deps import DB_PATH, get_conn

router = APIRouter()


class RequeueIn(BaseModel):
    document_ids: list[int] = []


@router.get("/api/ocr/status")
def ocr_status(conn=Depends(get_conn)):
    return {**ocr_worker.get_status(), "counts": ocr_worker.counts(conn)}


@router.post("/api/ocr/start")
def ocr_start():
    return {"result": ocr_worker.start(DB_PATH)}


@router.post("/api/ocr/stop")
def ocr_stop():
    return {"stopping": ocr_worker.stop()}


@router.post("/api/ocr/requeue")
def ocr_requeue(body: RequeueIn, conn=Depends(get_conn)):
    """Queue documents again (default: all failed ones) and start the worker."""
    n = ocr_worker.requeue(conn, body.document_ids)
    return {"requeued": n, "result": ocr_worker.start(DB_PATH)}


@router.get("/api/ocr/check")
def ocr_check_route(conn=Depends(get_conn)):
    return ocr_check.check_tesseract(conn)
