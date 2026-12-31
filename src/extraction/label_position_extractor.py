"""Position & Label Field Extractor: Combines bounding-box line geometry with printed labels (Milestone 4)."""

import re
from typing import Any, Dict, List, Optional
from src.field_extractor import FieldExtractor
from src.ocr.script_config import LineEvidence


class LabelPositionExtractor:
    """
    Reconstructs visual text order from OCR bounding-box coordinates (`LineEvidence`)
    and extracts voter fields via printed labels, handling wrapped names and split columns.
    """

    def __init__(self, field_extractor: Optional[FieldExtractor] = None):
        self.fe = field_extractor or FieldExtractor()

    @staticmethod
    def _normalize_label_prefix_spaces(line: str) -> str:
        """
        Collapse accidental OCR internal spaces ONLY inside recognized label prefixes before ':'
        (e.g. 'House Nu mber: 4-78' -> 'House Number: 4-78', 'Husban ds Name: X' -> 'Husbands Name: X')
        without ever mutating voter names or house values after ':'.
        """
        m = re.match(r"^\s*([A-Za-z'\s]{2,26})(:)(.*)$", line)
        if not m:
            return line
        prefix_raw, colon, rest = m.group(1), m.group(2), m.group(3)
        compact = re.sub(r"\s+", "", prefix_raw).lower()
        canonical_map = {
            "name": "Name",
            "nama": "Name",
            "namo": "Name",
            "electorsname": "Electors Name",
            "fathersname": "Fathers Name",
            "father'sname": "Father's Name",
            "fathername": "Father Name",
            "husbandsname": "Husbands Name",
            "husband'sname": "Husband's Name",
            "husbandname": "Husband Name",
            "mothersname": "Mothers Name",
            "mother'sname": "Mother's Name",
            "mothername": "Mother Name",
            "others": "Others",
            "othersname": "Others Name",
            "other'sname": "Other's Name",
            "housenumber": "House Number",
            "housenurmber": "House Number",
            "housenumbor": "House Number",
            "housenumbar": "House Number",
            "houseno": "House No",
            "hno": "H.No",
            "doorno": "Door No",
            "age": "Age",
            "gender": "Gender",
            "sex": "Sex",
        }
        if compact in canonical_map:
            return f"{canonical_map[compact]}{colon}{rest}"
        return line

    @staticmethod
    def lines_from_bboxes(lines: List[LineEvidence], y_tol_px: Optional[float] = None) -> str:
        """Sort detected lines top-to-bottom and join co-planar tokens left-to-right."""
        if not lines:
            return ""
        heights = [ln.bbox[3] for ln in lines if ln.bbox and ln.bbox[3] > 0]
        med_h = float(sorted(heights)[len(heights) // 2]) if heights else 24.0
        tol = y_tol_px if y_tol_px is not None else max(8.0, med_h * 0.55)

        ordered = sorted(lines, key=lambda ln: ((ln.bbox[1] if ln.bbox else 0), (ln.bbox[0] if ln.bbox else 0)))
        rows: List[List[LineEvidence]] = []
        for ln in ordered:
            ym = (ln.bbox[1] + ln.bbox[3] / 2.0) if ln.bbox else 0.0
            if not rows:
                rows.append([ln])
            else:
                prev_ym = sum((x.bbox[1] + x.bbox[3] / 2.0) if x.bbox else 0.0 for x in rows[-1]) / len(rows[-1])
                if abs(ym - prev_ym) <= tol:
                    rows[-1].append(ln)
                else:
                    rows.append([ln])

        out_lines: List[str] = []
        for grp in rows:
            grp.sort(key=lambda x: x.bbox[0] if x.bbox else 0)
            out_lines.append(" ".join(x.text.strip() for x in grp if x.text.strip()))
        return "\n".join(out_lines)

    def extract_from_evidence(
        self,
        raw_text: str,
        line_evidences: Optional[List[LineEvidence]] = None,
    ) -> Dict[str, Any]:
        """Extract structured fields using bounding-box ordering (if available) + label rules."""
        ordered_text = self.lines_from_bboxes(line_evidences) if line_evidences and any(ln.bbox for ln in line_evidences) else raw_text
        if not ordered_text:
            ordered_text = raw_text or ""

        # Collapse accidental OCR spaces strictly on label prefixes before ':', preserving data after ':'
        normalized_lines = [self._normalize_label_prefix_spaces(ln) for ln in ordered_text.splitlines() if ln.strip()]
        return self.fe.parse_text_block("\n".join(normalized_lines))
