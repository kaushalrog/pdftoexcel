"""Fixed controlled toolset for the Reverse Cross-Verification Agent."""

import base64
import importlib.util
import io
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import urllib.request

import cv2
import fitz
import numpy as np
from PIL import Image, ImageFilter

from src.config import LABELS_CONFIG_PATH, TESSERACT_PSM_BLOCK, TESSERACT_PSM_LINE, TESSERACT_PSM_SPARSE, load_labels_config
from src.cross_verifier_agent.models import AgentWorkItem, HumanQueueEntry, WorkListReport
from src.cross_verifier_agent.worklist import build_work_list
from src.detection.card_detector import CardDetectionOrchestrator
from src.image_preprocessor import ImagePreprocessor
from src.layout_detector import LayoutDetector
from src.models import PageType
from src.ocr_engine import OCREngine
from src.page_classifier import PageClassifier
from src.status_detector import StatusDetector
from src.voter_card_detector import VoterCardDetector
from src.voter_id_validator import VoterIDValidator


class CrossVerificationTools:
    """Deterministic toolbelt for re-reading original PDF pages, cards, zones, and reconciling Excel."""

    def __init__(
        self,
        labels_config_path: Optional[Path] = None,
        vision_callable: Optional[Callable[[Image.Image, str, List[str]], Optional[str]]] = None,
        ollama_vision_model: Optional[str] = None,
    ):
        self.labels_config_path = Path(labels_config_path) if labels_config_path else LABELS_CONFIG_PATH
        self.labels_cfg = load_labels_config(self.labels_config_path)
        self.valid_genders: Dict[str, str] = {}
        for canonical, variants in self.labels_cfg.get("known_genders", {}).items():
            for v in variants:
                self.valid_genders[v.strip().lower()] = canonical

        self.ocr_engine = OCREngine(lang=self.labels_cfg.get("ocr_languages", "eng"))
        self.preprocessor = ImagePreprocessor()
        self.page_classifier = PageClassifier()
        self.layout_detector = LayoutDetector()
        self.card_orchestrator = CardDetectionOrchestrator()
        self.zone_cropper = VoterCardDetector()
        self.status_detector = StatusDetector()
        self.epic_validator = VoterIDValidator()
        self.vision_callable = vision_callable
        self.ollama_vision_model = ollama_vision_model
        self._page_cache: Dict[Tuple[str, int, int, int], Image.Image] = {}
        self._card_cache: Dict[Tuple[str, int, int, bool], List[Dict[str, Any]]] = {}
        self._zone_cache: Dict[Tuple[int, int, int, int, int], Any] = {}

    def get_work_list(
        self,
        pdf_path: Path,
        voters_xlsx_path: Path,
        report_xlsx_path: Optional[Path] = None,
        human_protected_keys: Optional[Set[Tuple[str, str]]] = None,
    ) -> Tuple[WorkListReport, Dict[str, Any]]:
        """Tool: build work list comparing PDF, Excel output, and extraction report."""
        return build_work_list(
            pdf_path=pdf_path,
            voters_xlsx_path=voters_xlsx_path,
            report_xlsx_path=report_xlsx_path,
            labels_config_path=self.labels_config_path,
            human_protected_keys=human_protected_keys,
        )

    def render_page(self, pdf_path: Path, page_no: int, dpi: int = 450, rotation: int = 0) -> Image.Image:
        """Tool: render original PDF page freshly at target DPI with optional rotation fix."""
        key = (str(Path(pdf_path).resolve()), int(page_no), int(dpi), int(rotation))
        if key in self._page_cache:
            return self._page_cache[key]
        doc = fitz.open(str(pdf_path))
        page = doc[page_no - 1]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        doc.close()
        if rotation in (90, 180, 270):
            img = img.rotate(-rotation, expand=True)
        # Bound cache size to avoid RAM buildup on huge rolls
        if len(self._page_cache) > 12:
            self._page_cache.clear()
        self._page_cache[key] = img
        return img

    def classify_page(self, pdf_path: Path, page_no: int, page_img: Optional[Image.Image] = None) -> Tuple[PageType, str]:
        """Tool: classify PDF page type cleanly."""
        if page_img is None:
            page_img = self.render_page(pdf_path, page_no, dpi=180)
        ptype, note = self.page_classifier.classify_with_evidence(page_no, page_img)
        return ptype, note

    def detect_cards(self, page_img: Image.Image, page_no: int, try_alternate_params: bool = False) -> Tuple[List[Dict[str, Any]], Image.Image]:
        """Tool: deskew page and detect all voter card bounding boxes cleanly."""
        if not try_alternate_params:
            deskewed, _ = self.layout_detector.deskew_image(page_img)
            cards = self.layout_detector.detect_active_cards(deskewed, page_no, deskew=False)
            if cards:
                return cards, deskewed
        cards, work_img, _ = self.card_orchestrator.detect_cards(
            page_img,
            page_num=page_no,
            expected_min_count=1 if try_alternate_params else None,
            deskew=True,
        )
        return cards, work_img

    def crop_zone(
        self,
        page_img: Image.Image,
        bbox: Tuple[int, int, int, int],
        zone_name: str,
        pad_px: int = 8,
    ) -> Image.Image:
        """
        Tool: crop a specific voter zone freshly from the original rendered page image,
        never relying solely on a tight previously saved crop. Supports widened serial/EPIC
        crops and targeted horizontal line strips inside details.
        """
        x, y, w, h = bbox
        px0 = max(0, x - pad_px)
        py0 = max(0, y - pad_px)
        px1 = min(page_img.width, x + w + pad_px)
        py1 = min(page_img.height, y + h + pad_px)
        card_img = page_img.crop((px0, py0, px1, py1))
        cw, ch = card_img.size

        if zone_name == "full":
            return card_img

        card_meta = {
            "bbox": (x, y, w, h),
            "page_num": 1,
            "row_idx": 1,
            "col_idx": 1,
            "card_id": "probe",
        }
        zkey = (id(page_img), x, y, w, h)
        if zkey in self._zone_cache:
            zones = self._zone_cache[zkey]
        else:
            zones = self.zone_cropper.crop_card(page_img, card_meta)
            if len(self._zone_cache) > 64:
                self._zone_cache.clear()
            self._zone_cache[zkey] = zones

        if zone_name == "serial":
            return zones.serial_image
        if zone_name == "serial_wide":
            # Isolate ONLY leftmost serial header box (+ generous outward pad, border strokes erased) so neighbor boxes (e.g. Additions #) never pollute serial digits
            card_gray = cv2.cvtColor(np.array(card_img.convert("RGB")), cv2.COLOR_RGB2GRAY)
            tboxes, _ = self.zone_cropper._find_internal_boxes(card_gray)
            if tboxes:
                bx, by, bw, bh = tboxes[0]
                raw = card_img.crop((max(0, bx - 4), max(0, by - 4), min(cw, bx + bw + 4), min(ch, by + bh + 4)))
            else:
                raw = card_img.crop((0, 0, int(cw * 0.34), int(ch * 0.25)))
            return self._erase_box_border_strokes(raw)
        if zone_name == "epic":
            return zones.epic_image
        if zone_name == "epic_wide":
            # Anchor right after top serial/section boxes using detected contours
            card_gray = cv2.cvtColor(np.array(card_img.convert("RGB")), cv2.COLOR_RGB2GRAY)
            tboxes, _ = self.zone_cropper._find_internal_boxes(card_gray)
            rmost = max((b[0] + b[2] for b in tboxes if b[0] + b[2] < int(cw * 0.62)), default=int(cw * 0.44))
            raw = card_img.crop((min(rmost + 2, cw - 30), 0, cw, int(ch * 0.25)))
            return self._erase_box_border_strokes(raw)
        if zone_name == "details":
            return zones.details_image

        det = zones.details_image
        dw, dh = det.size
        if zone_name == "gender_strip":
            return self._pad_white(det.crop((int(dw * 0.28), int(dh * 0.42), dw, int(dh * 0.92))), 16)
        if zone_name == "age_strip":
            return self._pad_white(det.crop((0, int(dh * 0.42), int(dw * 0.65), int(dh * 0.92))), 16)
        if zone_name == "name_strip":
            return self._pad_white(det.crop((0, 0, dw, int(dh * 0.40))), 16)
        if zone_name == "father_strip":
            return self._pad_white(det.crop((0, int(dh * 0.20), dw, int(dh * 0.68))), 16)
        if zone_name == "house_strip":
            return self._pad_white(det.crop((0, int(dh * 0.42), dw, int(dh * 0.86))), 16)
        return det

    @staticmethod
    def _pad_white(img: Image.Image, pad: int = 16) -> Image.Image:
        arr = np.array(img.convert("RGB"))
        return Image.fromarray(cv2.copyMakeBorder(arr, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255)))

    @staticmethod
    def _erase_box_border_strokes(img: Image.Image) -> Image.Image:
        """Remove full-span horizontal/vertical frame lines cleanly while keeping internal digits intact."""
        gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
        gh, gw = gray.shape
        _, inv = cv2.threshold(gray, 195, 255, cv2.THRESH_BINARY_INV)
        h_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (max(18, int(gw * 0.45)), 1))
        v_kern = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(18, int(gh * 0.55))))
        h_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_kern)
        v_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_kern)
        mask = cv2.dilate(cv2.bitwise_or(h_lines, v_lines), cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
        out = gray.copy()
        out[mask > 0] = 255
        padded = cv2.copyMakeBorder(out, 18, 18, 18, 18, cv2.BORDER_CONSTANT, value=255)
        return Image.fromarray(padded)

    def preprocess_variant(self, img: Image.Image, variant: str, is_single_line: bool = False) -> Image.Image:
        """Generate distinct non-destructive image preprocessing variants sized cleanly for OCR text height."""
        h = max(1, img.height)
        target_h = 104 if is_single_line else 380
        scale = min(3.0, max(1.0, target_h / float(h)))
        up = self.ocr_engine.enlarge_image(img.convert("RGB"), scale) if scale > 1.05 else img.convert("RGB")
        gray = cv2.cvtColor(np.array(up), cv2.COLOR_RGB2GRAY)

        if variant in ("enlarge_3x_clean", "clean_gray"):
            gray[gray > 224] = 255
            return Image.fromarray(gray)
        if variant == "otsu_binary":
            _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            return Image.fromarray(otsu)
        if variant == "adaptive_mean":
            blur = cv2.GaussianBlur(gray, (3, 3), 0)
            adap = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 25, 11)
            return Image.fromarray(adap)
        if variant == "clahe_sharp_3x":
            clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(gray)
            blur = cv2.GaussianBlur(clahe, (0, 0), 1.0)
            sharp = cv2.addWeighted(clahe, 1.45, blur, -0.45, 0)
            _, otsu = cv2.threshold(sharp, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            return Image.fromarray(otsu)
        if variant == "stamp_clean_3x":
            cleaned = self.status_detector.remove_stamp_for_ocr(up)
            cgray = cv2.cvtColor(np.array(cleaned.convert("RGB")), cv2.COLOR_RGB2GRAY)
            cgray[cgray > 220] = 255
            return Image.fromarray(cgray)
        return up

    def run_ocr(
        self,
        zone_img: Image.Image,
        zone_type: str,
        engine: str = "tesseract",
        variant: str = "enlarge_3x_clean",
        psm: Optional[int] = None,
    ) -> Tuple[str, float]:
        """Tool: run a specific OCR engine + preprocessing variant on a cropped image zone."""
        is_line = zone_type in ("serial", "epic", "line")
        proc = self.preprocess_variant(zone_img, variant, is_single_line=is_line)
        if engine == "rapidocr":
            if zone_type == "details":
                return self.ocr_engine.ocr_paddle(proc)
            return self.ocr_engine.ocr_neural_line(proc)

        whitelist = None
        use_psm = psm or TESSERACT_PSM_BLOCK
        if zone_type == "serial":
            whitelist = "0123456789"
            use_psm = psm or TESSERACT_PSM_LINE
        elif zone_type == "epic":
            whitelist = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/"
            use_psm = psm or TESSERACT_PSM_LINE
        elif zone_type == "line":
            use_psm = psm or TESSERACT_PSM_LINE

        txt, conf = self.ocr_engine.ocr_tesseract(proc, psm=use_psm, whitelist=whitelist)
        return txt.strip(), conf

    def ask_vision_model(
        self,
        card_img: Image.Image,
        field_name: str,
        ocr_candidates: List[str],
    ) -> Optional[str]:
        """
        Tool: query a strictly LOCAL vision-language model on a hard card crop.
        Never makes network calls outside localhost Ollama and never writes a value alone
        (downstream rule enforces that VLM output must match at least one OCR read + pass validate).
        """
        if self.vision_callable is not None:
            return self.vision_callable(card_img, field_name, ocr_candidates)

        if self.ollama_vision_model:
            try:
                buf = io.BytesIO()
                card_img.save(buf, format="PNG")
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                prompt = (
                    f"Read only the printed value for field '{field_name}' in this voter card image. "
                    f"Keep original spelling and return ONLY the exact value text with no explanation."
                )
                body = json.dumps({
                    "model": self.ollama_vision_model,
                    "prompt": prompt,
                    "images": [b64],
                    "stream": False,
                }).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:11434/api/generate",
                    data=body,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    ans = str(payload.get("response") or "").strip().splitlines()[0].strip()
                    return ans or None
            except Exception:
                return None

        return None

    def validate(
        self,
        col_name: str,
        val: str,
        allow_blank_father: bool = False,
        expected_max_serial: Optional[int] = None,
    ) -> Tuple[bool, str]:
        """Tool: enforce deterministic field validation without guessing."""
        v = str(val or "").strip()
        if col_name == "Serial No":
            if not v.isdigit():
                return False, "Non-numeric serial"
            iv = int(v)
            if iv < 1 or (expected_max_serial and iv > expected_max_serial):
                return False, f"Serial {iv} out of range 1..{expected_max_serial}"
            return True, ""
        if col_name == "Voter ID":
            ok, _, reason = self.epic_validator.validate_epic(v)
            return ok, reason
        if col_name == "Name":
            if not v or len(v) < 2:
                return False, "Empty/too-short Name"
            if re.search(r"\d", v) or any(not (c.isalpha() or c in (" ", ".", "-", "'")) for c in v):
                return False, "Name contains digits or stray symbols"
            return True, ""
        if col_name == "Father Name":
            if allow_blank_father and not v:
                return True, ""
            if not v or len(v) < 2:
                return False, "Empty/too-short Father Name"
            if re.search(r"\d", v) or any(not (c.isalpha() or c in (" ", ".", "-", "'")) for c in v):
                return False, "Father Name contains digits or stray symbols"
            return True, ""
        if col_name == "House No":
            if not v:
                return False, "Blank House No"
            if not any(ch.isdigit() for ch in v):
                return False, "House No lacks digits"
            return True, ""
        if col_name == "Age":
            if not v.isdigit() or not (18 <= int(v) <= 120):
                return False, f"Age {v!r} outside 18-120"
            return True, ""
        if col_name == "Gender":
            if v.strip().lower() not in self.valid_genders:
                return False, f"Invalid Gender {v!r}"
            return True, ""
        return False, f"Unknown column {col_name}"
