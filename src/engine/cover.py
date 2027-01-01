"""First-page ("cover") count parser: Starting Serial, Ending Serial, Male, Female, Third Gender, Total.

The printed row sits under "4. NUMBER OF ELECTORS". Candidate number runs are accepted only when
they satisfy the table's own arithmetic (male + female + third == total, start <= end,
total <= end - start + 1), and only when two independent OCR variants agree. Nothing is defaulted.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
import pytesseract
from PIL import Image

from src.engine import ocr as O
from src.summary_parser import SummaryPageParser


def _candidates(text: str) -> List[Tuple[int, int, int, int, int, int]]:
    out = []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # also consider pairs of consecutive lines joined (values sometimes wrap)
    joined = lines + [lines[i] + " " + lines[i + 1] for i in range(len(lines) - 1)]
    for ln in joined:
        nums = [int(n) for n in re.findall(r"(?<![\d/.-])\d{1,5}(?![\d/.-])", ln)]
        for k in range(0, max(0, len(nums) - 5)):
            s, e, m, f, t, n = nums[k:k + 6]
            if s >= 1 and e >= s and n > 0 and m + f + t == n and n <= (e - s + 1):
                out.append((s, e, m, f, t, n))
    return out


def agent_cover_variants(gray: np.ndarray) -> Dict[str, np.ndarray]:
    """
    Crops and image variants the extraction did not use (it read the bottom 55% at 2x, gray and line-removed):
    other bands of the page at 2.5x / 3x, and a gamma-darkened copy. Table lines are always removed (with the
    lines left in, Tesseract does not find the count row at all).
    """
    h, w = gray.shape

    def nolines(img: np.ndarray) -> np.ndarray:
        return np.array(SummaryPageParser._remove_table_lines(Image.fromarray(img).convert("RGB")).convert("L"))

    low = gray[int(h * 0.30):, :]
    mid = gray[int(h * 0.40):int(h * 0.85), :]
    return {
        "agent_mid2.5x": nolines(O.upscale(mid, 2.5)),
        "agent_low3x": nolines(O.upscale(low, 3.0)),
        "agent_mid3x_gamma": nolines(O.gamma(O.upscale(mid, 3.0), 1.6)),
    }


def parse_cover_counts(gray: np.ndarray, variants: Optional[Dict[str, np.ndarray]] = None,
                       psms: Tuple[int, ...] = (6, 4)) -> Dict[str, Any]:
    h, w = gray.shape
    region = gray[int(h * 0.45):, :]
    variants = variants or {
        "gray2x": O.clean_bg(O.upscale(region, 2.0)),
        "nolines2x": np.array(SummaryPageParser._remove_table_lines(Image.fromarray(O.upscale(region, 2.0)).convert("RGB"))),
    }
    votes: Dict[Tuple[int, ...], List[str]] = {}
    texts: Dict[str, str] = {}
    for name, img in variants.items():
        for psm in psms:
            try:
                txt = pytesseract.image_to_string(Image.fromarray(img), lang="eng", config=f"--psm {psm}")
            except Exception:
                txt = ""
            texts[f"{name}_psm{psm}"] = txt
            seen = set(_candidates(txt))
            for cand in seen:
                votes.setdefault(cand, []).append(f"{name}_psm{psm}")
            if votes and max(len(v) for v in votes.values()) >= 2:
                break
        if votes and max(len(v) for v in votes.values()) >= 2:
            break

    result: Dict[str, Any] = {"found": False, "votes": {",".join(map(str, k)): v for k, v in votes.items()}}
    if votes:
        best, srcs = max(votes.items(), key=lambda kv: len(kv[1]))
        distinct_best = [k for k, v in votes.items() if len(v) == len(srcs)]
        if len(srcs) >= 2 and len(distinct_best) == 1:
            s, e, m, f, t, n = best
            result.update(found=True, start_serial=s, end_serial=e, male=m, female=f, third=t, net_total=n, sources=srcs)
        else:
            result["note"] = "Cover count row not confirmed by two OCR variants"
    else:
        result["note"] = "Cover count row not found"
    return result
