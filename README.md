# Electoral Roll PDF to Excel Extractor

Local, deterministic pipeline and FastAPI Review Studio for converting Indian electoral roll PDFs into verified Excel workbooks (`Voters`, `Review`, and `Summary`) without guesswork, character auto-correction, or LLMs.

## Features
- **Page Classification & Logging**: Renders every page at 300 DPI via PyMuPDF (`400 DPI` retry on weak cards), classifies `COVER`, `MAPS_PHOTOS`, `VOTER_GRID`, `ADDITIONS`, `DELETIONS`, `CORRECTIONS`, and `SUMMARY` pages, and treats unclassifiable pages as errors rather than silent skips.
- **OpenCV Card Border Detection**: Deskews pages and detects bordered cards dynamically (no hardcoded 3×10 grid), ordering cards left-to-right and top-to-bottom.
- **Zone OCR & Enlarged-Crop Cross-Check**: Crops serial digits (digits-only OCR), EPIC area (`A-Z0-9/`), and text block (excluding the photo box). Flags mismatches on enlarged crops instead of guessing look-alike characters (`O`/`0`, `1`/`I`).
- **Config-Driven Label Parsing**: Reads printed labels from [`config/labels.json`](config/labels.json), handles wrapped multi-line names/relations/house numbers, preserves `House No` as text, and fills `Father Name` only when the label is `Father`.
- **Deleted Marks & Supplements**: Detects `#` and `E`/`S`/`R`/`M`/`Q` badges plus diagonal `DELETED` watermarks, suppresses stamp noise before OCR, retains deleted entries (`Status = DELETED`), and merges Additions/Deletions/Corrections while logging originals.
- **Validation & Reconciliation**: Exports one `.xlsx` workbook with `Voters` (13 columns), `Review` (flagged rows with embedded card images), and `Summary` (`VERIFIED` or `NOT VERIFIED` with failing checks and pages involved).
- **Review UI & Batch Processing**: FastAPI studio with single/batch PDF upload, side-by-side card image inspection, inline editing, and re-reconciled Excel/ZIP downloads.

## Project Structure
- `main.py` — CLI for single PDF or batch directory conversion
- `server.py` / `run_app.py` — FastAPI server and launcher for the Review Studio
- `config/labels.json` — Printed field labels, known genders, and deletion codes
- `src/` — Pipeline modules (`pdf_processor.py`, `page_classifier.py`, `layout_detector.py`, `voter_card_detector.py`, `ocr_engine.py`, `field_extractor.py`, `status_detector.py`, `voter_id_validator.py`, `summary_parser.py`, `cross_verifier.py`, `validator.py`, `excel_exporter.py`, `pipeline.py`, `models.py`)
- `static/` — Review UI (`index.html`, `app.js`, `style.css`)
- `tests/` — Unit and integration test suite

## Requirements
- Python 3.10+
- Tesseract OCR (`eng` language data; auto-detected on Windows at `C:\Program Files\Tesseract-OCR\tesseract.exe` or via `TESSERACT_CMD`)
- Python packages: `pip install -r requirements.txt`

## Usage
```bash
# Single PDF
python main.py "path/to/roll.pdf" -o output

# Batch folder
python main.py "path/to/pdf_folder" -o output --workers 6

# Start Review Studio & Batch Web UI
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

## Tests
```bash
python -m unittest discover -s tests -v
```
