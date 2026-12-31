# Electoral Roll PDF to Excel Extractor

Local, deterministic two-pass pipeline and Enterprise FastAPI Review Studio for converting Indian electoral roll PDFs into a strict 7-column `voters.xlsx` workbook plus a separate `verification_report.xlsx` audit workbook without guesswork, character auto-correction, or external AI/LLM APIs.

## Outputs
- **`voters.xlsx`** (1 sheet `Voters`, exact 7 columns): `Serial No | Voter ID | Name | Father Name | House No | Age | Gender`
  - Stores `Voter ID` and `House No` as Excel text (`@`), keeps original printed script, fills `Father Name` only when the card label says `Father`, excludes `DELETED` entries (logged in `verification_report.xlsx`), and highlights doubtful cells yellow (`#FFFF00`).
- **`verification_report.xlsx`** (multi-sheet verification audit): `Summary & Checks`, `Doubtful Cells & Crops` (with card image & multi-engine readings), `Deleted Entries`, `Non-Father Relations`, `Reverification Log`, and `Page & Supplement Log`.
- **`crops/`**: Saved cropped PNG images for every detected card (`pXXX_cYY.png`).

## Two-Pass Extraction & Verification Pipeline
- **Page Audit & Layout Profiles**: Audits every page (`COVER`, `MAPS_PHOTOS`, `VOTER_GRID`, `ADDITIONS`, `DELETIONS`, `CORRECTIONS`, `SUMMARY`, `UNKNOWN`), rejects `GlyphLessFont` overlays automatically, fingerprints layout templates via `config/profiles/`, and tracks batch/job/page checkpoints in SQLite (`WAL` mode).
- **Dynamic Segmentation (Step 1 — 300 DPI)**: Deskews pages, detects card borders via OpenCV contours + morphological grid projection recovery + optional local ONNX/YOLO fallback, crops serial/EPIC/text zones excluding photos, runs script-aware OCR (`Tesseract 5` + `RapidOCR PP-OCRv4`), parses wrapped names and relations, detects `DELETED` stamps, and applies supplement additions/deletions/corrections.
- **Re-Verification (Step 2 — 400 DPI)**: Reopens `voters.xlsx` and checks every active row against 400 DPI upscaled grayscale, adaptive Otsu, and watermark-removed crops; only updates when multiple valid reads agree and highlights unconfirmed values yellow.
- **Enterprise Review Studio & RBAC Auth**: Split-pane light-slate FastAPI verification workbench (`static/`) featuring inline editing, zoomable card crop inspection, next-flagged navigation, reconciliation/page audit views, and role-based session auth (`/api/auth/*`, `/api/v2/review/*`).

## Project Structure
- `main.py` — CLI for single PDF or batch directory conversion
- `server.py` / `run_app.py` — FastAPI server and launcher (`http://127.0.0.1:8000`)
- `config/` — Printed field labels (`labels.json`) and versioned layout profiles (`profiles/`)
- `src/` — Core extraction pipeline plus modular Milestone packages (`db/`, `ingestion/`, `profiles/`, `detection/`, `ocr/`, `extraction/`, `validation/`, `export/`, `review/`, `feedback/`, `security/`, `training/`, `evaluation/`)
- `static/` — Review Studio web client (`index.html`, `app.js`, `style.css`)
- `docs/` — Milestone 1–9 implementation and benchmark accuracy reports
- `tests/` — Automated unit, integration, and regression test suite (50 tests)

## Usage
```bash
# Single PDF (writes voters.xlsx, verification_report.xlsx, and crops/ under output/roll_1)
python main.py "path/to/roll.pdf" -o output/roll_1

# Batch folder
python main.py "path/to/pdf_folder" -o output --workers 6

# Start Review Studio & Batch Web UI
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

## Tests
```bash
python -m pytest -v
```
