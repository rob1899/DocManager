import os

import pymupdf
import pytest

from docmanager import settings

TESS = settings.DEFAULTS["ocr.tesseract_path"]
needs_tesseract = pytest.mark.skipif(not os.path.isfile(TESS), reason="Tesseract not installed")

TEXTS = {"de": "Rechnung für Zahnarztbehandlung Müller Straße",
         "fr": "Facture pour traitement dentaire été français",
         "en": "Invoice for dental treatment quarterly report"}


def make_text_pdf(path, text):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), text, fontsize=16)
    doc.save(path)


def make_scanned_pdf(path, texts):
    """An image-only PDF (no text layer): every text is rendered to a bitmap first."""
    out = pymupdf.open()
    for text in texts:
        src = pymupdf.open()
        src.new_page().insert_text((72, 120), text, fontsize=18)
        png = src[0].get_pixmap(dpi=200).tobytes("png")
        page = out.new_page()
        page.insert_image(page.rect, stream=png)
    out.save(path)
