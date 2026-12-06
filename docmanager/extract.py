"""Text extraction per file type: PDF/image (text layer or OCR), Office zips, plain text."""
import html
import os
import re
import tempfile
import threading
import zipfile
from pathlib import Path

import pymupdf

from . import ocr
from .ocr import OcrConfig, Result

MIN_PAGE_CHARS = 20          # fewer characters on a page = treat it as scanned
MAX_TEXT_FILE_BYTES = 5_000_000
MAX_PIXELS_SIDE = 7000       # keeps huge pages from exhausting memory

PYMUPDF_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
ZIP_XML = {".docx": ("word/document.xml",), ".odt": ("content.xml",), ".xlsx": ("xl/sharedStrings.xml",)}
PLAIN_EXT = {".txt", ".md", ".csv"}


def _effective_dpi(page, dpi: int) -> int:
    longest_pt = max(page.rect.width, page.rect.height) or 1
    return max(50, min(dpi, int(MAX_PIXELS_SIDE * 72 / longest_pt)))


def extract_paged(path: str, cfg: OcrConfig, stop: threading.Event) -> Result:
    """PDFs and images. Pages with a text layer are read directly, the others are OCRed."""
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise RuntimeError(f"Cannot open file: {exc}")
    with doc:
        if doc.needs_pass:
            return Result("skipped", "password protected", None)
        total = doc.page_count
        if total == 0:
            return Result("skipped", "no pages", None)
        limit = min(total, cfg.max_pages)
        texts, ocr_pages, text_pages = [], 0, 0
        with tempfile.TemporaryDirectory(dir=cfg.temp_dir or None) as tmp:
            for i in range(limit):
                if stop.is_set():
                    raise ocr.Stopped()
                page = doc[i]
                layer = page.get_text().strip()
                if len(layer) >= MIN_PAGE_CHARS:
                    texts.append(layer)
                    text_pages += 1
                    continue
                ocr.ensure_tesseract(cfg)
                png = os.path.join(tmp, f"page{i}.png")
                page.get_pixmap(dpi=_effective_dpi(page, cfg.dpi)).save(png)
                texts.append(ocr.run_tesseract(cfg, png))
                os.remove(png)
                ocr_pages += 1
    text = "\n\n".join(t.strip() for t in texts if t.strip())
    extra = f" (first {limit} of {total} pages)" if limit < total else ""
    if ocr_pages == 0:
        return Result("skipped", "text layer present" + extra, text, True)
    note = f"OCR on {ocr_pages} of {limit} pages" + extra
    if not text:
        note += " - no text recognised"
    return Result("done", note, text, text_pages > 0)


def _strip_xml(xml: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", xml))
    return re.sub(r"\s+", " ", text).strip()


def extract_zip_xml(path: str, members) -> Result:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            xml = " ".join(z.read(m).decode("utf-8", "replace") for m in members if m in names)
    except (zipfile.BadZipFile, OSError) as exc:
        raise RuntimeError(f"Cannot read document: {exc}")
    return Result("skipped", "text extracted from document", _strip_xml(xml), True)


def extract_plain(path: str) -> Result:
    with open(path, "rb") as f:
        raw = f.read(MAX_TEXT_FILE_BYTES)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    return Result("skipped", "text file", text, True)


def extract(path: str, cfg: OcrConfig, stop: threading.Event) -> Result:
    ext = Path(path).suffix.lower()
    if ext in PYMUPDF_EXT:
        return extract_paged(path, cfg, stop)
    if ext in ZIP_XML:
        return extract_zip_xml(path, ZIP_XML[ext])
    if ext in PLAIN_EXT:
        return extract_plain(path)
    return Result("skipped", f"no text extraction for {ext or 'this file type'}", None)
