# Electoral Roll PDF to Excel Converter & Review Studio

A local, deterministic, privacy-preserving digitization platform for converting Indian Electoral Roll (Form 20) PDFs into verified, strictly formatted Excel workbooks (`voters.xlsx` + `verification_report.xlsx`), complete with SQLite checkpointing, dual-engine OCR consensus, reconciliation audits, and a split-pane FastAPI web workbench.

> **Core Integrity Principle:** The system **never guesses, translates, or auto-corrects** uncertain characters (such as `O`/`0`, `B`/`8`, or person names), **never calls external LLM or cloud OCR APIs**, and **never marks an output `VERIFIED`** while any reconciliation check or cell flag remains unresolved.

---

## Key Features

- **Strict 7-Column Output (`voters.xlsx`)**:
  - Exactly one sheet (`Voters`) containing `Serial No`, `Voter ID`, `Name`, `Father Name`, `House No`, `Age`, `Gender`.
  - Stores `Voter ID` and `House No` explicitly as Excel text (`@` number format) so leading zeros, slashes (`1-24/A`), and hyphens stay intact.
  - Fills `Father Name` **only** when the printed card label indicates `Father` (cards showing `Husband`, `Mother`, or `Other` leave `Father Name` blank in `voters.xlsx` and log the relationship under `Non-Father Relations`).
  - Excludes `DELETED` voters from `voters.xlsx` into `Deleted Entries` in the verification report while preserving printed script without transliteration.
- **Multi-Format PDF Intelligence (`src/ingestion/`)**:
  - Handles pure image scans, `GlyphLessFont` overlay rolls (automatically rejecting unreliable invisible text layers in favor of `IMAGE_OCR`), and compressed low-DPI scans.
  - Audits every page into explicit categories (`COVER`, `MAPS_PHOTOS`, `VOTER_GRID`, `ADDITIONS`, `DELETIONS`, `CORRECTIONS`, `SUMMARY`, or `UNKNOWN`), detecting duplicate, blank, rotated, and out-of-order pages without hardcoded page numbers.
- **Dynamic Card Segmentation & Photo-Excluded Cropping (`src/detection/`)**:
  - Deskews pages and detects cards dynamically using OpenCV border contours, morphological line-gap grid reconstruction (`MORPH_CLOSE` + `MORPH_OPEN`), neighbor slot inference for broken borders, and an optional local ONNX/Ultralytics single-class `voter_card` YOLO fallback.
  - Separates serial box, EPIC strip, and text block while masking/excluding the voter photograph (`photo_side` configurable per layout profile).
- **Two-Pass Dual-Engine OCR & Consensus (`300 DPI` → `400 DPI`)**:
  - **Step 1 (`300 DPI`)**: Extracts cards using Tesseract 5 + RapidOCR (`PP-OCRv4`) word/character evidence, label-anchored parsing (`config/labels.json`), multi-line wrapped name/relation joining, and red/black `DELETED` stamp & supplement handling.
  - **Step 2 (`400 DPI`)**: Reopens `voters.xlsx` and re-verifies every active row at 400 DPI using additional preprocessing variants (upscaled grayscale, adaptive Otsu thresholding, watermark removal, plus optional secondary OCR). Replaces or fills a cell only when multiple valid reads pass format rules and agree; infers missing serials only when both neighbors strictly confirm sequence; highlights remaining ambiguities yellow (`#FFFF00`).
- **Roll Summary Reconciliation & Verification Gates**:
  - Reconciles Mother Roll + Additions − Deletions and gender counts (`Male`, `Female`, `Third Gender`, `Net Total`) against the PDF's own Summary / Cover pages, plus card-to-row closure, serial continuity (`1..N`), duplicate active EPIC checks, and age (`18–120`) / printed gender rules.
  - Assigns `VERIFIED`, `NOT VERIFIED` (listing exact failing pages), or `UNCONFIRMED` (when summary counts are missing).
