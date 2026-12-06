import threading
import zipfile

import pymupdf
import pytest

from docmanager import extract, ocr
from ocr_helpers import TESS, TEXTS, make_scanned_pdf, make_text_pdf, needs_tesseract


@pytest.fixture
def cfg():
    return ocr.OcrConfig(exe=TESS, lang_list=["deu", "fra", "eng"], dpi=200)


def test_text_layer_is_used_without_ocr(tmp_path):
    pdf = tmp_path / "t.pdf"
    make_text_pdf(pdf, TEXTS["en"])
    # no tesseract configured at all: must not matter for a PDF that already has text
    res = extract.extract(str(pdf), ocr.OcrConfig(exe=""), threading.Event())
    assert res.status == "skipped" and "text layer" in res.note and "dental" in res.text


def test_scanned_pdf_without_tesseract_raises_unavailable(tmp_path):
    pdf = tmp_path / "s.pdf"
    make_scanned_pdf(pdf, [TEXTS["en"]])
    with pytest.raises(ocr.OcrUnavailable):
        extract.extract(str(pdf), ocr.OcrConfig(exe=r"C:\nope\tesseract.exe"), threading.Event())


@needs_tesseract
@pytest.mark.parametrize("lang,word", [("de", "Zahnarztbehandlung"), ("fr", "dentaire"), ("en", "quarterly")])
def test_scanned_pdf_is_ocred_in_all_languages(tmp_path, cfg, lang, word):
    pdf = tmp_path / f"{lang}.pdf"
    make_scanned_pdf(pdf, [TEXTS[lang]])
    res = extract.extract(str(pdf), cfg, threading.Event())
    assert res.status == "done" and res.has_text_layer is False
    assert word.lower() in res.text.lower()


@needs_tesseract
def test_mixed_pdf_only_ocrs_scanned_pages(tmp_path, cfg):
    scanned = tmp_path / "scan.pdf"
    make_scanned_pdf(scanned, [TEXTS["fr"]])
    mixed = pymupdf.open()
    mixed.new_page().insert_text((72, 100), TEXTS["en"], fontsize=16)
    mixed.insert_pdf(pymupdf.open(scanned))
    path = tmp_path / "mixed.pdf"
    mixed.save(path)
    res = extract.extract(str(path), cfg, threading.Event())
    assert res.status == "done" and "1 of 2 pages" in res.note
    assert "quarterly" in res.text.lower() and "dentaire" in res.text.lower()


@needs_tesseract
def test_image_file_is_ocred(tmp_path, cfg):
    src = pymupdf.open()
    src.new_page().insert_text((72, 120), TEXTS["de"], fontsize=18)
    png = tmp_path / "scan.png"
    src[0].get_pixmap(dpi=200).save(str(png))
    res = extract.extract(str(png), cfg, threading.Event())
    assert res.status == "done" and "zahnarztbehandlung" in res.text.lower()


def test_page_limit_and_stop(tmp_path):
    pdf = tmp_path / "many.pdf"
    doc = pymupdf.open()
    for i in range(5):
        doc.new_page().insert_text((72, 100), f"page number {i} with enough text on it", fontsize=14)
    doc.save(pdf)
    res = extract.extract(str(pdf), ocr.OcrConfig(max_pages=2), threading.Event())
    assert "first 2 of 5 pages" in res.note and "number 1" in res.text and "number 3" not in res.text
    stop = threading.Event()
    stop.set()
    with pytest.raises(ocr.Stopped):
        extract.extract(str(pdf), ocr.OcrConfig(), stop)


def test_office_and_plain_text(tmp_path):
    ev, c = threading.Event(), ocr.OcrConfig()
    docx = tmp_path / "a.docx"
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:t>Mietvertrag</w:t></w:p><w:p><w:t>R&amp;D</w:t></w:p>")
    res = extract.extract(str(docx), c, ev)
    assert "Mietvertrag" in res.text and "R&D" in res.text
    txt = tmp_path / "a.txt"
    txt.write_bytes("Gr\u00fc\u00dfe".encode("cp1252"))  # legacy encoding must not crash
    assert "Gr" in extract.extract(str(txt), c, ev).text
    (tmp_path / "bad.docx").write_bytes(b"not a zip")
    with pytest.raises(RuntimeError):
        extract.extract(str(tmp_path / "bad.docx"), c, ev)
    assert extract.extract(str(tmp_path / "x.doc"), c, ev).text is None
