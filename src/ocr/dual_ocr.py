"""Dual-Engine Script-Aware OCR Service with Rich Evidence & 4-Stage Value Decision Rules (Milestone 4)."""

import time
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image
import pytesseract
from pytesseract import Output

from src.config import TESSERACT_CMD
from src.ocr.script_config import (
    CharEvidence,
    LineEvidence,
    ZoneOCRResult,
    resolve_tesseract_lang,
)
from src.ocr_engine import OCREngine

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class DualOCREngine:
    """
    Combines Engine 1 (RapidOCR / PaddleOCR) and Engine 2 (Tesseract 5) on cropped voter zones:
    - Preserves Unicode original text (never guesses or applies dictionary spell-correction).
    - Records per-line & per-character/word confidences and alternative readings.
    - Supports script-aware language resolution (`<script>+eng`) and optional Stage-3 VLM verification hook.
    """

    def __init__(self, script: str = "Latin", base_engine: Optional[OCREngine] = None):
        self.script = script
        self.tess_lang, self.script_ready, self.script_note = resolve_tesseract_lang(script)
        self.engine = base_engine or OCREngine(lang=self.tess_lang)
        self.engine.lang = self.tess_lang

    def run_tesseract_detailed(
        self,
        image: Image.Image,
        psm: int = 6,
        whitelist: Optional[str] = None,
        lang: Optional[str] = None,
        variant: str = "raw",
    ) -> ZoneOCRResult:
        """Execute Tesseract image_to_data to capture line text, word spacing, boxes, and confidences."""
        t0 = time.perf_counter()
        use_lang = lang or self.tess_lang
        cfg = f"--psm {psm}"
        if whitelist:
            cfg += f" -c tessedit_char_whitelist={whitelist}"
        try:
            data = pytesseract.image_to_data(image, lang=use_lang, config=cfg, output_type=Output.DICT)
        except Exception:
            return ZoneOCRResult(engine="tesseract5", variant=variant, language=use_lang, elapsed_ms=round((time.perf_counter() - t0) * 1000, 1))

        line_groups: Dict[Tuple[int, int, int], List[Dict[str, Any]]] = {}
        n = len(data.get("text", []))
        for i in range(n):
            txt = str(data["text"][i] or "").strip()
            conf_raw = float(data["conf"][i]) if str(data["conf"][i]).lstrip("-").replace(".", "", 1).isdigit() else -1.0
            if not txt or conf_raw < 0:
                continue
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            line_groups.setdefault(key, []).append({
                "text": txt,
                "conf": conf_raw,
                "x": int(data["left"][i]),
                "y": int(data["top"][i]),
                "w": int(data["width"][i]),
                "h": int(data["height"][i]),
            })

        lines: List[LineEvidence] = []
        raw_lines: List[str] = []
        confs_all: List[float] = []
        for key in sorted(line_groups.keys()):
            words = sorted(line_groups[key], key=lambda item: item["x"])
            # Preserve spaces between words without merging initials into adjacent tokens
            l_txt = " ".join(w["text"] for w in words).strip()
            l_conf = sum(w["conf"] for w in words) / max(1, len(words))
            x0 = min(w["x"] for w in words)
            y0 = min(w["y"] for w in words)
            x1 = max(w["x"] + w["w"] for w in words)
            y1 = max(w["y"] + w["h"] for w in words)
            char_items = [CharEvidence(char=w["text"], confidence=round(w["conf"], 2), bbox=(w["x"], w["y"], w["w"], w["h"])) for w in words]
            lines.append(LineEvidence(text=l_txt, confidence=round(l_conf, 2), bbox=(x0, y0, x1 - x0, y1 - y0), chars=char_items))
            raw_lines.append(l_txt)
            confs_all.append(l_conf)

        return ZoneOCRResult(
            engine="tesseract5",
            variant=variant,
            language=use_lang,
            raw_text="\n".join(raw_lines),
            mean_confidence=round(sum(confs_all) / max(1, len(confs_all)), 2),
            lines=lines,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
        )

    def run_neural_detailed(
        self,
        image: Image.Image,
        single_line: bool = False,
        variant: str = "raw",
    ) -> ZoneOCRResult:
        """Execute RapidOCR / PaddleOCR preserving line bounding boxes and per-char confidence/boxes when available."""
        t0 = time.perf_counter()
        if not self.engine.has_paddle:
            return ZoneOCRResult(engine="neural_none", variant=variant, language=self.script)

        clean = self.engine._strip_outer_borders(image, pad=10)
        if single_line:
            txt, conf = self.engine.ocr_neural_line(clean)
            lines = [LineEvidence(text=txt, confidence=conf)] if txt else []
            return ZoneOCRResult(
                engine="rapidocr_ppocr",
                variant=variant,
                language=self.script,
                raw_text=txt,
                mean_confidence=round(conf, 2),
                lines=lines,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
            )

        if self.engine.rapid_engine is not None:
            try:
                src_im = clean.convert("RGB")
                if src_im.width > 640:
                    sc = 640.0 / float(src_im.width)
                    src_im = src_im.resize((640, max(1, int(round(src_im.height * sc)))), Image.Resampling.LANCZOS)
                np_img = np.array(src_im)
                with self.engine._neural_lock:
                    res, _ = self.engine.rapid_engine(np_img, use_cls=False, return_word_box=True)
                lines: List[LineEvidence] = []
                raw_lines: List[str] = []
                confs: List[float] = []
                for item in (res or []):
                    box = item[0]
                    raw_txt = str(item[1] or "").strip()
                    conf = float(item[2] or 0.0) * 100.0
                    chars = item[4] if len(item) > 4 else None
                    cboxes = item[3] if len(item) > 3 else None
                    char_ev: List[CharEvidence] = []
                    if chars and cboxes and len(chars) == len(cboxes):
                        widths = [max(1.0, cb[1][0] - cb[0][0]) for cb in cboxes]
                        med_w = float(np.median(widths)) if widths else 10.0
                        parts = [str(chars[0])]
                        for ci in range(len(chars)):
                            cb = cboxes[ci]
                            char_ev.append(CharEvidence(
                                char=str(chars[ci]),
                                confidence=round(conf, 2),
                                bbox=(int(cb[0][0]), int(cb[0][1]), max(1, int(cb[2][0] - cb[0][0])), max(1, int(cb[2][1] - cb[0][1]))),
                            ))
                            if ci > 0 and (cboxes[ci][0][0] - cboxes[ci - 1][1][0]) > max(4.2, med_w * 0.48):
                                parts.append(" ")
                            if ci > 0:
                                parts.append(str(chars[ci]))
                        l_txt = "".join(parts).strip()
                    else:
                        l_txt = raw_txt
                    if l_txt:
                        x0 = int(min(pt[0] for pt in box))
                        y0 = int(min(pt[1] for pt in box))
                        x1 = int(max(pt[0] for pt in box))
                        y1 = int(max(pt[1] for pt in box))
                        lines.append(LineEvidence(text=l_txt, confidence=round(conf, 2), bbox=(x0, y0, x1 - x0, y1 - y0), chars=char_ev))
                        confs.append(conf)

                # Order top-to-bottom, left-to-right and join wrapped lines visually
                lines.sort(key=lambda ln: ((ln.bbox[1] if ln.bbox else 0), (ln.bbox[0] if ln.bbox else 0)))
                grouped: List[List[LineEvidence]] = []
                for ln in lines:
                    ym = ln.bbox[1] + ln.bbox[3] / 2.0 if ln.bbox else 0.0
                    if not grouped or abs(ym - (grouped[-1][0].bbox[1] + grouped[-1][0].bbox[3] / 2.0)) > 14.0:
                        grouped.append([ln])
                    else:
                        grouped[-1].append(ln)
                for grp in grouped:
                    grp.sort(key=lambda ln: ln.bbox[0] if ln.bbox else 0)
                    raw_lines.append(" ".join(g.text for g in grp).strip())
                return ZoneOCRResult(
                    engine="rapidocr_ppocr",
                    variant=variant,
                    language=self.script,
                    raw_text="\n".join(raw_lines),
                    mean_confidence=round(sum(confs) / max(1, len(confs)), 2),
                    lines=lines,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            except Exception:
                pass
        txt, conf = self.engine.ocr_paddle(clean)
        return ZoneOCRResult(
            engine="paddleocr",
            variant=variant,
            language=self.script,
            raw_text=txt,
            mean_confidence=round(conf, 2),
            lines=[LineEvidence(text=txt, confidence=conf)] if txt else [],
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 1),
        )

    @staticmethod
    def preprocess_clahe_otsu(image: Image.Image) -> Image.Image:
        """Retry variant for faint/uneven lighting crops: border strip -> CLAHE -> Otsu binary."""
        clean = OCREngine._strip_outer_borders(image, pad=12)
        g = cv2.cvtColor(np.array(clean.convert("RGB")), cv2.COLOR_RGB2GRAY)
        cl = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8)).apply(g)
        _, th = cv2.threshold(cl, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return Image.fromarray(th)

    @staticmethod
    def preprocess_noblur_otsu(image: Image.Image) -> Image.Image:
        """Retry variant preserving thin 1px strokes (like 'I' or dot initials): border strip -> crisp Otsu."""
        clean = OCREngine._strip_outer_borders(image, pad=12)
        g = cv2.cvtColor(np.array(clean.convert("RGB")), cv2.COLOR_RGB2GRAY)
        _, th = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return Image.fromarray(th)

    @staticmethod
    def decide_field_value(
        engine1_val: str,
        engine2_val: str,
        retry_vals: List[str],
        validator_fn: Callable[[str], bool],
        vlm_candidate: Optional[str] = None,
        require_cross_engine_for_ambiguous: bool = True,
    ) -> Dict[str, Any]:
        """
        Enforces 4-Stage decision hierarchy without guessing:
          Stage 1: Both independent OCR engines agree AND check passes -> AUTO_ACCEPTED.
          Stage 2: Retry preprocessing variants -> accept only if >=2 valid reads agree AND
                   (when cross-engine strict mode holds) no conflicting valid reading from the other engine family wins alone.
          Stage 3: Optional VLM crop reading -> accept ONLY if it equals at least one OCR reading AND passes check.
          Stage 4: Otherwise NEEDS_REVIEW / MISSING / INVALID with full alternative readings preserved.
        """
        e1 = (engine1_val or "").strip()
        e2 = (engine2_val or "").strip()

        # Stage 1: Compare engines
        if e1 and e2 and e1 == e2 and validator_fn(e1):
            return {
                "value": e1,
                "status": "AUTO_ACCEPTED",
                "stage": "STAGE1_ENGINE_AGREEMENT",
                "alternatives": [e1],
            }

        # Stage 2: Retry readings across preprocessing variants
        all_reads = [v.strip() for v in [e1, e2] + list(retry_vals or []) if v and v.strip()]
        valid_counts = Counter(v for v in all_reads if validator_fn(v))
        if valid_counts:
            best_v, best_cnt = valid_counts.most_common(1)[0]
            has_cross_engine_support = (e1 == best_v and e2 == best_v) or (
                # Either neural engine agrees with >=1 Tesseract/retry OR both engines have no conflict (one blank, 2 retries agree)
                (bool(e1) and e1 == best_v and best_cnt >= 2 and (not e2 or e2 == best_v or not validator_fn(e2) or not require_cross_engine_for_ambiguous))
                or (bool(e2) and e2 == best_v and best_cnt >= 2 and (not e1 or e1 == best_v or not validator_fn(e1) or not require_cross_engine_for_ambiguous))
                or (not e1 and not e2 and best_cnt >= 2)
            )
            if best_cnt >= 2 and has_cross_engine_support:
                return {
                    "value": best_v,
                    "status": "AUTO_ACCEPTED",
                    "stage": "STAGE2_RETRY_CONSENSUS",
                    "alternatives": sorted(set(all_reads)),
                }

        # Stage 3: Vision-language model (accept ONLY if it matches one OCR reading and passes check)
        if vlm_candidate:
            vc = vlm_candidate.strip()
            if vc and vc in set(all_reads) and validator_fn(vc):
                return {
                    "value": vc,
                    "status": "AUTO_ACCEPTED",
                    "stage": "STAGE3_VLM_TIEBREAK",
                    "alternatives": sorted(set(all_reads + [vc])),
                }

        # Stage 4: Human review (keep safest existing reading or blank, flag explicitly)
        chosen = ""
        if valid_counts:
            chosen = valid_counts.most_common(1)[0][0]
        elif all_reads:
            chosen = Counter(all_reads).most_common(1)[0][0]
        st = "MISSING" if not all_reads else ("INVALID" if not valid_counts else "NEEDS_REVIEW")
        return {
            "value": chosen if st != "MISSING" else "",
            "status": st,
            "stage": "STAGE4_HUMAN_REVIEW",
            "alternatives": sorted(set(all_reads)),
        }
