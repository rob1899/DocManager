import json
import os
import re

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_PDF_VIEWER_CANDIDATES = (
    r"C:\Program Files\Tracker Software\PDF Editor\PDFXEdit.exe",
    r"C:\Program Files (x86)\Tracker Software\PDF Editor\PDFXEdit.exe",
    r"C:\Program Files\Tracker Software\PDF Viewer\PDFXCview.exe",
)


def _default_pdf_viewer() -> str:
    for candidate in _PDF_VIEWER_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return ""


def _default_location_roots() -> list:
    """Detect locally mirrored cloud folders: OneDrive (env vars) and Google Drive ('My Drive').

    The labels are abbreviated (OD, GD) to keep the location tags short."""
    roots, seen = [], set()
    for var in ("OneDriveCommercial", "OneDriveConsumer", "OneDrive"):
        path = os.environ.get(var)
        if path and path.lower() not in seen:
            seen.add(path.lower())
            roots.append({"label": "OD", "path": path})
    try:
        drives = os.listdrives()
    except (AttributeError, OSError):
        drives = []
    for drive in drives:
        path = os.path.join(drive, "My Drive")
        if os.path.isdir(path):
            roots.append({"label": "GD", "path": path})
    return roots


DEFAULTS = {
    "scan.auto_daily": True,
    "scan.last_auto_date": "",
    "scan.extensions": [".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
                        ".doc", ".docx", ".xls", ".xlsx", ".txt", ".odt"],
    "location.roots": _default_location_roots(),
    "tags.filter_logic": "and",
    "tags.fileyear_color": "#3b82f6",
    "tags.docyear_color": "#f59e0b",
    "tags.location_color": "#10b981",
    "docdate.sources": ["filename", "title", "ocr"],
    "docdate.mode": "suggest",
    "viewer.pdf_path": _default_pdf_viewer(),
    "ocr.enabled": True,
    "ocr.auto_after_scan": True,
    "ocr.auto_extensions": [".pdf"],  # other types are only processed on demand ("OCR selected")
    "ocr.dpi": 300,
    "ocr.max_pages": 200,
    "ocr.download_placeholders": True,
    "ocr.languages": ["deu", "fra", "eng"],
    "ocr.tesseract_path": r"C:\Users\Rob\AppData\Local\Tesseract-OCR\tesseract.exe",
    "ocr.temp_dir": "",
    "backup.local_dir": "",
    "backup.gdrive_folder": "",
    "backup.retention": 7,
    "backup.auto_after_scan": True,
    "backup.last": "",
    "ui.theme": "dark",
}


def _is_str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def validate(key, value) -> None:
    """Raise KeyError for unknown keys and ValueError for invalid values."""
    if key not in DEFAULTS:
        raise KeyError(key)
    if key == "tags.filter_logic" and value not in ("and", "or"):
        raise ValueError("tags.filter_logic must be 'and' or 'or'")
    if key.startswith("tags.") and key.endswith("_color"):
        if not (isinstance(value, str) and COLOR_RE.match(value)):
            raise ValueError(f"{key} must look like #rrggbb")
    if key == "location.roots":
        ok = isinstance(value, list) and all(
            isinstance(r, dict) and isinstance(r.get("label"), str) and r["label"].strip()
            and isinstance(r.get("path"), str) and r["path"].strip() for r in value)
        if not ok:
            raise ValueError("location.roots must be a list of {label, path} entries")
    if key in ("scan.auto_daily", "ocr.enabled", "ocr.auto_after_scan", "backup.auto_after_scan",
               "ocr.download_placeholders") and not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")
    if key in ("scan.extensions", "ocr.languages", "ocr.auto_extensions") and not _is_str_list(value):
        raise ValueError(f"{key} must be a list of strings")
    if key == "ocr.languages" and not all(re.fullmatch(r"[A-Za-z0-9_]+", v) for v in value):
        raise ValueError("ocr.languages entries may only contain letters, digits and '_'")
    if key == "ocr.languages" and not value:
        raise ValueError("ocr.languages must not be empty")
    if key == "ocr.dpi" and (not isinstance(value, int) or isinstance(value, bool)
                             or not 100 <= value <= 600):
        raise ValueError("ocr.dpi must be a whole number between 100 and 600")
    if key == "ocr.max_pages" and (not isinstance(value, int) or isinstance(value, bool)
                                   or value < 1):
        raise ValueError("ocr.max_pages must be a whole number >= 1")
    if key == "backup.retention" and (
            not isinstance(value, int) or isinstance(value, bool) or value < 1):
        raise ValueError("backup.retention must be a whole number >= 1")


def get_all(conn) -> dict:
    result = dict(DEFAULTS)
    for row in conn.execute("SELECT key, value FROM settings"):
        if row["key"] in DEFAULTS:  # ignore stale keys from older versions
            result[row["key"]] = json.loads(row["value"])
    return result


def get(conn, key):
    if key not in DEFAULTS:
        raise KeyError(key)
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else DEFAULTS[key]


def set_value(conn, key, value) -> None:
    validate(key, value)
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )
    conn.commit()
