# Electoral Roll PDF to Excel Extractor

Local, deterministic two-pass pipeline and FastAPI Review Studio for converting Indian electoral roll PDFs into a strict 7-column `voters.xlsx` workbook plus a separate `verification_report.xlsx` audit workbook without guesswork, character auto-correction, or LLMs.

## Outputs
- **`voters.xlsx`** (1 sheet `Voters`, exact 7 columns): `Serial No | Voter ID | Name | Father Name | House No | Age | Gender`
  - Stores `Voter ID` and `House No` as Excel text (`@`), keeps original script, fills `Father Name` only when the card label says `Father`, excludes `DELETED` entries (listed in `verification_report.xlsx`), and highlights doubtful cells yellow (`#FFFF00`).
- **`verification_report.xlsx`** (6 sheets): `Summary & Checks`, `Doubtful Cells & Crops` (with card image & all readings), `Deleted Entries` (with card crops), `Non-Father Relations`, `Reverification Log`, and `Page & Supplement Log`.
- **`crops/`**: Saved cropped PNG images for every detected card (`pXXX_cYY.png`).

## Two-Pass Pipeline
- **Step 1 — Extract (`300 DPI`)**: Deskew pages, detect card borders with OpenCV (rebuilding missed occupied grid slots from neighbouring cards and skipping empty positions), crop serial/EPIC/text zones excluding the photo, OCR with Tesseract (`eng` + roll script, auto-detecting language), apply label-based parsing (including 2-line wrapped names/relations), detect `DELETED` stamps and supplements, and write initial `voters.xlsx`.
- **Step 2 — Re-Verify (`400 DPI`, separate pass)**: Reopen `voters.xlsx` and check every active row against its card re-rendered at 400 DPI using two additional preprocessing variants (grayscale upscaled and adaptive threshold, plus watermark removal / optional PaddleOCR when available). Fills a blank or replaces an existing value only when at least two reads agree and pass validation checks; infers missing serials from neighbours only when both sides confirm sequence; highlights unresolved disagreements yellow and logs card crops + all readings to `verification_report.xlsx`.
- **Review UI & Batch Processing**: FastAPI studio with single/batch PDF upload, side-by-side card image inspection, inline editing, and `voters.xlsx` / `verification_report.xlsx` / ZIP downloads.

## Project Structure
- `main.py` — CLI for single PDF or batch directory conversion
- `server.py` / `run_app.py` — FastAPI server and launcher for the Review Studio
- `config/labels.json` — Printed field labels, known genders, and deletion codes
- `src/` — Pipeline modules (`pdf_processor.py`, `page_classifier.py`, `layout_detector.py`, `voter_card_detector.py`, `ocr_engine.py`, `field_extractor.py`, `status_detector.py`, `voter_id_validator.py`, `summary_parser.py`, `cross_verifier.py`, `reverifier.py`, `excel_exporter.py`, `pipeline.py`, `models.py`)
- `static/` — Review UI (`index.html`, `app.js`, `style.css`)
- `tests/` — Unit and integration test suite

## Requirements
- Python 3.10+
- Tesseract OCR (`eng` language data; auto-detected on Windows at `C:\Program Files\Tesseract-OCR\tesseract.exe` or via `TESSERACT_CMD`)
- Python packages: `pip install -r requirements.txt`

## Usage
```bash
# Single PDF (writes voters.xlsx, verification_report.xlsx, and crops/ under output/roll_1)
python main.py "path/to/roll.pdf" -o output/roll_1

# Batch folder
python main.py "path/to/pdf_folder" -o output --workers 4

# Start Review Studio & Batch Web UI
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

## Tests
```bash
python -m unittest discover -s tests -v
```
