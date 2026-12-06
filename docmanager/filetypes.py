"""Which file types are read directly (text queue) and which need Tesseract (OCR queue)."""

# Text is stored inside the file: read directly, never sent to Tesseract (PDFs: per-page layer check).
TEXT_EXTENSIONS = {".pdf", ".docx", ".odt", ".xlsx", ".txt", ".md", ".csv"}
# Pixels only: Tesseract is the only way to get text (on demand unless listed in ocr.auto_extensions).
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

ON_DEMAND_NOTE = "not queued: OCR on demand"
NO_OCR_NOTE = "no OCR needed: text is read directly"
UNSUPPORTED_NOTE = "no text extraction for this file type"
