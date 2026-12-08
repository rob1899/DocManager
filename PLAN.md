# DocManager – Implementation Plan

## 1. Goal
A local, single-user, Windows-only document manager that indexes documents across local folders and cloud storage (Google Drive now, OneDrive later). It provides keyword and tag search, OCR for scanned PDFs, duplicate review, and a sleek web UI.

## 2. Confirmed decisions
| Topic | Decision |
|---|---|
| File storage | Files stay in place. Cloud files are downloaded to a temp folder only for OCR, then deleted. |
| OCR storage | Text stored in the central SQLite DB (with FTS5). Not in sidecar files. |
| Deletions | Marked as `deleted` in the index. Tags and OCR text are kept. |
| Moves | Cloud: detected via stable file IDs. Local: matched by content hash + size among records whose paths disappeared. Record path is updated. |
| Tags | Flat, colored, multi-select. Kinds: user tags, auto `fileyear:` tag, `docyear:` tag. |
| Tag filter logic | Toggle between AND and OR. |
| Document date | Extracted from file name, title, and OCR text. Configurable: suggest or auto-apply. |
| Duplicates | Exact: content hash. Candidates: same name + same size, sent to a review tab (download, hash check, dismiss). |
| Discovery | Once daily in the background, plus a "Scan now" button. Configurable. |
| Recently added | Based on the time the app first discovered the file. |
| OCR languages | DE, FR, EN. Skip files that already have a text layer. |
| Text extraction vs. OCR | Two separate background queues. **Text queue** (automatic, no Tesseract): reads text stored in the file: PDF text layers, `.docx`, `.odt`, `.xlsx`, `.txt`, `.md`, `.csv`. **OCR queue** (Tesseract): only PDF pages without a text layer and image files. The OCR queue starts only after the text queue has finished, so a missing Tesseract never blocks text extraction. |
| OCR trigger | Automatic after each scan for PDFs (setting `ocr.auto_extensions`, default `.pdf`). Images and everything else: only on demand via "OCR selected". Cloud placeholders follow `ocr.download_placeholders` in both queues. |
| Cloud file retry | A cloud placeholder (OneDrive / Drive) that fails in either queue is not marked failed at once: it stays pending and is tried one more time at the end of the same run. If it fails again it is marked failed with the real error. Other files, and "file not found", fail immediately. Workers report a `retried` counter. |
| Lock files | Office lock files (`~$...`) are ignored by the scan. |
| Not supported | Legacy binary `.doc` / `.xls` (no text extraction). |
| Scope | Single user, no login, Windows only, Python 3.14. |
| Out of scope | Delete, move, export operations on files. |

## 3. Architecture
- Backend: Python 3.14, FastAPI + Uvicorn, SQLite with FTS5.
- Frontend: plain HTML/CSS/JS served by FastAPI, no build step. PDF.js bundled locally.
- Cloud: Google Drive API v3 (`changes` endpoint) via OAuth desktop client; OneDrive via Microsoft Graph delta (later).
- Local: watched folders scanned by the same pipeline, SHA-256 hashes.
- Text queue (`text_worker.py`): PyMuPDF text layers, Office zip XML, plain text. Status in `documents.text_status` / `text_note`.
- OCR queue (`ocr_worker.py`): Tesseract (`deu+fra+eng`) for scanned pages and images. Status in `documents.ocr_status` / `ocr_note`. File-type routing lives in `filetypes.py`.
- Scheduler: in-process daily timer plus manual trigger.
- Backups: SQLite online backup to configurable destination (local and/or Google Drive).

## 4. Data model (SQLite)
`sources`, `documents`, `documents_fts` (FTS5), `tags`, `document_tags`, `duplicate_candidates`, `settings`, `jobs`. See `docmanager/db.py` for the authoritative schema.

## 5. Settings menu (nothing hardcoded)
Scanning paths, scan schedule, tags (create/rename/delete/recolor/order), default AND/OR logic, document-date sources and mode, OCR (enable, languages, Tesseract path, temp folder), backup (destination, schedule, retention), accounts, appearance.

## 6. Features
Discovery and sync, duplicate review tab, tags and batch tagging, search (FTS5 BM25 + tag filters), preview pane (PDF.js/images), Recently added tab, OCR pipeline, backups.

## 7. Phases
1. Core: scaffold, schema + FTS5, settings store, local scanning, move/delete tracking. **(done)**
2. Tags and search: tag CRUD with colors, batch tagging, keyword search, AND/OR filters, Recently added, hierarchical tags, location tags, external PDF viewer, daily auto scan. **(done)**
3. ~~Google Drive / OneDrive via OAuth~~ **dropped**: both clouds are scanned through their local mirror folders.
4. OCR: background worker, Tesseract (DE/FR/EN), per-page text-layer check, Office/text extraction, status UI. **(done)** Later split into a text queue (direct extraction, automatic) and an OCR queue (Tesseract, after the text queue), with OCR on demand for images, "OCR selected", and a daily database backup after the auto scan. **(done)**
5. Duplicates and dates: candidates, review tab, document-date extraction.
6. Backups and settings polish.
7. OneDrive (needs Azure app registration).

## 8. Setup prerequisites (user actions)
- Google Cloud: use `gcloud` to select/create a project and enable the Drive API; create the OAuth consent screen and Desktop OAuth client in the console; download the JSON. Apps in "Testing" status may require periodic re-authorization (verify current policy).
- Tesseract: install the UB-Mannheim Windows build with DE, FR, EN data, or set its path in Settings.
- Azure: only for Phase 7.

## 9. Testing
pytest unit tests (date extraction, tag AND/OR, move detection, duplicates, settings), integration tests with temp folders and a fake Drive connector, OCR test with sample scans, manual UI checks.

## 10. Open items
Default backup retention/schedule; Drive OAuth scope (decide in Phase 3); single vs. multiple Google accounts (assumed one).
