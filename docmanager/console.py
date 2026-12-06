"""Human-readable progress lines for the command window (scan, OCR, backup).

Silent until setup() is called (the tests and imports stay quiet)."""
import logging
import sys

_logger = logging.getLogger("docmanager")


def setup() -> None:
    if _logger.handlers:
        return
    try:  # file names with unusual characters must never break the console output
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, OSError):
        pass
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    _logger.addHandler(handler)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def info(tag: str, message: str) -> None:
    """One line like '14:02:11  SCAN   new      invoice.pdf'."""
    _logger.info("%-6s %s", tag, message)
