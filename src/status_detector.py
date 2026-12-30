"""Status Detector: Detects DELETED stamps/badges, '#' modifications, and processes supplements."""

from typing import Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image
import pytesseract

from src.config import DELETION_CODE_LEGEND, TESSERACT_CMD
from src.models import ElectorStatus, RecordType, SupplementLogEntry, VoterRecord

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class StatusDetector:
    """
    Detects deletion markers (badge codes E/S/R/M/Q and diagonal DELETED stamps),
    removes stamp interference where possible before OCR, and applies supplements
    (additions, deletions, corrections) while preserving all rows and logging originals.
    """

    def __init__(self, deletion_legend: Optional[Dict[str, str]] = None):
        self.deletion_legend = deletion_legend or DELETION_CODE_LEGEND

    def parse_deletion_code(self, raw_code_text: str) -> Tuple[Optional[str], Optional[str]]:
        """Parse deletion badge letter (E/S/R/M/Q) and map its description."""
        if not raw_code_text:
            return None, None
        code = raw_code_text.strip().upper()[:1]
        if code in self.deletion_legend:
            return code, self.deletion_legend[code]
        if code.isalpha():
            return code, None
        return None, None

    def detect_serial_and_status(
        self,
        raw_serial_text: str,
        page_type_str: str = "VOTER_GRID",
    ) -> Tuple[Optional[int], bool, ElectorStatus, RecordType, str]:
        """Parse badge + serial text into status and record type."""
        clean_text = (raw_serial_text or "").strip()
        has_hash = "#" in clean_text
        has_del_code = any(ch in clean_text.upper() for ch in self.deletion_legend.keys())

        digits = "".join(ch for ch in clean_text if ch.isdigit())
        serial_num = int(digits) if digits else None

        notes = []
        if has_hash:
            notes.append("Inline # marker")

        if page_type_str == "ADDITIONS":
            rec_type = RecordType.SUPPLEMENT_ADDITION
            status = ElectorStatus.DELETED if has_del_code else ElectorStatus.OK
        elif page_type_str == "DELETIONS":
            rec_type = RecordType.SUPPLEMENT_DELETION
            status = ElectorStatus.DELETED
        elif page_type_str == "CORRECTIONS":
            rec_type = RecordType.SUPPLEMENT_CORRECTION
            status = ElectorStatus.OK
        else:
            rec_type = RecordType.MOTHER_ROLL
            status = ElectorStatus.DELETED if has_del_code else ElectorStatus.OK

        return serial_num, has_hash, status, rec_type, "; ".join(notes)

    def detect_deleted_stamp(self, text_crop: Image.Image) -> Tuple[bool, str]:
        """
        Detect whether a diagonal 'DELETED' stamp overlays the text block.
        Uses thick-stroke distance transform (radius >= 4.5px at 2x to reject blurred
        normal 150 DPI printed text) + rotated OCR verification.
        """
        gray = cv2.cvtColor(np.array(text_crop.convert("RGB")), cv2.COLOR_RGB2GRAY)
        up = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
        _, inv = cv2.threshold(up, 175, 255, cv2.THRESH_BINARY_INV)

        dist = cv2.distanceTransform(inv, cv2.DIST_L2, 5)
        thick_mask = (dist >= 4.5).astype(np.uint8)
        thick_pixels = int(thick_mask.sum())

        # Clean 150 DPI & 300 DPI cards stay under ~2000px at >=4.5px half-width,
        # whereas diagonal DELETED stamps exceed 6000px and span multiple lines.
        if thick_pixels < 2200:
            return False, ""

        ys, xs = np.where(thick_mask > 0)
        span_h = (ys.max() - ys.min()) / float(max(1, up.shape[0]))
        span_w = (xs.max() - xs.min()) / float(max(1, up.shape[1]))
        if span_h < 0.25 or span_w < 0.18:
            return False, ""

        # Confirm diagonal DELETED text at both tilt orientations
        try:
            h, w = up.shape
            for ang in (35.0, -35.0):
                m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ang, 1.0)
                rot = cv2.warpAffine(up, m, (w, h), borderValue=255)
                rtxt = pytesseract.image_to_string(Image.fromarray(rot), lang="eng", config="--psm 11").upper()
                if "DELET" in rtxt or "ELET" in rtxt or "DELE" in rtxt:
                    return True, f"Diagonal DELETED stamp confirmed (thick_px={thick_pixels})"
        except Exception:
            pass

        if thick_pixels >= 3500:
            return True, f"Diagonal stamp thick-stroke detected (thick_px={thick_pixels})"
        return False, ""

    def remove_stamp_for_ocr(self, text_crop: Image.Image) -> Image.Image:
        """
        Suppress thick medium-gray stamp strokes while keeping crisp dark printed voter text.
        """
        gray = cv2.cvtColor(np.array(text_crop.convert("RGB")), cv2.COLOR_RGB2GRAY)
        up = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
        _, inv = cv2.threshold(up, 185, 255, cv2.THRESH_BINARY_INV)

        dist = cv2.distanceTransform(inv, cv2.DIST_L2, 5)
        thick_core = (dist >= 3.4).astype(np.uint8) * 255
        k_dil = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        stamp_mask = cv2.dilate(thick_core, k_dil, iterations=1)

        cleaned = up.copy()
        # Whiten stamp pixels while preserving crisp dark printed text core (< 60)
        cleaned[(stamp_mask > 0) & (up > 60)] = 255
        padded = cv2.copyMakeBorder(cleaned, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
        return Image.fromarray(padded)

    def apply_supplements(
        self,
        mother_records: List[VoterRecord],
        addition_records: List[VoterRecord],
        deletion_records: List[VoterRecord],
        correction_records: List[VoterRecord],
    ) -> Tuple[List[VoterRecord], List[SupplementLogEntry]]:
        """
        Merge additions, deletions, and corrections into the roll without ever deleting rows.
        Logs original values for every correction or deletion applied.
        """
        logs: List[SupplementLogEntry] = []
        by_serial: Dict[int, VoterRecord] = {}
        all_records: List[VoterRecord] = []

        for r in mother_records:
            all_records.append(r)
            if r.serial_number is not None and r.serial_number not in by_serial:
                by_serial[r.serial_number] = r
            if r.has_hash_marker:
                logs.append(
                    SupplementLogEntry(
                        serial_number=r.serial_number,
                        voter_id=r.voter_id,
                        action="INLINE_MODIFICATION",
                        page_no=r.page_no,
                        card_index=r.card_index,
                        note="Inline # marker on mother roll",
                    )
                )
            if r.status == ElectorStatus.DELETED:
                logs.append(
                    SupplementLogEntry(
                        serial_number=r.serial_number,
                        voter_id=r.voter_id,
                        action="INLINE_DELETION",
                        page_no=r.page_no,
                        card_index=r.card_index,
                        note=f"Code={r.deletion_reason_code or 'STAMP'} ({r.deletion_reason_desc or 'DELETED'})",
                    )
                )

        # Additions: append all rows, log each
        for r in addition_records:
            all_records.append(r)
            if r.serial_number is not None and r.serial_number not in by_serial:
                by_serial[r.serial_number] = r
            logs.append(
                SupplementLogEntry(
                    serial_number=r.serial_number,
                    voter_id=r.voter_id,
                    action="ADDITION",
                    page_no=r.page_no,
                    card_index=r.card_index,
                    new_values={"name": r.name, "voter_id": r.voter_id},
                    note="Added from List of Additions",
                )
            )

        # Deletions supplement: mark matching serial DELETED (never delete row)
        for d in deletion_records:
            target = by_serial.get(d.serial_number) if d.serial_number is not None else None
            if target is not None:
                orig = {"status": target.status.value}
                target.status = ElectorStatus.DELETED
                target.deletion_reason_code = d.deletion_reason_code or target.deletion_reason_code
                target.deletion_reason_desc = d.deletion_reason_desc or target.deletion_reason_desc
                logs.append(
                    SupplementLogEntry(
                        serial_number=target.serial_number,
                        voter_id=target.voter_id,
                        action="DELETION",
                        page_no=d.page_no,
                        card_index=d.card_index,
                        original_values=orig,
                        new_values={"status": ElectorStatus.DELETED.value},
                        note="Marked DELETED from List of Deletions",
                    )
                )
            else:
                d.status = ElectorStatus.DELETED
                all_records.append(d)
                logs.append(
                    SupplementLogEntry(
                        serial_number=d.serial_number,
                        voter_id=d.voter_id,
                        action="DELETION_UNMATCHED",
                        page_no=d.page_no,
                        card_index=d.card_index,
                        new_values={"status": ElectorStatus.DELETED.value},
                        note="Deletion entry not found in mother roll; kept as DELETED row",
                    )
                )

        # Corrections supplement: apply corrected fields to matching serial, keeping original values in log
        for c in correction_records:
            target = by_serial.get(c.serial_number) if c.serial_number is not None else None
            if target is not None:
                orig_vals: Dict[str, object] = {}
                new_vals: Dict[str, object] = {}
                for attr in ("voter_id", "name", "father_name", "house_no", "age", "gender", "raw_gender_text", "relationship_type", "relative_name"):
                    new_v = getattr(c, attr)
                    old_v = getattr(target, attr)
                    if new_v not in (None, "") and new_v != old_v:
                        orig_vals[attr] = old_v.value if hasattr(old_v, "value") else old_v
                        new_vals[attr] = new_v.value if hasattr(new_v, "value") else new_v
                        setattr(target, attr, new_v)
                logs.append(
                    SupplementLogEntry(
                        serial_number=target.serial_number,
                        voter_id=target.voter_id,
                        action="CORRECTION",
                        page_no=c.page_no,
                        card_index=c.card_index,
                        original_values=orig_vals,
                        new_values=new_vals,
                        note=f"Applied correction from page {c.page_no}",
                    )
                )
            else:
                c.review_reasons.append(f"Correction entry serial {c.serial_number} not found in mother roll")
                c.status = ElectorStatus.REVIEW
                all_records.append(c)
                logs.append(
                    SupplementLogEntry(
                        serial_number=c.serial_number,
                        voter_id=c.voter_id,
                        action="CORRECTION_UNMATCHED",
                        page_no=c.page_no,
                        card_index=c.card_index,
                        note="Matching serial not found; appended for REVIEW",
                    )
                )

        return all_records, logs