- **Enterprise Review Studio (`static/`) & Role-Based Audit (`src/review/`, `src/security/`)**:
  - Split-pane light-slate web UI supporting single and multi-PDF batch uploads, live progress tracking, inline table editing, side-by-side zoomable (`1×` / `1.5×` / `2.2×`) card crop inspection, **Next Flagged →** workflow navigation, reconciliation checkpoint & page-skew audit tabs, and role-based session sign-in (`viewer` / `reviewer` / `admin`).

---

## Processing Pipeline Architecture

```
PDF Upload / Batch Dir
  │
  ▼
[Ingestion & Page Audit] ──► SHA-256 Dedupe · SQLite Checkpoints · Font/Overlap Test · Page Classifying
  │
  ▼
[Layout Fingerprint]     ──► Match Approved Profile (config/profiles/) or Pause for Human Approval
  │
  ▼
[Dynamic Segmentation]   ──► Deskew ─► OpenCV Contours / Morph Grid ─► (YOLO Fallback) ─► Photo-Excluded Zones
  │
  ├──► [Step 1 · 300 DPI Extract] ──► Tesseract + RapidOCR ─► Label Parse ─► Stamps & Supplements ─► voters.xlsx
  │
  └──► [Step 2 · 400 DPI Re-Verify] ─► Grayscale / Otsu / Clean Retries ─► Multi-Read Agreement ─► Yellow Flags
  │
  ▼
[Cross-Reconciliation]   ──► Card Closure · Serial Order · Unique EPICs · Gender & Summary Totals
  │
  ▼
[Review Studio & Export] ──► voters.xlsx + verification_report.xlsx + RBAC Correction Feedback Loop
```

---

## Output Files & Workbook Schema

| Artifact | Contents & Validation Rules |
|---|---|
| **`voters.xlsx`** | Single sheet `Voters` containing strictly **7 columns**: `Serial No \| Voter ID \| Name \| Father Name \| House No \| Age \| Gender`. `Voter ID` and `House No` are formatted as text (`@`). Unresolved fields remain highlighted yellow (`#FFFF00`). Never drops cards silently. |
| **`verification_report.xlsx`** | 6 audit sheets: `Summary & Checks` (Verdict, Step 2 metrics, Check results, Roll Summary vs Extracted counts), `Doubtful Cells & Crops` (with embedded PNG card crops & multi-engine readings), `Deleted Entries` (excluded cards with crops), `Non-Father Relations`, `Reverification Log`, and `Page & Supplement Log`. |
| **`<pdf>_voters.xlsx` & `<pdf>_report.xlsx`** (`AuditedExcelExporter`) | Milestone 5–6 lifecycle exporter producing `<pdf>_voters.xlsx` plus an 8-sheet `<pdf>_report.xlsx` (`Count Checks`, `Doubtful Cells`, `Deleted Entries`, `Other Relations`, `Corrections`, `Failed Pages`, `Duplicates`, `Audit History`) verified by an automatic `openpyxl` round-trip reload check. |
| **`crops/pXXX_cYY.png`** | Cropped image evidence saved per page and reading-order card index for side-by-side inspection. |

---

## Project Structure

