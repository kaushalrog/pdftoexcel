"""Local OCR Engine: Zone-specific Tesseract OCR with enlarged-crop cross-check (no LLM guessing)."""

import logging
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image
import pytesseract

from src.config import (
    ENABLE_PADDLE_OCR,
    TESSERACT_CMD,
    TESSERACT_LANG,
    TESSERACT_PSM_BLOCK,
    TESSERACT_PSM_LINE,
)
from src.image_preprocessor import ImagePreprocessor

logger = logging.getLogger(__name__)

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class OCREngine:
    """
    Local-only OCR Engine (Tesseract primary, optional PaddleOCR on flagged cards only).
    Never uses LLMs and never auto-corrects look-alike characters.
    """

    def __init__(self, lang: str = TESSERACT_LANG, vision_provider=None):
        self.lang = lang
        self.preprocessor = ImagePreprocessor()
        self.has_paddle = self._init_paddle()

    def _init_paddle(self) -> bool:
        if not ENABLE_PADDLE_OCR:
            return False
        try:
            from paddleocr import PaddleOCR
            self.paddle_engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            return True
        except Exception:
            return False

    @staticmethod
    def enlarge_image(image: Image.Image, factor: float = 2.0) -> Image.Image:
        """Enlarge a crop with Lanczos resampling for re-reading verification."""
        if factor <= 1.0:
            return image
        new_size = (max(1, int(image.width * factor)), max(1, int(image.height * factor)))
        return image.resize(new_size, Image.Resampling.LANCZOS)

    def ocr_tesseract(
        self,
        image: Image.Image,
        psm: int = TESSERACT_PSM_BLOCK,
        whitelist: Optional[str] = None,
        lang: Optional[str] = None,
    ) -> Tuple[str, float]:
        """Run Tesseract OCR and return (text, average_word_confidence)."""
        use_lang = lang or self.lang
        config_str = f"--psm {psm}"
        if whitelist:
            config_str += f" -c tessedit_char_whitelist={whitelist}"

        try:
            data = pytesseract.image_to_data(
                image,
                lang=use_lang,
                config=config_str,
                output_type=pytesseract.Output.DICT,
            )
            lines_dict: Dict[Tuple[int, int, int], List[str]] = {}
            confs: List[float] = []
            for i in range(len(data["text"])):
                text = (data["text"][i] or "").strip()
                if not text:
                    continue
                try:
                    c = float(data["conf"][i])
                    if c >= 0:
                        confs.append(c)
                except (ValueError, TypeError):
                    pass
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                lines_dict.setdefault(key, []).append(text)

            formatted_lines = [" ".join(words) for words in lines_dict.values()]
            full_text = "\n".join(formatted_lines).strip()
            if not full_text:
                full_text = pytesseract.image_to_string(image, lang=use_lang, config=config_str).strip()

            avg_conf = (sum(confs) / len(confs)) if confs else 0.0
            return full_text, round(avg_conf, 2)
        except Exception as e:
            logger.warning(f"Tesseract OCR error: {e}")
            return "", 0.0

    @staticmethod
    def _clean_bg(image: Image.Image) -> Image.Image:
        """Clip faint JPEG background noise (>222) to pure white while keeping anti-aliased strokes."""
        gray = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
        gray[gray > 222] = 255
        return Image.fromarray(gray)

    def ocr_serial_digits(self, serial_crop: Image.Image, enlarged_crop: Optional[Image.Image] = None) -> Dict[str, Any]:
        """OCR serial zone with digits-only whitelist, plus enlarged-crop cross-check."""
        img_1 = self._clean_bg(self.enlarge_image(serial_crop, 1.5))
        txt1, conf1 = self.ocr_tesseract(img_1, psm=TESSERACT_PSM_LINE, whitelist="0123456789", lang="eng")

        raw_check = self.enlarge_image(enlarged_crop, 1.3) if enlarged_crop is not None else self.enlarge_image(serial_crop, 1.8)
        check_img = self._clean_bg(raw_check)
        txt2, conf2 = self.ocr_tesseract(check_img, psm=TESSERACT_PSM_LINE, whitelist="0123456789", lang="eng")

        clean1 = "".join(ch for ch in txt1 if ch.isdigit())
        clean2 = "".join(ch for ch in txt2 if ch.isdigit())
        mismatch = bool(clean1 and clean2 and clean1 != clean2)

        # If 400 DPI enlarged crop was explicitly supplied (weak-card retry), prefer clean2 when mismatch occurs
        # while still preserving mismatch=True so the row is flagged for REVIEW.
        chosen = (clean2 if (enlarged_crop is not None and clean2) else clean1) or clean2
        chosen_conf = conf2 if chosen == clean2 else conf1

        return {
            "text": chosen,
            "primary_text": clean1,
            "enlarged_text": clean2,
            "confidence": chosen_conf,
            "mismatch": mismatch,
        }

    def ocr_badge_symbol(self, badge_crop: Optional[Image.Image]) -> str:
        """Read left status badge inside serial box ('#' modification or E/S/R/M/Q deletion code)."""
        if badge_crop is None:
            return ""
        img_2x = self.enlarge_image(badge_crop, 2.5)
        # psm 6 reliably recognizes '#' as well as single letters E/S/R/M/Q
        for psm in (TESSERACT_PSM_BLOCK, 10, 8):
            txt, _ = self.ocr_tesseract(img_2x, psm=psm, whitelist="#ESRMQ", lang="eng")
            cleaned = txt.strip().upper()
            for ch in cleaned:
                if ch in ("#", "E", "S", "R", "M", "Q"):
                    return ch

        # Morphological fallback for '#' if OCR misses it
        gray = cv2.cvtColor(np.array(img_2x.convert("RGB")), cv2.COLOR_RGB2GRAY)
        _, inv = cv2.threshold(gray, 160, 255, cv2.THRESH_BINARY_INV)
        h_proj = (inv > 0).sum(axis=1)
        peaks = 0
        in_peak = False
        thresh = max(4, int(inv.shape[1] * 0.18))
        for v in h_proj:
            if v >= thresh and not in_peak:
                peaks += 1
                in_peak = True
            elif v < thresh * 0.5:
                in_peak = False
        if peaks == 2:
            v_proj = (inv > 0).sum(axis=0)
            v_peaks = 0
            in_vp = False
            vthresh = max(4, int(inv.shape[0] * 0.18))
            for v in v_proj:
                if v >= vthresh and not in_vp:
                    v_peaks += 1
                    in_vp = True
                elif v < vthresh * 0.5:
                    in_vp = False
            if v_peaks == 2:
                return "#"
        return ""

    @staticmethod
    def preprocess_400_gray(image: Image.Image) -> Image.Image:
        """Step 2 Variant A: 400 DPI grayscale upscaled (1.35x) with light background clip."""
        up = OCREngine.enlarge_image(image, 1.35)
        gray = cv2.cvtColor(np.array(up.convert("RGB")), cv2.COLOR_RGB2GRAY)
        gray[gray > 228] = 255
        return Image.fromarray(gray)

    @staticmethod
    def preprocess_400_adaptive(image: Image.Image) -> Image.Image:
        """Step 2 Variant B: 400 DPI upscaled (1.35x) + Gaussian blur + adaptive threshold (41, C=22)."""
        up = OCREngine.enlarge_image(image, 1.35)
        gray = cv2.cvtColor(np.array(up.convert("RGB")), cv2.COLOR_RGB2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 0)
        th = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 22)
        return Image.fromarray(th)

    def detect_roll_language(self, sample_text_crops: List[Image.Image]) -> Tuple[str, bool, str]:
        """
        Detect whether sampled card text blocks are reliably English/Latin script.
        Returns (detected_lang_code, is_confident, details).
        """
        if not sample_text_crops:
            return self.lang, True, "No sample crops; using configured language"

        total_chars = 0
        ascii_alpha = 0
        non_ascii_alpha = 0
        label_hits = 0
        for crop in sample_text_crops[:6]:
            txt, _ = self.ocr_text_block(crop, enlarged=False)
            up = txt.upper()
            if any(k in up for k in ("NAME", "AGE", "GENDER", "HOUSE")):
                label_hits += 1
            for ch in txt:
                if ch.isalpha():
                    total_chars += 1
                    if ord(ch) < 128:
                        ascii_alpha += 1
                    else:
                        non_ascii_alpha += 1

        if label_hits >= 1 and ascii_alpha >= max(10, int(0.8 * max(1, total_chars))):
            return "eng", True, f"Confirmed English/Latin roll ({ascii_alpha}/{total_chars} Latin letters, {label_hits} sample cards with English labels)"
        return self.lang, False, f"Uncertain script/language (Latin={ascii_alpha}, non-Latin={non_ascii_alpha}, label_hits={label_hits})"

    def ocr_epic(self, epic_crop: Image.Image, enlarged_crop: Optional[Image.Image] = None) -> Dict[str, Any]:
        """OCR EPIC area: always upscale 2x, single line (--psm 7), A-Z, 0-9 and '/'."""
        img_2x = self._clean_bg(self.enlarge_image(epic_crop, 2.0))
        txt1, conf1 = self.ocr_tesseract(
            img_2x,
            psm=TESSERACT_PSM_LINE,
            whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/",
            lang="eng",
        )
        check_src = enlarged_crop if enlarged_crop is not None else epic_crop
        check_img = self._clean_bg(self.enlarge_image(check_src, 2.0))
        txt2, conf2 = self.ocr_tesseract(
            check_img,
            psm=TESSERACT_PSM_LINE,
            whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/",
            lang="eng",
        )

        c1 = txt1.strip().replace(" ", "")
        c2 = txt2.strip().replace(" ", "")
        mismatch = bool(c1 and c2 and c1 != c2)

        return {
            "text": c1 or c2,
            "primary_text": c1,
            "enlarged_text": c2,
            "confidence": conf1 if c1 else conf2,
            "mismatch": mismatch,
        }

    def ocr_text_block(self, text_crop: Image.Image, enlarged: bool = False) -> Tuple[str, float]:
        """OCR the voter text block (excluding photo box) with configured roll language."""
        factor = 2.0 if enlarged else 1.5
        img = self.enlarge_image(text_crop, factor)
        return self.ocr_tesseract(img, psm=TESSERACT_PSM_BLOCK, lang=self.lang)

    def ocr_paddle(self, image: Image.Image) -> Tuple[str, float]:
        """Optional second OCR engine (PaddleOCR), invoked only on flagged cards."""
        if not self.has_paddle:
            return "", 0.0
        try:
            np_img = np.array(image.convert("RGB"))
            result = self.paddle_engine.ocr(np_img, cls=True)
            if not result or not result[0]:
                return "", 0.0
            lines, confs = [], []
            for line in result[0]:
                t = line[1][0].strip()
                c = float(line[1][1]) * 100.0
                if t:
                    lines.append(t)
                    confs.append(c)
            return "\n".join(lines), round(sum(confs) / max(1, len(confs)), 2)
        except Exception as e:
            logger.warning(f"PaddleOCR error: {e}")
            return "", 0.0
