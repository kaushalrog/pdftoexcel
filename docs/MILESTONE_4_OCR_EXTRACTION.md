# Milestone 4: Script-Aware Dual OCR & Label-Position Extraction Benchmark

## Components Implemented
- **Script Configuration & Evidence (`src/ocr/script_config.py`)**: Maps document script (`Latin`, `Devanagari`, `Telugu`, `Tamil`, `Kannada`, `Malayalam`, `Bengali`, `Gujarati`, `Gurmukhi`, `Oriya`) to Tesseract `<script>+eng` configuration, validates installed local traineddata explicitly without silent fallback, and models `CharEvidence`, `LineEvidence`, and `ZoneOCRResult`.
- **Dual-Engine OCR & 4-Stage Decision (`src/ocr/dual_ocr.py`)**:
  - Pairs **Tesseract 5** (`image_to_data` preserving word boxes and per-word/line confidences) and **RapidOCR PP-OCRv4** (`return_word_box=True` preserving per-character bounding boxes and confidences).
  - Enforces 4-stage decision logic: Stage 1 accepts agreeing valid engine reads; Stage 2 retries (`clean_gray`, `noblur_otsu`, `clahe_otsu`) with strict cross-engine guard against ambiguous OCR character confusions; Stage 3 VLM hook accepts candidates strictly matching an existing OCR read; Stage 4 routes remaining uncertainties to `NEEDS_REVIEW` / `MISSING` / `INVALID`.
- **Position & Label Extractor (`src/extraction/label_position_extractor.py`)**: Orders bounding boxes geometrically, normalizes accidental spaces inside printed label prefixes before `:` without mutating voter text, and fixes multi-character separator noise (`+:`) and substring label truncation (`House Numb` vs `House Numbor`).

## Benchmark Comparison vs Milestone 1 Baseline (60 Hand-Checked Cards Across 4 PDFs)
| Metric | Milestone 1 Baseline | Milestone 4 Dual-OCR | Change |
|---|---:|---:|---|
| Full-Row Exact Match (Active 57) | 84.21% (48/57) | **87.72% (50/57)** | **+3.51 pts** |
| Name Exact Match | 91.23% (52/57) | **94.74% (54/57)** | **+3.51 pts** |
| Name Auto-Accepted Error Rate | 5.45% (3/55) | **1.92% (1/52)** | **-64.8% fewer silent errors** |
| Name CER | 1.40% | **1.19%** | **-15.0% relative CER** |
| Father Name Exact Match | 96.49% (55/57) | **98.25% (56/57)** | **+1.76 pts** |
| Father Name CER | 0.43% | **0.11%** | **-74.4% relative CER** |
| House No Auto-Accepted Error Rate | 3.51% (2/57) | **0.00% (0/53)** | **All blurry 6/4 & B/8 conflicts flagged cleanly** |
| Status Accuracy (Active vs Deleted) | 100.00% (60/60) | **100.00% (60/60)** | **Maintained** |
| `143 Nishankadurgam.pdf` Row Exact | 91.67% (11/12) | **100.00% (12/12)** | **+8.33 pts** |
| `234 CHOWTURU.pdf` Row Exact | 83.33% (15/18) | **94.44% (17/18)** | **+11.11 pts** |

*Test suite verification*: `pytest -v` -> **42 / 42 passed in `18.22s`**.