```
pdftoexcel/
├── main.py                              # CLI entrypoint (single PDF or batch directory)
├── server.py                            # FastAPI web app & REST API server
├── run_app.py                           # Convenience launcher opening http://127.0.0.1:8000
├── requirements.txt                     # Runtime & test dependencies
├── config/
│   ├── labels.json                      # Bilingual/OCR field label aliases, genders & deletion codes
│   └── profiles/
│       └── eci_ap_eng_v1.json           # Versioned 3-column ECI layout profile & zone ratios
├── src/
│   ├── config.py                        # DPI settings, Tesseract binary resolution, env toggles
│   ├── models.py                        # Pydantic data contracts & validation report models
│   ├── pdf_processor.py                 # PyMuPDF rasterization & embedded text/image inspection
│   ├── page_classifier.py               # Page categorization & cover/summary signal extraction
│   ├── image_preprocessor.py            # Grayscale, deskew, CLAHE, adaptive/Otsu & stamp cleanup
│   ├── layout_detector.py               # OpenCV grid contour detection & empty-vs-ink slot rebuild
│   ├── voter_card_detector.py           # Card zone splitter (serial, EPIC, text block, photo mask)
│   ├── ocr_engine.py                    # Tesseract + RapidOCR PP-OCRv4 engine & gap reconstruction
│   ├── field_extractor.py               # Label-anchored field & wrapped-name parser
│   ├── status_detector.py               # Deletion badge/stamp detection & supplement applier
│   ├── summary_parser.py                # Roll summary count parser
│   ├── voter_id_validator.py            # Non-mutating EPIC format validator
│   ├── cross_verifier.py                # Checkpoints & roll summary reconciliation engine
│   ├── reverifier.py                    # Step-2 400 DPI cross-verification pass
│   ├── excel_exporter.py                # voters.xlsx + verification_report.xlsx generator
│   ├── pipeline.py                      # Two-pass orchestrator wiring Steps 1 & 2
│   ├── db/sqlite_store.py               # WAL SQLite persistence (batches, jobs, pages, voters, auth)
│   ├── ingestion/{intake,page_auditor}.py
│   ├── profiles/profile_manager.py      # Layout fingerprinting & human approval gate
│   ├── detection/{card_detector,yolo_detector,zone_cropper}.py
│   ├── ocr/{script_config,dual_ocr}.py  # Script-aware DualOCREngine + 4-stage value decision
│   ├── extraction/label_position_extractor.py
│   ├── validation/{lifecycle,reconciler}.py
│   ├── export/audited_exporter.py       # Verified round-trip Excel exporter
│   ├── review/{review_service,router}.py
│   ├── feedback/correction_store.py     # PDF SHA-256 isolated 70/15/15 feedback store
│   ├── security/{auth,logging_filter}.py # PBKDF2-SHA256 RBAC & PII log redaction filter
│   ├── training/{dataset_gate,experiments}.py
│   └── evaluation/metrics.py            # CER, WER, full-row accuracy & auto-accept error metrics
├── static/
│   ├── index.html                       # Light-slate enterprise Review Studio markup
│   ├── style.css                        # Split-pane layout, tabular styles & zoom frame CSS
│   └── app.js                           # Interactive Review UI, batch polling, crop zoom & auth modal
├── docs/                                # Milestone 1–9 audit, design & benchmark reports
└── tests/                               # 50 automated unit, integration & regression tests
```

---

## Measured Accuracy & Benchmark Results

All accuracy figures are measured strictly against visually hand-transcribed cards (never inferred from OCR confidence alone). Full methodology and per-milestone findings live in [`docs/`](docs/MILESTONE_9_BATCH_ACCURACY.md).

### Unseen 3-PDF Full Batch Summary (Milestone 9)
Executed via `python main.py <folder> -o output/unseen_m9 --workers 6`:

| Roll PDF | PDF Type | Cards | Active Rows | Deleted | Roll Summary Reconciliation | Checks | Doubtful Cells | Verdict |
|---|---|---:|---:|---:|---|---:|---:|---|
| `1 THURPUPALLE.pdf` | Image scan (`1983×2806`) | 640 | 638 | 2 | Mother `632` + Add `8` − Del `2` = `638` (`M=322, F=316`) | 6/6 PASS | 15 | **`VERIFIED`** |
| `48 KOMARAGUNTA 2.pdf` | `GlyphLessFont` (`1983×2806`) | 822 | 809 | 13 | Mother `795` + Add `27` − Del `13` = `809` (`M=408, F=401`) | 6/6 PASS | 41 | **`VERIFIED`** |
| `6 ONTILLU HARIJANA WADA.pdf` | Image scan (`1983×2806`) | 798 | 797 | 1 | Mother `781` + Add `17` − Del `1` = `797` (`M=396, F=400, TG=1`) | 5/6 PASS | 12 | **`NOT VERIFIED`** (Page 32 serial mismatch `779`→`7719`) |

