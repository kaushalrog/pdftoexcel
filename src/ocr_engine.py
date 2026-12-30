"""Local OCR Engine: Zone-specific Tesseract OCR with enlarged-crop cross-check (no LLM guessing)."""

import logging
import threading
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
        self.neural_backend = ""
        self._neural_lock = threading.Lock()
        self.paddle_engine = None
        self.rapid_engine = None
        self.has_paddle = self._init_paddle()

    def _init_paddle(self) -> bool:
        if not ENABLE_PADDLE_OCR:
            return False
        try:
            from paddleocr import PaddleOCR
            self.paddle_engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            self.neural_backend = "paddleocr"
            return True
        except Exception:
            pass
        try:
            from rapidocr_onnxruntime import RapidOCR
            self.rapid_engine = RapidOCR(use_angle_cls=False, intra_op_num_threads=2)
            self.neural_backend = "rapidocr"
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
        # Use RapidOCR/Paddle neural recognizer first when installed (~20ms) to avoid Tesseract '#' -> 'E' misreads
        if self.has_paddle:
            rt, _ = self.ocr_neural_line(badge_crop)
            for ch in rt.strip().upper():
                if ch in ("#", "E", "S", "R", "M", "Q"):
                    return ch

        img_2x = self.enlarge_image(badge_crop, 2.5)
        # Morphological '#' check before Tesseract so double-cross symbols aren't misread as 'E'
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

        # Fallback to Tesseract for crisp single badge letters
        for psm in (TESSERACT_PSM_BLOCK, 10, 8):
            txt, _ = self.ocr_tesseract(img_2x, psm=psm, whitelist="#ESRMQ", lang="eng")
            cleaned = txt.strip().upper()
            for ch in cleaned:
                if ch in ("#", "E", "S", "R", "M", "Q"):
                    return ch
        return ""

    @staticmethod
    def _strip_outer_borders(image: Image.Image, pad: int = 12) -> Image.Image:
        """
        Crop to non-white content, remove only true detached card/cell border frame lines
        (requiring both high span across tight crop AND >=52% of original dimension + quiet gap),
        so top bars of '7' or outer '1' digits in serials like '87', '97', '111', '441' are never clipped.
        """
        rgb = np.array(image.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        orig_h, orig_w = gray.shape
        ys, xs = np.where(gray < 238)
        if len(xs) == 0 or len(ys) == 0:
            return image

        cy0, cy1 = int(ys.min()), int(ys.max()) + 1
        cx0, cx1 = int(xs.min()), int(xs.max()) + 1
        sub_rgb = rgb[cy0:cy1, cx0:cx1]
        sub_gray = gray[cy0:cy1, cx0:cx1]
        sh, sw = sub_gray.shape

        dark = (sub_gray < 175).astype(np.uint8)
        row_cnt = dark.sum(axis=1)
        col_cnt = dark.sum(axis=0)
        row_dens = row_cnt / float(max(1, sw))
        col_dens = col_cnt / float(max(1, sh))
        row_orig = row_cnt / float(max(1, orig_w))
        col_orig = col_cnt / float(max(1, orig_h))

        y0, y1 = 0, sh
        max_y_scan = min(sh // 4, max(6, int(sh * 0.22)))
        for r in range(max_y_scan):
            if row_dens[r] >= 0.72 and row_orig[r] >= 0.52:
                for g in range(r + 1, min(sh - 1, max_y_scan + 2)):
                    if row_dens[g] <= 0.16:
                        y0 = max(y0, g + 1)
                        break
        for r in range(sh - 1, max(0, sh - 1 - max_y_scan), -1):
            if row_dens[r] >= 0.72 and row_orig[r] >= 0.52:
                for g in range(r - 1, max(0, sh - 1 - max_y_scan - 2), -1):
                    if row_dens[g] <= 0.16:
                        y1 = min(y1, g)
                        break

        x0, x1 = 0, sw
        max_x_scan = min(sw // 5, max(5, int(sw * 0.14)))
        for c in range(max_x_scan):
            if col_dens[c] >= 0.78 and col_orig[c] >= 0.54:
                for g in range(c + 1, min(sw - 1, max_x_scan + 2)):
                    if col_dens[g] <= 0.16:
                        x0 = max(x0, g + 1)
                        break
        for c in range(sw - 1, max(0, sw - 1 - max_x_scan), -1):
            if col_dens[c] >= 0.78 and col_orig[c] >= 0.54:
                for g in range(c - 1, max(0, sw - 1 - max_x_scan - 2), -1):
                    if col_dens[g] <= 0.16:
                        x1 = min(x1, g)
                        break

        if (x1 - x0) >= max(8, int(sw * 0.40)) and (y1 - y0) >= max(8, int(sh * 0.40)):
            clean = sub_rgb[y0:y1, x0:x1]
        else:
            clean = sub_rgb

        padded = cv2.copyMakeBorder(clean, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        return Image.fromarray(padded)

    @staticmethod
    def preprocess_400_gray(image: Image.Image, min_height: int = 0) -> Image.Image:
        """Step 2 Variant A: border-stripped 400 DPI clean grayscale (upscales only tiny crops)."""
        clean = OCREngine._strip_outer_borders(image, pad=12)
        if min_height > 0 and clean.height < min_height:
            scale = min(1.8, float(min_height) / max(1, clean.height))
            clean = OCREngine.enlarge_image(clean, scale)
        gray = cv2.cvtColor(np.array(clean.convert("RGB")), cv2.COLOR_RGB2GRAY)
        return Image.fromarray(gray)

    @staticmethod
    def preprocess_400_adaptive(image: Image.Image, min_height: int = 0) -> Image.Image:
        """Step 2 Variant B: border-stripped 400 DPI light blur + Otsu thresholding (upscales only tiny crops)."""
        clean = OCREngine._strip_outer_borders(image, pad=12)
        if min_height > 0 and clean.height < min_height:
            scale = min(1.8, float(min_height) / max(1, clean.height))
            clean = OCREngine.enlarge_image(clean, scale)
        gray = cv2.cvtColor(np.array(clean.convert("RGB")), cv2.COLOR_RGB2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 0)
        _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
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

    def ocr_neural_line(self, image: Image.Image) -> Tuple[str, float]:
        """Single-line recognition via RapidOCR / PaddleOCR using tight det+rec on border-stripped crop."""
        if not self.has_paddle:
            return "", 0.0
        if self.rapid_engine is not None:
            try:
                clean = self._strip_outer_borders(image, pad=10)
                np_img = np.array(clean.convert("RGB"))
                with self._neural_lock:
                    res, _ = self.rapid_engine(np_img, use_det=True, use_cls=False, use_rec=True)
                    if not res:
                        res, _ = self.rapid_engine(np_img, use_det=False, use_cls=False, use_rec=True)
                        if not res:
                            return "", 0.0
                        first = res[0]
                        if isinstance(first, (list, tuple)) and len(first) >= 2:
                            txt = str(first[0] or "").strip()
                            conf = round(float(first[1] or 0.0) * 100.0, 2)
                            return txt, conf
                        return "", 0.0
                items = sorted(res, key=lambda r: min(pt[0] for pt in r[0]))
                texts = [str(r[1] or "").strip() for r in items if r and len(r) >= 3]
                confs = [float(r[2] or 0.0) * 100.0 for r in items if r and len(r) >= 3]
                txt = " ".join(t for t in texts if t).strip()
                conf = round(sum(confs) / len(confs), 2) if confs else 0.0
                return txt, conf
            except Exception as e:
                logger.warning(f"RapidOCR line error: {e}")
        return self.ocr_paddle(image)

    def ocr_paddle(self, image: Image.Image) -> Tuple[str, float]:
        """Second OCR engine (PaddleOCR or RapidOCR PP-OCRv4), preserving word spacing."""
        if not self.has_paddle:
            return "", 0.0
        if self.paddle_engine is not None:
            try:
                np_img = np.array(image.convert("RGB"))
                with self._neural_lock:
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

        if self.rapid_engine is not None:
            try:
                src_im = image.convert("RGB")
                if src_im.width > 640:
                    scale = 640.0 / float(src_im.width)
                    src_im = src_im.resize((640, max(1, int(round(src_im.height * scale)))), Image.Resampling.LANCZOS)
                np_img = np.array(src_im)
                with self._neural_lock:
                    res, _ = self.rapid_engine(np_img, use_cls=False, return_word_box=True)
                if not res:
                    return "", 0.0
                positioned: List[Tuple[float, float, str]] = []
                confs: List[float] = []
                for item in res:
                    box = item[0]
                    raw_txt = str(item[1] or "").strip()
                    conf = float(item[2] or 0.0) * 100.0
                    chars = item[4] if len(item) > 4 else None
                    char_boxes = item[3] if len(item) > 3 else None

                    if chars and char_boxes and len(chars) == len(char_boxes):
                        widths = [max(1.0, cb[1][0] - cb[0][0]) for cb in char_boxes]
                        med_w = float(np.median(widths)) if widths else 10.0
                        parts = [str(chars[0])]
                        for ci in range(1, len(chars)):
                            prev_x1 = char_boxes[ci - 1][1][0]
                            cur_x0 = char_boxes[ci][0][0]
                            if (cur_x0 - prev_x1) > max(5.5, med_w * 0.56):
                                parts.append(" ")
                            parts.append(str(chars[ci]))
                        line_txt = "".join(parts).strip()
                    else:
                        line_txt = raw_txt

                    if line_txt:
                        y_mid = (float(box[0][1]) + float(box[2][1])) / 2.0
                        x_min = float(box[0][0])
                        positioned.append((y_mid, x_min, line_txt))
                        confs.append(conf)

                # Group boxes sitting on the same horizontal visual line
                positioned.sort(key=lambda t: (t[0], t[1]))
                grouped_lines: List[Tuple[float, List[Tuple[float, str]]]] = []
                for ym, xm, ltxt in positioned:
                    if not grouped_lines or abs(ym - grouped_lines[-1][0]) > 14.0:
                        grouped_lines.append((ym, [(xm, ltxt)]))
                    else:
                        grouped_lines[-1][1].append((xm, ltxt))

                final_lines = []
                for _, segs in grouped_lines:
                    segs.sort(key=lambda s: s[0])
                    final_lines.append(" ".join(s[1] for s in segs).strip())
                return "\n".join(final_lines), round(sum(confs) / max(1, len(confs)), 2)
            except Exception as e:
                logger.warning(f"RapidOCR error: {e}")
        return "", 0.0
