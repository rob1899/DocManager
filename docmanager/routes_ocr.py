"""API routes for the OCR worker."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import ocr_check, ocr_worker, text_worker
from .deps import DB_PATH, get_conn

router = APIRouter()


class RequeueIn(BaseModel):
    document_ids: list[int] = []


@router.get("/api/ocr/status")
def ocr_status(conn=Depends(get_conn)):
    """Tesseract worker fields at the top level (as before); the text queue under 'text'."""
    return {**ocr_worker.get_status(), "counts": ocr_worker.counts(conn),
            "text": {**text_worker.get_status(), "counts": text_worker.counts(conn)}}


@router.post("/api/ocr/start")
def ocr_start():
    """Text queue first (it starts the OCR queue when it is done). If the text queue is already
    running it will chain into OCR itself; if only OCR is running there is nothing to add."""
    result = text_worker.start(DB_PATH)
    return {"result": result}


@router.post("/api/ocr/stop")
def ocr_stop():
    return {"stopping": text_worker.stop() | ocr_worker.stop()}


@router.post("/api/ocr/requeue")
def ocr_requeue(body: RequeueIn, conn=Depends(get_conn)):
    """Queue documents again. With ids: Tesseract for exactly those (any type). Without: every
    failed document, in both queues. Starts the matching worker."""
    n = ocr_worker.requeue(conn, body.document_ids)
    if body.document_ids:
        return {"requeued": n, "result": ocr_worker.start(DB_PATH)}
    n += text_worker.requeue_failed(conn)
    return {"requeued": n, "result": text_worker.start(DB_PATH)}


@router.get("/api/ocr/check")
def ocr_check_route(conn=Depends(get_conn)):
    return ocr_check.check_tesseract(conn)