### Per-Column & Per-Quality Evaluation (`78` Hand-Checked Cards across 7 PDFs)
- **Locked Unseen Test Set (`18` cards across the 3 unseen rolls)**:
  - **Card Recall**: `100.00%` (`18/18`) | **Status Accuracy**: `100.00%` (`18/18`) | **Full-Row Exact Match**: **`88.89%`** (`16/18`)
  - **100.00% (`18/18`) Exact Match** on `Serial No`, `Voter ID`, `House No`, `Age`, and `Gender` (`0.00%` CER / `0.00%` auto-accepted error rate).
  - `Name`: **`94.44%`** (`17/18`, CER `0.40%`, auto-accepted error rate `5.56%`); `Father Name`: **`94.44%`** (`17/18`, CER `0.31%`, flagged `1`, auto-accepted error `0.00%`).
- **Combined 7-PDF Corpus (`75` Active + `3` Deleted = `78` Cards) by Scan Quality**:
  - `glyphless_1983x2806` (`18` cards): **`94.44%`** full-row exact (`Name` `100.00%`, `House No` `100.00%`, `Name` AA error `0.00%`)
  - `scan_only_1983x2806` (`42` cards): **`88.10%`** full-row exact (`Name` `92.86%`, `House No` `100.00%`, `Name` AA error `4.88%`)
  - `compressed_587x831` (`Booth 23` fixture, `15` active + `3` deleted): **`66.67%`** full-row exact (`Name` `80.00%`, `House No` `86.67%`, `Name` AA error `14.29%`)

---

## Requirements & Installation

### 1. System Prerequisites
- **Python**: `3.10+`
- **Tesseract OCR 5**: Install Tesseract with `eng` (plus required Indian script `traineddata` files for non-English rolls). On Windows, default install paths under `Program Files\Tesseract-OCR\tesseract.exe` are auto-detected, or set `TESSERACT_CMD`.

### 2. Python Dependencies
Core libraries pinned in `requirements.txt`:
`pymupdf`, `opencv-python`, `pillow`, `pytesseract`, `openpyxl`, `pandas`, `pydantic`, `rapidocr-onnxruntime`, `rapidfuzz`, `rich`, `fastapi`, `uvicorn`, `python-multipart`, `pytest`.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Environment Variables
| Variable | Default | Description |
|---|---|---|
| `TESSERACT_CMD` | Auto-detected | Explicit path to `tesseract.exe` / `tesseract` binary |
| `ENABLE_PADDLE_OCR` | `true` | Enables secondary neural OCR (`RapidOCR` / `PaddleOCR`) |
| `OCR_MIN_CONFIDENCE` | `65.0` | Minimum 0–100 OCR confidence threshold before flagging `REVIEW` |
| `ENABLE_AUTH` | `false` | Set `true` to enforce bearer token & role checks (`viewer`/`reviewer`/`admin`) on v2 review and profile endpoints |

---

## Usage

### Command Line (`main.py`)

```powershell
# Single Electoral Roll PDF (outputs voters.xlsx, verification_report.xlsx, and crops/)
python main.py "path/to/roll.pdf" -o output/roll_1

# Batch process all PDFs inside a folder with 6 parallel workers
python main.py "path/to/pdf_folder" -o output/batch_run --workers 6

# Save card bounding-box overlays and exit non-zero if reconciliation fails
python main.py "path/to/roll.pdf" -o output/roll_1 --labels-config config/labels.json --save-debug --debug-dir debug_images --fail-on-unverified
```

### Review Studio Web Application (`server.py` / `run_app.py`)

```powershell
# Option 1: Direct Uvicorn server
python -m uvicorn server:app --host 127.0.0.1 --port 8000

# Option 2: Launcher script (starts server + opens default browser)
python run_app.py
```

