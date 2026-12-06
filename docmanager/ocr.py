"""Tesseract access and the shared OCR configuration / result types."""
import os
import subprocess
from dataclasses import dataclass, field

from . import settings

MAX_TEXT_CHARS = 2_000_000   # cap on indexed text per document
TESSERACT_TIMEOUT = 300      # seconds per page
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class OcrUnavailable(Exception):
    """Tesseract is missing or misconfigured: the whole run should stop, documents stay pending."""


class Stopped(Exception):
    """The user asked the worker to stop."""


@dataclass
class OcrConfig:
    exe: str = ""
    lang_list: list = field(default_factory=lambda: ["deu", "fra", "eng"])
    dpi: int = 300
    max_pages: int = 200
    temp_dir: str = ""
    download_placeholders: bool = True
    verified: bool = False

    @property
    def langs(self) -> str:
        return "+".join(self.lang_list)


@dataclass
class Result:
    status: str            # 'done' (OCR used) or 'skipped' (no OCR needed / possible)
    note: str
    text: str | None       # None = nothing to index
    has_text_layer: bool | None = None


def load_config(conn) -> OcrConfig:
    return OcrConfig(
        exe=settings.get(conn, "ocr.tesseract_path"),
        lang_list=list(settings.get(conn, "ocr.languages")),
        dpi=settings.get(conn, "ocr.dpi"),
        max_pages=settings.get(conn, "ocr.max_pages"),
        temp_dir=settings.get(conn, "ocr.temp_dir"),
        download_placeholders=settings.get(conn, "ocr.download_placeholders"))


def ensure_tesseract(cfg: OcrConfig) -> None:
    """Verify (once per run) that Tesseract exists and has every configured language."""
    if cfg.verified:
        return
    if not cfg.exe or not os.path.isfile(cfg.exe):
        raise OcrUnavailable(f"Tesseract not found at '{cfg.exe}' - set the path in Settings")
    try:
        out = subprocess.run([cfg.exe, "--list-langs"], capture_output=True, text=True,
                             timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OcrUnavailable(f"Cannot run Tesseract: {exc}")
    installed = {line.strip() for line in out.stdout.splitlines()[1:] if line.strip()}
    missing = [lang for lang in cfg.lang_list if lang not in installed]
    if missing:
        raise OcrUnavailable("Tesseract language data missing: " + ", ".join(missing))
    cfg.verified = True


def run_tesseract(cfg: OcrConfig, image_path: str) -> str:
    cmd = [cfg.exe, image_path, "stdout", "-l", cfg.langs]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=TESSERACT_TIMEOUT,
                              creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Tesseract timed out on a page")
    except OSError as exc:
        raise OcrUnavailable(f"Cannot run Tesseract: {exc}")
    if proc.returncode != 0:
        raise RuntimeError("Tesseract failed: " + proc.stderr.decode("utf-8", "replace")[:300])
    return proc.stdout.decode("utf-8", errors="replace")


def extract(path, cfg, stop):
    """Entry point used by the worker (implemented in extract.py)."""
    from . import extract as _extract
    return _extract.extract(path, cfg, stop)
