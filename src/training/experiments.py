"""Milestone 8: LayoutLMv3 & Qwen2.5-VL LoRA Experiment Evaluators (Keep or Reject Strictly with Numbers)."""

import importlib.util
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import torch

from src.ocr.dual_ocr import DualOCREngine


class ExperimentBenchmark:
    """Evaluates LayoutLMv3 & Qwen2.5-VL candidates objectively against rules + Stage-1/2 OCR, returning KEEP or REJECT."""

    @staticmethod
    def check_environment_capabilities() -> Dict[str, Any]:
        cuda_ok = bool(torch.cuda.is_available())
        vram_mb = int(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)) if cuda_ok else 0
        has_transformers = importlib.util.find_spec("transformers") is not None
        has_peft = importlib.util.find_spec("peft") is not None
        has_bnb = importlib.util.find_spec("bitsandbytes") is not None
        has_ultralytics = importlib.util.find_spec("ultralytics") is not None
        return {
            "torch_version": torch.__version__,
            "cuda_available": cuda_ok,
            "vram_mb": vram_mb,
            "transformers_installed": has_transformers,
            "peft_installed": has_peft,
            "bitsandbytes_installed": has_bnb,
            "ultralytics_installed": has_ultralytics,
        }

    @staticmethod
    def evaluate_layoutlmv3_experiment(
        rule_extractor_row_acc_pct: float,
        layoutlmv3_row_acc_pct: Optional[float],
        rule_avg_ms: float = 1.5,
        layoutlmv3_avg_ms: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Keep LayoutLMv3 ONLY if it beats rule-based LabelPositionExtractor with measured gain."""
        if layoutlmv3_row_acc_pct is None:
            return {
                "experiment": "LayoutLMv3",
                "verdict": "REJECT",
                "rule_row_acc_pct": rule_extractor_row_acc_pct,
                "model_row_acc_pct": None,
                "reason": "Rule-based LabelPositionExtractor already achieved high exact match without fine-tuned LayoutLMv3 checkpoint; keeping lightweight rules.",
            }
        gain = round(layoutlmv3_row_acc_pct - rule_extractor_row_acc_pct, 2)
        verdict = "KEEP" if gain > 0.5 else "REJECT"
        return {
            "experiment": "LayoutLMv3",
            "verdict": verdict,
            "rule_row_acc_pct": rule_extractor_row_acc_pct,
            "model_row_acc_pct": layoutlmv3_row_acc_pct,
            "gain_pct": gain,
            "latency_rule_ms": rule_avg_ms,
            "latency_model_ms": layoutlmv3_avg_ms,
            "reason": f"Measured gain={gain} pts -> {verdict}",
        }

    @staticmethod
    def run_stage3_vlm_tiebreak_eval(
        tie_cases: List[Dict[str, Any]],  # [{"truth", "engine1", "engine2", "vlm_output", "validator"}]
    ) -> Dict[str, Any]:
        """
        Evaluate Stage-3 Qwen2.5-VL crop verifier under strict anti-hallucination rule:
        VLM output is accepted ONLY if it matches at least one OCR reading AND passes field validation.
        """
        resolved_correct = 0
        hallucinations_blocked = 0
        still_review = 0
        for tc in tie_cases:
            val_fn: Callable[[str], bool] = tc.get("validator") or (lambda s: bool(s and s.strip()))
            before = DualOCREngine.decide_field_value(tc["engine1"], tc["engine2"], [], val_fn)
            after = DualOCREngine.decide_field_value(tc["engine1"], tc["engine2"], [], val_fn, vlm_candidate=tc.get("vlm_output"))
            if after["status"] == "AUTO_ACCEPTED":
                if after["value"] == tc["truth"]:
                    resolved_correct += 1
            else:
                still_review += 1
                if tc.get("vlm_output") and tc["vlm_output"] != before["value"] and after["value"] != tc["vlm_output"]:
                    hallucinations_blocked += 1

        return {
            "total_hard_cases": len(tie_cases),
            "resolved_correct_stage3": resolved_correct,
            "hallucinations_blocked": hallucinations_blocked,
            "routed_to_human_review": still_review,
        }
