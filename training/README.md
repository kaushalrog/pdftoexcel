# Training Pipeline — >98% Field Accuracy on Unseen Electoral Rolls

100% **local & open-source** training stack:
- **Phase 1 (Now):** English electoral rolls (`eng`)
- **Phase 2 (Next):** Multi-Dravidian languages (`tel`, `tam`, `kan`, `mal`) using the exact same dataset schema and evaluation gate.

## Target Architecture (Hybrid Ensemble)

1. **Card Detection:** Existing OpenCV grid detector (plus optional YOLO fallback for severely degraded borders).
2. **Primary Fast OCR:** **Tesseract 5** + **PaddleOCR (PP-OCRv4/v5)** fine-tuned on your real crops.
3. **Hard-Case Tie-Breaker (only ~5–10% flagged/disagreed cards):** Locally fine-tuned **Qwen2.5-VL-3B-Instruct (QLoRA)** running on GPU/Apple Silicon.
4. **Deterministic Validation:** EPIC format (`[A-Z]{3}[0-9]{7}`), serial sequence, age range, gender normalization, and summary reconciliation.

## Data Requirements (for unseen ≥98% generalization)

- Collect **100+ distinct rolls/PDFs** (~3,000–30,000 voter cards) spanning:
  - Clean digital PDFs
  - Scanned / low-DPI / skewed PDFs
  - Watermarked / stamped / `DELETED` cards
  - Multiple states/constituencies & printer layouts
- **CRITICAL:** Split `train / val / test` **by PDF/constituency** (never random cards). That guarantees the test metric measures *unseen* documents.

## Expected Workflow

```bash
# 1. Place each reviewed job folder under raw_data/<pdf_id>/ containing:
#      voters.xlsx   (human-verified ground truth)
#      crops/        (P001_C01.png, P001_C02.png, ...)
#
# 2. Build leakage-free train / val / test splits (80 / 10 / 10 by PDF)
python training/prepare_dataset.py --input-dir raw_data --output-dir dataset --lang eng

# 3. Augment ONLY the training split (noise, skew, blur, JPEG, faint stamps)
python training/augment_crops.py --dataset-dir dataset --copies 2

# 4. Evaluate baseline pipeline accuracy vs ground truth (must pass >= 98.0%)
python training/eval_accuracy.py --pred output/test_roll/voters.xlsx --gt raw_data/test_roll/voters.xlsx --target 98.0

# 5. Fine-tune Qwen2.5-VL-3B QLoRA on Colab / Kaggle T4 GPU (or local GPU)
python training/train_qwen2vl_lora.py --train dataset/qwen_train.jsonl --val dataset/qwen_val.jsonl --out checkpoints/qwen2vl_eng_lora

# 6. Fine-tune PaddleOCR PP-OCRv4 recognition (optional fast pass engine)
#    Use training/paddle_rec_config.yml with PaddleOCR tools/train.py
```

## Phase 2: Expanding to Dravidian Languages (`tel`, `tam`, `kan`, `mal`)

1. Run the same pipeline with `--lang tel` (or `tam`, `kan`, `mal`, or `multi_dravidian`).
2. Add the script's character dictionary (`ppocr/utils/dict/...`) to `paddle_rec_config.yml`.
3. Keep a **separate unseen test set per language** and require `>= 98.0%` exact field accuracy on each before deploying.
4. Keep **no training** on Render's free tier — train on Kaggle/Colab T4 GPU or local Apple Silicon, then export only the final weights for inference.