Open **`http://127.0.0.1:8000/`** in your browser.

#### REST API Endpoints
| Endpoint | Method | Purpose |
|---|---|---|
| `/` | `GET` | Serve Review Studio web interface |
| `/api/convert` | `POST` | Upload and extract a single PDF |
| `/api/convert-batch` | `POST` | Upload and queue multiple PDFs |
| `/api/jobs` | `GET` | List recent queued, running, and completed jobs |
| `/api/status/{job_id}` | `GET` | Poll job progress, reconciliation checkpoints, page logs, and extracted rows |
| `/api/batch/{batch_id}` | `GET` | Poll multi-PDF batch progress |
| `/api/card-image/{job_id}/{card_id}` | `GET` | Fetch cropped card PNG for side-by-side verification |
| `/api/save-edited/{job_id}` | `POST` | Persist inline Review Screen edits, re-run reconciliation, and regenerate Excel files |
| `/api/download/{job_id}/{file_type}` | `GET` | Download `voters`, `report`, or combined ZIP `bundle` |
| `/api/batch-download/{batch_id}` | `GET` | Download all batch Excel outputs as a single ZIP archive |
| `/api/auth/login`, `/logout`, `/me`, `/users` | `POST`/`GET` | Role-based operator authentication (`viewer`, `reviewer`, `admin`) |
| `/api/profiles/{profile_id}/approve` | `POST` | Approve a proposed layout profile version (`reviewer`+) |
| `/api/v2/review/{job_id}/decision`, `/history` | `POST`/`GET` | Record cell-level decisions (`EDIT_APPROVE`, `APPROVE`, `REJECT`, `UNREADABLE`) & inspect audit history |

---

## Testing & Verification

Run the complete test suite (`50` unit, integration, API, lifecycle, security, and regression tests):

```powershell
python -m pytest -v
```

### Milestone Documentation Reports
- [Milestone 1 — Repository Audit, PII Security & Hand-Checked Baseline](docs/MILESTONE_1_BASELINE.md)
- [Milestone 2 — SQLite Batch Intake, Page Auditor & Layout Profiles](docs/MILESTONE_2_INTAKE_PROFILES.md)
- [Milestone 3 — Dynamic OpenCV & YOLO Fallback Card Segmentation](docs/MILESTONE_3_DETECTION.md)
- [Milestone 4 — Script-Aware Dual OCR & Position Extraction Benchmark](docs/MILESTONE_4_OCR_EXTRACTION.md)
- [Milestone 5 — Voter Lifecycle, Summary Reconciler & Audited Excel Export](docs/MILESTONE_5_LIFECYCLE_EXCEL.md)
- [Milestone 6 — Human Review Studio, RBAC Auth & Feedback Store](docs/MILESTONE_6_REVIEW_AUTH.md)
- [Milestones 7–8 — Recognition Training Gate, ONNX Parity, LayoutLMv3 & Qwen2.5-VL Experiments](docs/MILESTONE_7_8_TRAINING_EXPERIMENTS.md)
- [Milestone 9 — Full Unseen Batch Test & Multi-Quality Accuracy Report](docs/MILESTONE_9_BATCH_ACCURACY.md)

---

## Privacy, Security & Git Hygiene
- **Local-First Execution**: All rendering, OCR, reconciliation, and SQLite state remain local by default.
- **PII Redaction**: [`PIIRedactingFilter`](src/security/logging_filter.py) scrubs EPIC IDs, voter names, and house numbers from application logs.
- **Excluded Runtime Data**: `.gitignore` strictly blocks `*.pdf`, `*.xlsx`, `*.xls`, `*.png`, `*.db`, `*.sqlite*`, `*.pt`, `*.onnx`, `PDF/`, `uploads/`, `output/`, `jobs_output/`, `crops/`, `data/`, `ground_truth/`, `training/`, `review_feedback/`, `models/`, and `logs/` from version control.
