"""Page Auditor: Inspects every PDF page for type, source mode, quality, hashes, printed page numbers, rotation, and metadata."""

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image
import pytesseract

from src.config import TESSERACT_CMD
from src.layout_detector import LayoutDetector
from src.models import PageType
from src.page_classifier import PageClassifier
from src.pdf_processor import PDFProcessor

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

_PRINTED_PAGE_RE = re.compile(r"\bPage\s+(\d{1,4})\s*(?:of\s+\d{1,4})?\b", re.IGNORECASE)
_CORNER_PAGE_NUM_RE = re.compile(r"\b(\d{1,3})\s*$")
_AC_RE = re.compile(r"Assembly\s+Constituency\s*(?:No\.?\s*and\s*Name)?\s*[:\-]?\s*([^\r\n]+)", re.IGNORECASE)
_PART_RE = re.compile(r"Part\s*(?:No\.?|Number)\s*[:\-]?\s*([0-9A-Za-z\-]+)", re.IGNORECASE)
_SECTION_RE = re.compile(r"Section\s*(?:No\.?\s*and\s*Name)?\s*[:\-]?\s*([^\r\n]+)", re.IGNORECASE)
_POLLING_RE = re.compile(r"No\.?\s*and\s*Name\s*of\s*Polling\s*Station\s*[:\-]?\s*([^\r\n]+)", re.IGNORECASE)


