"""Per-page work unit, run inside a ProcessPoolExecutor worker (or inline for 1 worker)."""

import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

# One thread per worker process for every native library: parallelism comes from the process pool.
# (Without this each process spawned a thread per core for OpenCV/OpenBLAS and the pool ran 10-20x slower.)
for _var in ("OMP_THREAD_LIMIT", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_var] = "1"

import numpy as np
from PIL import Image

_STATE: Dict[str, Any] = {}


def init_worker():
    """Load OCR engines and detectors once per worker process."""
    os.environ["OMP_THREAD_LIMIT"] = "1"
    if _STATE:
        return
    import cv2

    cv2.setNumThreads(1)
    import pymupdf  # noqa: F401
    from src.engine.card_reader import PageCardReader
    from src.engine.ocr import RapidRec
    from src.field_extractor import FieldExtractor
    from src.layout_detector import LayoutDetector
    from src.page_classifier import PageClassifier
    from src.voter_card_detector import VoterCardDetector

    _STATE["layout"] = LayoutDetector()
    _STATE["classifier"] = PageClassifier(layout_detector=_STATE["layout"])
    _STATE["rapid"] = RapidRec()
    _STATE["reader"] = PageCardReader(FieldExtractor(), VoterCardDetector(), _STATE["rapid"])
    _STATE["docs"] = {}


def _doc(path: str):
    import pymupdf

    docs = _STATE["docs"]
    if path not in docs:
        docs[path] = pymupdf.open(path)
    return docs[path]


def _detect_cards(gray: np.ndarray, page_no: int, rescan: bool):
    from src.layout_detector import LayoutDetector

    rgb = Image.fromarray(gray).convert("RGB")
    cards = _STATE["layout"].detect_active_cards(rgb, page_no, deskew=False)
    note = ""
    if rescan:
        loose = LayoutDetector(min_card_width_ratio=0.15, max_card_width_ratio=0.5, min_card_height_ratio=0.04,
                               max_card_height_ratio=0.2, min_aspect_ratio=1.4, max_aspect_ratio=4.0, min_ink_density=0.005)
        alt = loose.detect_active_cards(rgb, page_no, deskew=False)
        if len(alt) > len(cards):
            cards, note = alt, f"rescan: loose detector found {len(alt)} cards"
    return rgb, cards, note


def process_page(pdf_path: str, page_index: int, crops_dir: Optional[str], mode: str = "normal") -> Dict[str, Any]:
    """Load one page natively, classify it, detect its cards once, and read every card."""
    init_worker()
    from src.engine.cover import parse_cover_counts
    from src.engine.pages import deskew_gray, load_page_gray
    from src.summary_parser import SummaryPageParser

    t: Dict[str, float] = {}
    t0 = time.perf_counter()
    pno = page_index + 1
    gray, meta = load_page_gray(_doc(pdf_path), page_index)
    t["load"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    gray, angle = deskew_gray(gray)
    t["deskew"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    rescan = mode == "rescan"
    rgb, cards, det_note = _detect_cards(gray, pno, rescan)
    rotation = 0
    if rescan and not cards:
        for rot, code in ((180, 1), (90, 0), (270, 2)):
            import cv2

            rg = cv2.rotate(gray, [cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE][code])
            r_rgb, r_cards, _ = _detect_cards(rg, pno, True)
            if len(r_cards) >= 3:
                gray, rgb, cards, rotation = rg, r_rgb, r_cards, rot
                det_note = f"rescan: page rotated {rot} deg"
                break
    t["detect"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    big = Image.fromarray(gray).resize((gray.shape[1] * 2, gray.shape[0] * 2), Image.Resampling.BICUBIC).convert("RGB")
    ptype, evidence = _STATE["classifier"].classify_with_evidence(pno, big, detected_cards_count=len(cards))
    ptype = ptype.value
    t["classify"] = time.perf_counter() - t0

    result: Dict[str, Any] = {
        "page": pno, "page_type": ptype, "evidence": evidence, "card_count": 0, "cards": [],
        "source": meta.get("source"), "size": [int(gray.shape[1]), int(gray.shape[0])], "skew": angle,
        "rotation": rotation, "detect_note": det_note, "mode": mode,
    }

    if pno == 1 or ptype == "COVER":
        t0 = time.perf_counter()
        result["cover"] = parse_cover_counts(gray)
        t["cover"] = time.perf_counter() - t0
    if ptype == "SUMMARY":
        t0 = time.perf_counter()
        result["summary"] = SummaryPageParser().parse(big).model_dump()
        t["summary"] = time.perf_counter() - t0

    voter_page = ptype in ("VOTER_GRID", "ADDITIONS", "DELETIONS", "CORRECTIONS") or (ptype == "UNKNOWN" and len(cards) >= 3)
    if voter_page and cards:
        reader = _STATE["reader"]
        reader.t = {}
        saver = None
        if crops_dir:
            cdir = Path(crops_dir)
            cdir.mkdir(parents=True, exist_ok=True)

            def saver(card, img, _d=cdir):
                p = _d / f"p{card['page']:03d}_c{card['card_index']:02d}.png"
                img.save(str(p))
                return str(p)

        result["cards"] = reader.read(rgb, cards, pno, ptype, crop_saver=saver, effort=1)
        result["card_count"] = len(cards)
        for k, v in reader.t.items():
            t[k] = t.get(k, 0.0) + v
    result["timings"] = {k: round(v, 3) for k, v in t.items()}
    result["pid"] = os.getpid()
    return result
