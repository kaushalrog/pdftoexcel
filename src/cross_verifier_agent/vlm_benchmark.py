"""Step 4: Controlled local Vision-Language Model benchmark and Keep/Reject gate."""

import json
from pathlib import Path
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from PIL import Image

from src.cross_verifier_agent.cell_reader import _normalize_candidate
from src.cross_verifier_agent.tools import CrossVerificationTools


def detect_local_ollama_vision_models() -> List[str]:
    """Query localhost Ollama /api/tags (strictly 127.0.0.1, no cloud calls) for installed vision models."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [str(m.get("name") or "") for m in data.get("models", [])]
        vision_kws = ("vl", "vision", "llava", "minicpm-v", "moondream", "qwen2-vl", "qwen2.5vl")
        return [n for n in names if any(k in n.lower() for k in vision_kws)]
    except Exception:
        return []


def evaluate_step4_vision_model(
    tools: CrossVerificationTools,
    hard_cases: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Step 4 Benchmark: Keep a vision model ONLY if:
      1. It resolves strictly more unresolved items than OCR alone, AND
      2. It adds ZERO errors (strictly enforces `vlm_read in ocr_candidates` and `validate(vlm_read)`), AND
      3. Local vision runtime/model callable is actually available.
    """
    ocr_only_resolved = 0
    with_vlm_resolved = 0
    ocr_errors = 0
    vlm_added_errors = 0
    hallucinations_blocked = 0

    for hc in hard_cases:
        col = hc["column_name"]
        truth = hc["truth"]
        cands_raw = list(hc["ocr_candidates"])
        cands_valid = []
        for raw_c in cands_raw:
            nc = _normalize_candidate(col, raw_c, tools.valid_genders)
            ok_v, _ = tools.validate(col, nc)
            if ok_v and nc:
                cands_valid.append(nc)

        # Baseline OCR consensus without VLM: >= 2 agreeing valid reads
        from collections import Counter
        cnt = Counter(cands_valid)
        ocr_winner = cnt.most_common(1)[0][0] if cnt and cnt.most_common(1)[0][1] >= 2 else None
        if ocr_winner is not None:
            ocr_only_resolved += 1
            if ocr_winner != truth:
                ocr_errors += 1
            with_vlm_resolved += 1
            continue

        # Attempt Step 4 VLM tie-break only on items without OCR consensus
        img = hc.get("image") or Image.new("RGB", (64, 32), (255, 255, 255))
        vlm_raw = tools.ask_vision_model(img, col, cands_valid)
        if not vlm_raw:
            continue
        vlm_norm = _normalize_candidate(col, vlm_raw, tools.valid_genders)
        ok_vlm, _ = tools.validate(col, vlm_norm)
        # Mandatory rule: "A vision model read must also match an OCR read."
        if ok_vlm and vlm_norm in cands_valid:
            with_vlm_resolved += 1
            if vlm_norm != truth:
                vlm_added_errors += 1
        else:
            hallucinations_blocked += 1

    installed_ollama_vlm = detect_local_ollama_vision_models()
    has_callable_or_model = bool(tools.vision_callable or tools.ollama_vision_model or installed_ollama_vlm)
    net_gain = with_vlm_resolved - ocr_only_resolved

    keep = has_callable_or_model and net_gain > 0 and vlm_added_errors == 0
    return {
        "local_ollama_vision_models": installed_ollama_vlm,
        "has_local_vlm_provider": has_callable_or_model,
        "total_hard_cases": len(hard_cases),
        "ocr_only_resolved": ocr_only_resolved,
        "with_vlm_resolved": with_vlm_resolved,
        "additional_resolved": net_gain,
        "ocr_errors": ocr_errors,
        "vlm_added_errors": vlm_added_errors,
        "hallucinations_blocked": hallucinations_blocked,
        "verdict": "KEEP" if keep else "REJECT",
        "reason": (
            f"Resolved +{net_gain} hard items with 0 added errors."
            if keep
            else ("No local vision model weights/service installed; keeping Step 4 disabled on live runs."
                  if not has_callable_or_model
                  else f"Rejected (net_gain={net_gain}, vlm_added_errors={vlm_added_errors}).")
        ),
    }
