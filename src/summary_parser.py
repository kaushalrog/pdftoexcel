"""Summary Page Parser: Extracts official elector counts from the Summary of Electors page."""

import re
from typing import List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image
import pytesseract

from src.config import TESSERACT_CMD
from src.models import SummaryCounts

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class SummaryPageParser:
    """Parses Male, Female, Third Gender, Total, Additions, Deletions, and Modifications from Summary page."""

    @staticmethod
    def _remove_table_lines(pil_image: Image.Image) -> Image.Image:
        """Remove horizontal and vertical table grid lines so OCR reads numbers cleanly."""
        rgb = np.array(pil_image.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        _, inv = cv2.threshold(gray, 180, 255, cv2.THRESH_BINARY_INV)

        h, w = inv.shape
        horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, w // 25), 1))
        vert_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(30, h // 25)))

        horiz_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, horiz_kernel, iterations=1)
        vert_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, vert_kernel, iterations=1)
        grid = cv2.bitwise_or(horiz_lines, vert_lines)
        # Slightly dilate grid lines before whitening
        grid = cv2.dilate(grid, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)), iterations=1)

        cleaned = gray.copy()
        cleaned[grid > 0] = 255
        return Image.fromarray(cleaned)

    @staticmethod
    def _extract_last_four_ints(line: str) -> Optional[Tuple[int, int, int, int]]:
        nums = [int(n) for n in re.findall(r"\b\d+\b", line)]
        if len(nums) >= 4:
            return nums[-4], nums[-3], nums[-2], nums[-1]
        return None

    def parse(self, summary_image: Image.Image) -> SummaryCounts:
        """Parse Summary of Electors counts from a 300 DPI rendered summary page image."""
        counts = SummaryCounts()
        cleaned = self._remove_table_lines(summary_image)
        w, h = cleaned.size

        # Crop top 86% (covers both Table A Net Elector row and Table B Modifications across roll templates)
        table_crop = cleaned.crop((0, int(h * 0.03), w, int(h * 0.86)))
        raw_crop = summary_image.convert("L").crop((0, int(h * 0.03), w, int(h * 0.86)))
        raw_text = pytesseract.image_to_string(table_crop, lang="eng", config="--psm 6")

        candidate_lines: List[str] = []
        for crop_img in (table_crop, raw_crop):
            data = pytesseract.image_to_data(crop_img, lang="eng", config="--psm 6", output_type=pytesseract.Output.DICT)
            rows_words: List[Tuple[int, str, int]] = []
            for i in range(len(data["text"])):
                txt = (data["text"][i] or "").strip()
                if not txt:
                    continue
                y_mid = int(data["top"][i]) + int(data["height"][i]) // 2
                x_left = int(data["left"][i])
                rows_words.append((y_mid, txt, x_left))

            rows_words.sort(key=lambda t: (t[0], t[2]))
            visual_rows: List[Tuple[int, List[Tuple[int, str]]]] = []
            for y_mid, txt, x_left in rows_words:
                if not visual_rows or abs(y_mid - visual_rows[-1][0]) > 26:
                    visual_rows.append((y_mid, [(x_left, txt)]))
                else:
                    visual_rows[-1][1].append((x_left, txt))

            for _, words in visual_rows:
                words.sort(key=lambda wt: wt[0])
                candidate_lines.append(" ".join(w_txt for _, w_txt in words))
        candidate_lines.extend(ln.strip() for ln in raw_text.splitlines() if ln.strip())

        in_mod_section = False
        for ln in candidate_lines:
            up = ln.upper()
            if "MOTHER ROLL" in up and counts.mother_total is None:
                vals = self._extract_last_four_ints(ln)
                if vals:
                    counts.mother_male, counts.mother_female, counts.mother_third, counts.mother_total = vals
            elif "LIST OF ADDITIONS" in up and counts.additions_total is None:
                vals = self._extract_last_four_ints(ln)
                if vals:
                    counts.additions_male, counts.additions_female, counts.additions_third, counts.additions_total = vals
            elif "LIST OF DELETIONS" in up and counts.deletions_total is None:
                vals = self._extract_last_four_ints(ln)
                if vals:
                    counts.deletions_male, counts.deletions_female, counts.deletions_third, counts.deletions_total = vals
            elif ("DIFFERENCE DUE TO" in up or "MODIFICATION IN GENDER" in up) and counts.gender_diff_total is None:
                vals = self._extract_last_four_ints(ln)
                if vals:
                    counts.gender_diff_male, counts.gender_diff_female, counts.gender_diff_third, counts.gender_diff_total = vals
            elif ("NET ELECTOR" in up or "AFTER THIS REVISION" in up) and counts.net_total is None:
                vals = self._extract_last_four_ints(ln)
                if vals:
                    counts.net_male, counts.net_female, counts.net_third, counts.net_total = vals
            elif "NUMBER OF MODIFICATIONS" in up:
                in_mod_section = True
            elif in_mod_section and ("SUPPLEMENT" in up or "REVISION" in up) and counts.modifications is None:
                nums = [int(n) for n in re.findall(r"\b\d+\b", ln)]
                if nums:
                    counts.modifications = nums[-1]

        # Validate internal arithmetic of parsed summary table
        if None in (counts.mother_total, counts.additions_total, counts.deletions_total, counts.net_total):
            counts.parse_warnings.append("Failed to parse one or more summary table totals")
        else:
            expected_net = counts.mother_total + counts.additions_total - counts.deletions_total + (counts.gender_diff_total or 0)
            if expected_net != counts.net_total:
                counts.parse_warnings.append(
                    f"Summary arithmetic mismatch: {counts.mother_total}+{counts.additions_total}-{counts.deletions_total} != {counts.net_total}"
                )

        if counts.modifications is None:
            # Fallback regex on raw_text below "NUMBER OF MODIFICATIONS"
            m = re.search(r"NUMBER OF MODIFICATIONS.*?\n.*?(\d+)\s*$", raw_text, re.IGNORECASE | re.DOTALL)
            if m:
                counts.modifications = int(m.group(1))

        return counts
