import subprocess
from pathlib import Path

from . import settings


def check_tesseract(conn) -> dict:
    """Report version and installed languages for the configured Tesseract."""
    exe = settings.get(conn, "ocr.tesseract_path")
    wanted = settings.get(conn, "ocr.languages")
    result = {"path": exe, "found": False, "version": None,
              "languages": [], "missing_languages": list(wanted)}
    if not exe or not Path(exe).is_file():
        return result
    try:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=15)
        langs = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return result
    first = (ver.stdout or ver.stderr).strip().splitlines()
    result["found"] = True
    result["version"] = first[0] if first else None
    result["languages"] = [l.strip() for l in langs.stdout.splitlines()[1:] if l.strip()]
    result["missing_languages"] = [l for l in wanted if l not in result["languages"]]
    return result
