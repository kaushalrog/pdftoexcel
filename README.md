# Sheetlift PDF to Excel

Run with Python 3.12 and Tesseract installed on the server. Install language data for each OCR language you need.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run_app.py
```

Open [the general converter](http://127.0.0.1:8000/) or [electoral roll review](http://127.0.0.1:8000/static/rolls.html). The CLI below remains specific to electoral rolls.

Choose a PDF up to 50 MiB and 300 pages, or try the built-in sample. The general converter returns one worksheet per page. It reads embedded words directly, detects ruled tables and uses a trained spacing classifier for borderless layouts. Pages without words go through Tesseract. Force OCR helps with partial text layers, while Text lines keeps prose together. Skip OCR leaves image-only pages blank. Keep as text preserves numeric strings including original separators. General uploads may be spooled to temporary files by FastAPI. No permanent general conversion history is maintained.

Check scans, reading order, sparse columns, merged cells and rotated or handwritten content against the original. Automatic mode may miss images alongside embedded text. Unlock encrypted files first. The app is intended for local use. Do not expose sensitive uploads to a public deployment without authentication, resource controls and retention policies.

## Training and measurement

```sh
python -m training.train_spacing
python -m training.benchmark_workbook
python -m pytest -q
```

Training fits a logistic regression on 60,000 simulated gaps and writes src/spacing.json. Restart after retraining. OCR uses installed Tesseract models. The Qwen electoral-roll adapter is separate.

The benchmark compares values at exact cell addresses, counting extra and missing cells as errors. It measures PDF bytes to XLSX bytes, excluding browser, upload and worker startup. On this Mac, 24 development PDFs matched 2,016/2,016 cells. A separate 12-page synthetic validation set matched 480/480 digital and 480/480 scanned cells, with median times of 5.2 ms and 361 ms respectively. These clean English layouts do not establish 99% accuracy for arbitrary documents.

## Electoral Roll PDF to Excel Extractor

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

### Parallel English scan processing

The Docker build ships pinned MuPDF and Tesseract WebAssembly packages plus the English OCR data on the same origin. For a local checkout run `cd browser-ocr && npm install --ignore-scripts && sh install.sh /path/to/eng.traineddata` before starting the app. Without those assets the original server OCR remains available.

On supported browsers the converter renders pages one at a time and runs up to three recognition workers by default. For documents of at least 12 pages, desktops reporting eight or more logical CPUs can use four workers. Mobile devices and devices reporting at most 4 GB of memory use one worker. It sends word coordinates and text to the workbook API. Mixed documents and fallback conversions send the source PDF too. Device speed, first-use asset downloads and Render startup affect elapsed time. API clients uploading only a file continue to use server OCR. Do not upload sensitive records to an untrusted deployment.

### Automatic electoral-roll export

On the main page, Auto-detect combines recognized English electoral cards and labeled voter tables into one Voters worksheet. It keeps the seven columns Serial No, Voter ID, Name, Father Name, House No, Age and Gender. Cards marked for deletion are skipped. An explicit deletion list can also remove earlier entries by voter ID. Other family relationships leave Father Name blank. Yellow cells mark disagreements between OCR scales, inferred serials and missing or malformed fields. They do not identify every OCR error.

The portrait grid detector looks for repeated card borders, serial boxes and photo boxes. For the common three-column layout it checks badges together with heavy overprinted strokes, even when a PDF contains a partial OCR layer. Unfamiliar stamps, non-English labels, skewed scans and layouts without these features may not be recognized. Compare the output count and flagged values against the source. Covers and unrecognized pages are omitted when a voter sheet is generated. Use Text lines for general text extraction or Advanced roll review to inspect cards manually.

### Browser line recognition for English voter cards

For matching three-column grids, a 170 KB convolutional CTC reader checks the first Tesseract pass. It reads 16-pixel strips of the ID, name, father, house and age fields. The server checks format, score and edit distance before accepting corrections. Disagreements stay highlighted. The worker retries wrapped or incomplete cards and falls back to two-scale recognition if the model cannot load or the grid does not match. File-only API calls use the existing server reader.

To retrain locally, install PyTorch in a development environment with the project dependencies and browser assets. Run from the repository root with a reviewed workbook in original active serial order.

```sh
python training/train_lines.py roll.pdf reviewed.xlsx candidate.bin --holdout
```

This reserves every fifth active voter starting with the first. Compare the corresponding output rows against the reference before fitting on all rows without the flag. Check unseen documents separately. Deploy only the validated weights as static/letters.bin. Keep reference files, OCR responses, crops and intermediate training data private.

On high-resolution image-only pages with a matching electoral grid, the browser detects boxes on a reduced preview and reads the original pixels. It separates voter ID letters and digits, checks matching letter shapes within that page, and retries incomplete cards. Corrections with competing OCR readings are highlighted. This path runs in the main browser upload flow. Speed varies by device, PDF layout and scan quality.

Run the worker checks with `node --test tests/roll_reader.test.cjs` and the API suite with `python -m pytest -q`. For a real-document check, compare the seven fields against the printed cards on randomly sampled pages, including blank father fields for other relationships. Check missing and duplicate serials separately. Format validation alone cannot measure field accuracy.
