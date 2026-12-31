"""Milestone 7: Dataset Builder, PaddleOCR/tesstrain/YOLO Training Prep, ONNX Parity Check, and Deployment Gate."""

import json
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import numpy as np

from src.evaluation.metrics import VOTER_COLUMNS, evaluate_against_ground_truth
from src.feedback.correction_store import CorrectionStore


class OCRAndYOLOTrainingPipeline:
    """
    Prepares PDF-isolated train/val/test datasets from reviewed human corrections:
    - Enforces recommended dataset thresholds (>=500 lines for OCR rec; >=300 pages for YOLO) unless smoke-tested.
    - Generates PaddleOCR / tesstrain line manifests and YOLO single-class 'voter_card' manifests cleanly.
    """

    def __init__(self, correction_store: CorrectionStore, work_dir: Path):
        self.correction_store = correction_store
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)

    def build_ocr_recognition_dataset(self, min_train_lines: int = 500) -> Dict[str, Any]:
        """Export strict PDF-split train/val/test recognition text manifests from approved feedback."""
        splits = {"train": [], "val": [], "test": []}
        for sp in splits:
            samples = self.correction_store.list_samples(split=sp, approved_only=True)
            manifest_path = self.work_dir / f"ocr_{sp}.txt"
            lines_out = []
            for s in samples:
                label = str(s.get("corrected_value") or "").strip()
                cpath = str(s.get("crop_path") or "").strip()
                if label and cpath and Path(cpath).exists():
                    lines_out.append(f"{cpath}\t{label}")
                    splits[sp].append(s)
            manifest_path.write_text("\n".join(lines_out), encoding="utf-8")

        ready = len(splits["train"]) >= min_train_lines
        return {
            "counts": {k: len(v) for k, v in splits.items()},
            "min_required_train_lines": min_train_lines,
            "ready_for_production_finetune": ready,
            "manifests": {k: str(self.work_dir / f"ocr_{k}.txt") for k in splits},
            "reason": "Meets minimum line threshold" if ready else f"Need >= {min_train_lines} reviewed lines (have {len(splits['train'])})",
        }

    def build_yolo_dataset(
        self,
        labelled_pages: List[Dict[str, Any]],  # [{"pdf_sha256", "image_path", "width", "height", "boxes": [(x,y,w,h),...]}]
        min_pages: int = 300,
    ) -> Dict[str, Any]:
        """Export single-class (0='voter_card') YOLO dataset strictly split by PDF SHA-256 + data.yaml."""
        counts = {"train": 0, "val": 0, "test": 0}
        for sp in counts:
            (self.work_dir / "yolo" / sp / "images").mkdir(parents=True, exist_ok=True)
            (self.work_dir / "yolo" / sp / "labels").mkdir(parents=True, exist_ok=True)

        for idx, pg in enumerate(labelled_pages):
            sp = CorrectionStore.assign_pdf_split(pg["pdf_sha256"])
            img_p = Path(pg["image_path"])
            if not img_p.exists():
                continue
            pw, ph = float(max(1, pg["width"])), float(max(1, pg["height"]))
            stem = f"pg_{idx:05d}"
            shutil.copy2(str(img_p), str(self.work_dir / "yolo" / sp / "images" / f"{stem}{img_p.suffix or '.png'}"))
            lbl_lines = []
            for (bx, by, bw, bh) in pg.get("boxes", []):
                cx = max(0.0, min(1.0, (bx + bw / 2.0) / pw))
                cy = max(0.0, min(1.0, (by + bh / 2.0) / ph))
                nw = max(0.001, min(1.0, bw / pw))
                nh = max(0.001, min(1.0, bh / ph))
                lbl_lines.append(f"0 {cx:.6f} {cy:.6f} {nw:.6f} {nh:.6f}")
            (self.work_dir / "yolo" / sp / "labels" / f"{stem}.txt").write_text("\n".join(lbl_lines), encoding="utf-8")
            counts[sp] += 1

        yaml_path = self.work_dir / "yolo" / "data.yaml"
        yaml_path.write_text(
            f"path: {(self.work_dir / 'yolo').resolve()}\ntrain: train/images\nval: val/images\ntest: test/images\nnc: 1\nnames: ['voter_card']\n",
            encoding="utf-8",
        )
        ready = sum(counts.values()) >= min_pages
        return {
            "counts": counts,
            "data_yaml": str(yaml_path),
            "ready_for_production_training": ready,
            "reason": "Meets 300-page YOLO target" if ready else f"Need >= {min_pages} varied labelled pages (have {sum(counts.values())})",
        }


class ONNXParityAndDeploymentGate:
    """Validates ONNX numerical/output parity and blocks model deployment unless it beats baseline on locked test set."""

    @staticmethod
    def check_onnx_parity(
        pytorch_outputs: List[np.ndarray],
        onnx_outputs: List[np.ndarray],
        pytorch_texts: Optional[List[str]] = None,
        onnx_texts: Optional[List[str]] = None,
        max_abs_tol: float = 1e-4,
    ) -> Dict[str, Any]:
        if len(pytorch_outputs) != len(onnx_outputs) or not pytorch_outputs:
            return {"passed": False, "max_abs_diff": float("inf"), "text_exact_match": False, "reason": "Empty or mismatched sample count"}

        max_diff = max(float(np.max(np.abs(np.asarray(a) - np.asarray(b)))) for a, b in zip(pytorch_outputs, onnx_outputs))
        text_ok = True
        if pytorch_texts is not None and onnx_texts is not None:
            text_ok = list(pytorch_texts) == list(onnx_texts)
        passed = (max_diff <= max_abs_tol) and text_ok
        return {
            "passed": passed,
            "max_abs_diff": round(max_diff, 8),
            "text_exact_match": text_ok,
        }

    @staticmethod
    def should_deploy(
        baseline_metrics: Dict[str, Any],
        candidate_metrics: Dict[str, Any],
        max_allowed_auto_accept_err_increase: float = 0.0,
    ) -> Dict[str, Any]:
        """Deploy candidate model ONLY if locked-test full-row exact match improves strictly without auto-accept regression."""
        base_row = float(baseline_metrics.get("full_row_exact_pct", 0.0))
        cand_row = float(candidate_metrics.get("full_row_exact_pct", 0.0))
        base_aa_err = max(c.get("auto_accept_error_rate_pct", 0.0) for c in baseline_metrics.get("columns", {}).values()) if baseline_metrics.get("columns") else 0.0
        cand_aa_err = max(c.get("auto_accept_error_rate_pct", 0.0) for c in candidate_metrics.get("columns", {}).values()) if candidate_metrics.get("columns") else 0.0

        row_gain = round(cand_row - base_row, 3)
        aa_delta = round(cand_aa_err - base_aa_err, 3)
        approved = (row_gain > 0.0) and (aa_delta <= max_allowed_auto_accept_err_increase)
        return {
            "deploy": approved,
            "row_exact_gain_pct": row_gain,
            "max_auto_accept_err_delta_pct": aa_delta,
            "verdict": "DEPLOY" if approved else "REJECT",
            "reason": (
                f"Candidate beat locked-test baseline (+{row_gain} pts, aa_err delta={aa_delta})"
                if approved
                else f"Rejected: candidate did not improve locked test without regression (gain={row_gain} pts, aa_err delta={aa_delta})"
            ),
        }
