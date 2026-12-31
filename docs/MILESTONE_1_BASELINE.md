# Milestone 1: Code Audit, Security Controls, and Hand-Checked Baseline

## 1. Repository & Environment Audit
- **Python & Runtime**: Python `3.10.11`, SQLite `3.40.1`, `pytest 9.2.0`
- **Hardware**: NVIDIA GeForce RTX 4050 Laptop GPU (`6141 MiB` VRAM, CUDA UMD `13.3`); installed PyTorch build is currently `2.8.0+cpu` and ONNX Runtime (`1.23.2`) runs `CPUExecutionProvider`.
- **Installed Core Stack**: PyMuPDF (`1.28.2`), OpenCV (`4.13.0`), Pillow (`12.3.0`), NumPy (`2.2.6`), Pydantic (`2.13.4`), Pandas (`2.3.3`), OpenPyXL (`3.1.5`), FastAPI (`0.139.0`), Uvicorn (`0.51.0`), Streamlit (`1.42.2`), Transformers (`4.57.0`), Tesseract (`pytesseract 0.3.13`, `eng` + `osd` traineddata installed), RapidOCR (`rapidocr-onnxruntime`).
- **Missing Optional ML Packages (scheduled for Milestones 3/7/8)**: `paddleocr`, `ultralytics` (YOLO), CUDA-enabled `torch` wheel for GPU LoRA/YOLO fine-tuning.
- **Sample Corpus**: `140` unique electoral roll PDFs scanned across local `PDF/` and `uploads/`:
  - `139` files at `1983.0 x 2806.0` pts (`36` with `GlyphLessFont` OCR text layer, `103` pure image scans).
  - `1` compressed low-DPI file at `587.0 x 831.0` pts (`AAAAAD+GlyphLessFont` overlay).

## 2. Security, Privacy & Modular Architecture Established
- **PII-Safe Logging**: Added `src/security/logging_filter.py` (`PIIRedactingFilter`, `redact_pii`, `configure_secure_logging`) to scrub EPIC IDs, labelled names, house numbers, and raw OCR fields from application logs while preserving job IDs, page counts, and error statuses.
- **Git Hygiene**: Updated `.gitignore` to exclude `data/`, `ground_truth/`, `training/`, `review_feedback/`, `models/`, `logs/`, `*.db`, `*.sqlite*`, `*.pt`, `*.onnx`, alongside `*.pdf`, `*.xlsx`, and `crops/`.
- **Extended Package Layout**: Created modular package namespaces under `src/`: `ingestion`, `profiles`, `detection`, `ocr`, `extraction`, `validation`, `review`, `feedback`, `training`, `export`, `security`, `evaluation`, and `db`.

## 3. Hand-Checked Ground Truth & Baseline Evaluation (60 Cards Across 4 PDFs)
Evaluated via `src/evaluation/metrics.py` against `data/ground_truth/hand_checked_v1.jsonl` (`60` visually transcribed cards: `57` active, `3` stamped `DELETED`):

| Metric / Field | Baseline Result | Auto-Accepted Error Rate | Notes |
|---|---:|---:|---|
| Card Detection Recall | 100.00% (60/60) | — | All 60 sampled cards localized |
| Deleted/Active Status Accuracy | 100.00% (60/60) | — | Matches active additions cleanly even when deleted EPIC reappears in additions |
| Full-Row Exact Match (Active) | 84.21% (48/57) | — | Range: `66.67%` (150 DPI scan) to `100.00%` (high-res overlay) |
| Serial No Exact Match | 100.00% (57/57) | 0.00% (0/57) | `CER 0.00%`, `WER 0.00%`, `flagged=0` |
| Voter ID Exact Match | 100.00% (57/57) | 0.00% (0/57) | `CER 0.00%`, `WER 0.00%`, `flagged=0` |
| Name Exact Match | 91.23% (52/57) | 5.45% (3/55) | `CER 1.40%`, `WER 7.02%`, `flagged=2`, `errors=5` |
| Father Name Exact Match | 96.49% (55/57) | 1.79% (1/56) | `CER 0.43%`, `WER 1.75%`, `flagged=1`, `errors=2` |
| House No Exact Match | 96.49% (55/57) | 3.51% (2/57) | `CER 0.88%`, `WER 3.51%`, `flagged=0`, `errors=2` (both blurry B/6->8/4 confusions) |
| Age Exact Match | 100.00% (57/57) | 0.00% (0/57) | `CER 0.00%`, `WER 0.00%`, `flagged=0` |
| Gender Exact Match | 100.00% (57/57) | 0.00% (0/56) | `CER 0.00%`, `WER 0.00%`, `flagged=1` |

### Key Baseline Gaps Identified for Milestones 2–5
1. **Degraded 150 DPI Scan Confusion**: Character confusions like `6->4` and `B->8` in house numbers (`5-36/B -> 5-34/8`, `5-36/8`) passed both Tesseract variants and were auto-accepted (`3.51%` error rate in House No on the 60-card sample).
2. **Spacing Around Single-Letter Initials**: Auto-accepted errors occurred when RapidOCR or Tesseract dropped space before/after single-letter initials (e.g., `GEETHA E -> GEETHAE`, `J SUDHAKAR -> JSUDHAKAR`).
3. **Full-Roll 150 DPI Serial Gaps**: While sampled pages reached 100% Serial No match, full-roll extraction on low-DPI compressed PDFs still leaves duplicate/skipped serials across dense middle pages.
4. **Milestone 1 Test Verification**: `pytest -v` -> `33 passed in 9.10s`.
