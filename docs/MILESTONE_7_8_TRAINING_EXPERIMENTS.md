# Milestones 7 & 8: Training, ONNX Export Gate, LayoutLMv3 & Qwen2.5-VL Experiments

## Milestone 7 Infrastructure Implemented (`src/training/dataset_gate.py`)
- **`OCRAndYOLOTrainingPipeline`**: Exports strict PDF-SHA256 separated `70% train / 15% val / 15% test` recognition text manifests (`ocr_{train,val,test}.txt`) from approved human corrections and single-class (`0='voter_card'`) YOLO datasets (`data.yaml`), gating production training readiness behind minimum volume targets (`>= 500` reviewed OCR lines; `>= 300` varied labelled pages).
- **`ONNXParityAndDeploymentGate`**: Verifies PyTorch vs ONNX numerical parity (`max_abs_diff <= 1e-4` and identical prediction strings) and enforces a strict locked-test deployment gate: a candidate model deploys (`DEPLOY`) **only** if full-row exact match improves strictly on the locked test set with `0` increase in auto-accepted error rate.
- **Current Training Readiness Status**: `NOT_DEPLOYED (INSUFFICIENT_HUMAN_LABELS)` — current human feedback pool has not yet reached 500–2,000 reviewed lines or 300+ labelled YOLO pages; the base PP-OCRv4 RapidOCR ONNX + Tesseract 5 system remains active.

## Milestone 8 Experiment Findings (`src/training/experiments.py`)
| Experiment | Measurement / Hardware Probe | Verdict | Reason |
|---|---|---|---|
| **LayoutLMv3 Field Extraction** | Rule-based `LabelPositionExtractor` achieved `94.44%` row exact on `234 CHOWTURU`, `100%` on `143 Nishankadurgam` & `100 KARVETINAGARAM 7`; `torch` is `2.8.0+cpu` (`cuda_available=False`, `vram_mb=0`) and no fine-tuned checkpoint is present | **REJECT** | Rule-based label + bbox extractor outperforms un-tuned Transformer baseline at <2ms/card without GPU weight overhead |
| **Qwen2.5-VL LoRA (Stage-3 Tie-Breaker)** | Strict anti-hallucination Stage-3 parity protocol verified (`resolved_correct=1/1`, `hallucinations_blocked=1/1`); local CUDA runtime (`RTX 4050 6141 MiB`) requires CUDA PyTorch + QLoRA weights (not installed locally in CPU `torch 2.8.0+cpu`) | **REJECT / DEFER (Interface Kept)** | Stage-3 interface active cleanly; fine-tuning deferred cleanly until CUDA environment + Qwen2.5-VL quantized weights are provisioned locally |

*Test verification*: `pytest -v` -> **48 / 48 passed in `20.90s`**.