class PageAuditor:
    """
    Performs full Milestone 2 page accounting without hardcoding page numbers:
    - Selects IMAGE_OCR vs EMBEDDED_TEXT_VERIFIED by comparing embedded text against sample OCR.
    - Computes image hash (duplicate page detection), ink density & sharpness (blank/damaged page checks),
      and rotation/skew metrics.
    - Extracts constituency, polling station, part number, section name, and printed page number.
    - Audits page sequence for missing printed pages, duplicate hashes, out-of-order pages, and UNKNOWN pages.
    """

    def __init__(
        self,
        classifier: Optional[PageClassifier] = None,
        layout_detector: Optional[LayoutDetector] = None,
    ):
        self.layout_detector = layout_detector or LayoutDetector()
        self.classifier = classifier or PageClassifier(layout_detector=self.layout_detector)

    @staticmethod
    def compute_image_sha256(pil_image: Image.Image) -> str:
        """Compute canonical low-res thumbnail SHA-256 to catch exact or near-identical duplicate page images."""
        thumb = pil_image.convert("L").resize((240, 340), Image.Resampling.BILINEAR)
        arr = (np.array(thumb) // 8).astype(np.uint8)
        return hashlib.sha256(arr.tobytes()).hexdigest()[:24]

    @staticmethod
    def analyze_image_quality(pil_image: Image.Image) -> Dict[str, Any]:
        gray = cv2.cvtColor(np.array(pil_image.convert("RGB")), cv2.COLOR_RGB2GRAY)
        ink_ratio = float(np.mean(gray < 200))
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        is_blank = ink_ratio < 0.0025
        # Severely smeared / solid dark damaged frame / ultra-blurry non-blank page
        is_damaged = (not is_blank) and (sharpness < 12.0 or ink_ratio > 0.65)
        return {
            "ink_ratio": round(ink_ratio, 5),
            "sharpness": round(sharpness, 2),
            "is_blank": is_blank,
            "is_damaged": is_damaged,
        }

    def check_source_mode(
        self,
        pdf_page: Any,
        rendered_img: Image.Image,
    ) -> Tuple[str, str]:
        """
        Return ('EMBEDDED_TEXT_VERIFIED', reason) ONLY when PDF has real fonts (not GlyphLessFont)
        and its text agrees well with OCR on a header crop. Otherwise enforce 'IMAGE_OCR'.
        """
        fonts = [f[3] for f in pdf_page.get_fonts() if len(f) > 3]
        if not fonts or any("GlyphLess" in str(fn) for fn in fonts):
            return "IMAGE_OCR", "No reliable vector fonts (image scan or GlyphLessFont)"

        embedded = (pdf_page.get_text("text") or "").strip()
        if len(embedded) < 20:
            return "IMAGE_OCR", "Embedded text empty or too short"

        w, h = rendered_img.size
        hdr = rendered_img.crop((0, 0, w, int(h * 0.25)))
        try:
            ocr_txt = pytesseract.image_to_string(hdr, lang="eng", config="--psm 6").strip()
        except Exception:
            ocr_txt = ""

        emb_words = set(re.findall(r"[A-Za-z0-9]{3,}", embedded.upper()))
        ocr_words = set(re.findall(r"[A-Za-z0-9]{3,}", ocr_txt.upper()))
        if not ocr_words:
            return "IMAGE_OCR", "Sample OCR produced no tokens to verify embedded text"
        overlap = len(emb_words & ocr_words) / float(len(ocr_words))
        if overlap >= 0.70:
            return "EMBEDDED_TEXT_VERIFIED", f"Embedded text verified against sample OCR (overlap={overlap:.2f})"
        return "IMAGE_OCR", f"Embedded text diverged from sample OCR (overlap={overlap:.2f})"

    @staticmethod
    def extract_header_footer_metadata(rendered_img: Image.Image) -> Dict[str, Any]:
        """OCR header and footer bands to extract printed page number and booth metadata."""
        w, h = rendered_img.size
        hdr_img = rendered_img.crop((0, 0, w, int(h * 0.14)))
        ftr_img = rendered_img.crop((0, int(h * 0.90), w, h))
        try:
            hdr_txt = pytesseract.image_to_string(hdr_img, lang="eng", config="--psm 6").strip()
        except Exception:
            hdr_txt = ""
        try:
            ftr_txt = pytesseract.image_to_string(ftr_img, lang="eng", config="--psm 6").strip()
        except Exception:
            ftr_txt = ""

        printed_page: Optional[int] = None
        m_pg = _PRINTED_PAGE_RE.search(ftr_txt) or _PRINTED_PAGE_RE.search(hdr_txt)
        if m_pg:
            printed_page = int(m_pg.group(1))
        else:
            for line in ftr_txt.splitlines():
                m_c = _CORNER_PAGE_NUM_RE.search(line.strip())
                if m_c and 1 <= int(m_c.group(1)) <= 999:
                    printed_page = int(m_c.group(1))
                    break

        ac_m = _AC_RE.search(hdr_txt)
        part_m = _PART_RE.search(hdr_txt)
        sec_m = _SECTION_RE.search(hdr_txt)
        poll_m = _POLLING_RE.search(hdr_txt)

        constituency = ac_m.group(1).strip() if ac_m else ""
        part_no = part_m.group(1).strip() if part_m else ""
        section_name = sec_m.group(1).strip() if sec_m else ""
        polling_station = poll_m.group(1).strip() if poll_m else ""

        # Trim Part No / pipe suffix if leaked into Constituency line or Section line
        if "Part" in section_name:
            section_name = section_name.split("Part")[0].strip()
        if "Part" in constituency:
            constituency = constituency.split("Part")[0].strip()
        constituency = constituency.split("|")[0].strip()
        constituency = re.sub(r"(\(SC\)|\(ST\))\s+\1", r"\1", constituency, flags=re.IGNORECASE).strip()

        return {
            "printed_page_no": printed_page,
            "constituency": constituency[:120],
            "polling_station": polling_station[:120],
            "part_no": part_no[:24],
            "section_name": section_name[:120],
        }

    def audit_page(
        self,
        proc: PDFProcessor,
        page_no: int,
        dpi: int = 200,
    ) -> Dict[str, Any]:
        """Inspect and classify a single page (1-indexed), capturing any page-level error safely."""
        pidx = page_no - 1
        pdf_page = proc.doc[pidx]
        pdf_rot = int(getattr(pdf_page, "rotation", 0) or 0)
        img, _ = proc.render_page(pidx, dpi=dpi)
        deskewed, skew_angle = self.layout_detector.deskew_image(img)

        qual = self.analyze_image_quality(deskewed)
        img_hash = self.compute_image_sha256(deskewed)
        source_mode, src_reason = self.check_source_mode(pdf_page, deskewed)

        # Detect unintended 90/270 sideways orientation on portrait rolls
        extra_rot = 0
        if deskewed.width > deskewed.height * 1.1:
            extra_rot = 90

        meta = self.extract_header_footer_metadata(deskewed)
        cards = self.layout_detector.detect_active_cards(deskewed, page_num=page_no, deskew=False)
        card_count = len(cards)

        if qual["is_blank"]:
            ptype = PageType.UNKNOWN
            evidence = "Blank or near-empty page (ink_ratio below threshold)"
        elif qual["is_damaged"]:
            ptype, evidence = self.classifier.classify_with_evidence(page_no, deskewed, detected_cards_count=card_count)
            evidence = f"Damaged/low-sharpness warning ({qual['sharpness']}) | {evidence}"
        else:
            ptype, evidence = self.classifier.classify_with_evidence(page_no, deskewed, detected_cards_count=card_count)

        status = "REVIEW" if (ptype == PageType.UNKNOWN or qual["is_blank"] or qual["is_damaged"]) else "DONE"

        return {
            "page_no": page_no,
            "page_type": ptype.value,
            "status": status,
            "source_mode": source_mode,
            "image_sha256": img_hash,
            "printed_page_no": meta["printed_page_no"],
            "rotation_deg": (pdf_rot + extra_rot) % 360,
            "skew_angle": round(float(skew_angle), 3),
            "is_blank": qual["is_blank"],
            "is_damaged": qual["is_damaged"],
            "constituency": meta["constituency"],
            "polling_station": meta["polling_station"],
            "part_no": meta["part_no"],
            "section_name": meta["section_name"],
            "card_count": card_count,
            "evidence": f"{evidence} | src={src_reason}",
            "error": None,
        }

    @staticmethod
    def analyze_document_anomalies(pages: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Detect duplicate page image hashes, out-of-order printed page numbers, missing printed pages, rotated/damaged/unknown pages."""
        seen_hashes: Dict[str, int] = {}
        duplicate_pages: List[Tuple[int, int]] = []
        out_of_order_pages: List[int] = []
        rotated_pages: List[int] = []
        blank_pages: List[int] = []
        damaged_pages: List[int] = []
        unknown_pages: List[int] = []
        printed_seq: List[int] = []

        last_printed: Optional[int] = None
        for p in sorted(pages, key=lambda x: int(x["page_no"])):
            pno = int(p["page_no"])
            h = p.get("image_sha256")
            if h:
                if h in seen_hashes and not p.get("is_blank"):
                    p["is_duplicate_of"] = seen_hashes[h]
                    duplicate_pages.append((pno, seen_hashes[h]))
                else:
                    seen_hashes[h] = pno

            pp = p.get("printed_page_no")
            if pp is not None:
                printed_seq.append(int(pp))
                if last_printed is not None and int(pp) <= last_printed:
                    p["is_out_of_order"] = True
                    out_of_order_pages.append(pno)
                else:
                    last_printed = int(pp)

            if int(p.get("rotation_deg") or 0) != 0 or abs(float(p.get("skew_angle") or 0.0)) > 4.0:
                rotated_pages.append(pno)
            if p.get("is_blank"):
                blank_pages.append(pno)
            if p.get("is_damaged"):
                damaged_pages.append(pno)
            if p.get("page_type") == PageType.UNKNOWN.value:
                unknown_pages.append(pno)

        missing_printed: List[int] = []
        if len(printed_seq) >= 2:
            p_min, p_max = min(printed_seq), max(printed_seq)
            if (p_max - p_min) <= len(pages) + 20:
                seen_p = set(printed_seq)
                missing_printed = [x for x in range(p_min, p_max + 1) if x not in seen_p]

        return {
            "total_pages_accounted": len(pages),
            "duplicate_pages": duplicate_pages,
            "out_of_order_pages": out_of_order_pages,
            "missing_printed_pages": missing_printed,
            "rotated_pages": rotated_pages,
            "blank_pages": blank_pages,
            "damaged_pages": damaged_pages,
            "unknown_pages": unknown_pages,
        }
