"""Voter Card Detector: Crops cards into Serial, Badge, EPIC, and Text Block zones (excluding Photo)."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image

from src.models import CardBoundingBox


@dataclass
class CardCropResult:
    """Holds a card's full crop and its isolated OCR zone crops."""

    bbox_info: CardBoundingBox
    full_image: Image.Image
    serial_image: Image.Image
    badge_image: Optional[Image.Image]
    epic_image: Image.Image
    details_image: Image.Image
    photo_image: Image.Image
    has_left_badge: bool = False

    @property
    def card_id(self) -> str:
        return self.bbox_info.card_id

    @property
    def page_num(self) -> int:
        return self.bbox_info.page_num

    @property
    def row_idx(self) -> int:
        return self.bbox_info.row_idx

    @property
    def col_idx(self) -> int:
        return self.bbox_info.col_idx


class VoterCardDetector:
    """Extracts isolated card crops and OpenCV-detected sub-regions from a page raster."""

    def __init__(self, isolation_margin: int = 3):
        self.isolation_margin = isolation_margin

    @staticmethod
    def _pad_white(pil_img: Image.Image, pad: int = 16) -> Image.Image:
        arr = np.array(pil_img.convert("RGB"))
        padded = cv2.copyMakeBorder(arr, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        return Image.fromarray(padded)

    @staticmethod
    def _trim_border_edges(pil_img: Image.Image, inset_x: int = 5, inset_y: int = 7) -> Image.Image:
        w, h = pil_img.size
        if w <= inset_x * 2 + 4 or h <= inset_y * 2 + 4:
            return pil_img
        return pil_img.crop((inset_x, inset_y, w - inset_x, h - inset_y))

    def _find_internal_boxes(
        self, card_gray: np.ndarray
    ) -> Tuple[List[Tuple[int, int, int, int]], Optional[Tuple[int, int, int, int]]]:
        """Detect top header sub-boxes (serial + optional Additions section box) and right photo box."""
        ch, cw = card_gray.shape
        _, binv = cv2.threshold(card_gray, 200, 255, cv2.THRESH_BINARY_INV)
        cnts, _ = cv2.findContours(binv, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

        top_boxes: List[Tuple[int, int, int, int]] = []
        photo_box: Optional[Tuple[int, int, int, int]] = None

        for cnt in cnts:
            bx, by, bw, bh = cv2.boundingRect(cnt)
            # Header sub-boxes sit flush near the top-LEFT (never in the top-right EPIC zone)
            if (
                by <= ch * 0.12
                and bx <= cw * 0.45
                and (bx + bw) <= cw * 0.62
                and bw >= cw * 0.06
                and bw <= cw * 0.48
                and bh >= ch * 0.11
                and bh <= ch * 0.28
            ):
                top_boxes.append((bx, by, bw, bh))

            # Photo box sits on the right side below header
            if (
                bx >= cw * 0.62
                and by >= ch * 0.14
                and bw >= cw * 0.14
                and bw <= cw * 0.36
                and bh >= ch * 0.45
                and bh <= ch * 0.86
            ):
                if photo_box is None or bw * bh > photo_box[2] * photo_box[3]:
                    photo_box = (bx, by, bw, bh)

        # Keep outer header boxes first and ignore small digit/glyph contours nested inside them
        top_boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
        dedup_top: List[Tuple[int, int, int, int]] = []
        for b in top_boxes:
            bx, by, bw, bh = b
            nested = any(
                kx - 4 <= bx and ky - 4 <= by and (bx + bw) <= (kx + kw + 4) and (by + bh) <= (ky + kh + 4)
                for kx, ky, kw, kh in dedup_top
            )
            if nested:
                continue
            if not any(abs(bx - k[0]) < 10 and abs(by - k[1]) < 10 for k in dedup_top):
                dedup_top.append(b)
        dedup_top.sort(key=lambda b: b[0])

        return dedup_top, photo_box

    def _split_serial_and_badge(
        self, serial_box_crop: Image.Image
    ) -> Tuple[Image.Image, Optional[Image.Image], bool]:
        """
        Split the top-left serial box into (digits_crop, optional_badge_crop, has_left_badge).
        Filters 1-2px border noise so '#' or 'S/E/R/M/Q' on the left never pollutes digits-only OCR.
        """
        inner = self._trim_border_edges(serial_box_crop, inset_x=5, inset_y=7)
        gray = cv2.cvtColor(np.array(inner.convert("RGB")), cv2.COLOR_RGB2GRAY)
        ih, iw = gray.shape
        _, inv = cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY_INV)

        # Remove thin edge lines within 2px of crop perimeter
        inv[:2, :] = 0
        inv[-2:, :] = 0
        inv[:, :2] = 0
        inv[:, -2:] = 0

        col_ink = (inv > 0).sum(axis=0)
        segments: List[Tuple[int, int]] = []
        in_seg = False
        start = 0
        for cx, cnt in enumerate(col_ink):
            if cnt >= 1 and not in_seg:
                in_seg = True
                start = cx
            elif cnt < 1 and in_seg:
                in_seg = False
                if cx - start >= 2:
                    segments.append((start, cx))
        if in_seg and len(col_ink) - start >= 2:
            segments.append((start, len(col_ink)))

        # Merge closely spaced glyphs (e.g., digits of the same serial number)
        merged: List[Tuple[int, int]] = []
        gap_tol = max(10, int(iw * 0.05))
        for s0, s1 in segments:
            if merged and (s0 - merged[-1][1]) < gap_tol:
                merged[-1] = (merged[-1][0], s1)
            else:
                merged.append((s0, s1))

        if len(merged) >= 2:
            # Verify there is a meaningful horizontal whitespace gap between left badge and serial digits
            b0, b1 = merged[0]
            d0, d1 = merged[-1]
            if (d0 - b1) >= max(14, int(iw * 0.08)) and b1 <= iw * 0.45:
                badge_crop = inner.crop((max(0, b0 - 6), 0, min(iw, b1 + 6), ih))
                digits_crop = inner.crop((max(0, d0 - 10), 0, min(iw, d1 + 10), ih))
                return self._pad_white(digits_crop, 18), self._pad_white(badge_crop, 16), True

        if merged:
            d0, d1 = merged[0][0], merged[-1][1]
            digits_crop = inner.crop((max(0, d0 - 10), 0, min(iw, d1 + 10), ih))
            return self._pad_white(digits_crop, 18), None, False

        return self._pad_white(inner, 18), None, False

    def crop_card(self, page_image: Image.Image, card_meta: Dict[str, Any]) -> CardCropResult:
        """
        Crop a single card with inward isolation margins and segment it into:
        - serial_image (digits only)
        - badge_image (optional '#' or 'E/S/R/M/Q' marker)
        - epic_image (top-right EPIC area)
        - details_image (text block excluding photo box)
        - photo_image (photo box, excluded from text OCR)
        """
        x, y, w, h = card_meta["bbox"]
        page_num = card_meta["page_num"]
        row_idx = card_meta["row_idx"]
        col_idx = card_meta["col_idx"]
        card_id = card_meta["card_id"]

        m = self.isolation_margin
        crop_x1 = max(0, x + m)
        crop_y1 = max(0, y + m)
        crop_x2 = min(page_image.width, x + w - m)
        crop_y2 = min(page_image.height, y + h - m)

        card_pil = page_image.crop((crop_x1, crop_y1, crop_x2, crop_y2))
        cw, ch = card_pil.size
        card_gray = cv2.cvtColor(np.array(card_pil.convert("RGB")), cv2.COLOR_RGB2GRAY)

        top_boxes, photo_box = self._find_internal_boxes(card_gray)
        serial_box = top_boxes[0] if top_boxes else (0, 0, int(cw * 0.36), int(ch * 0.22))
        sx, sy, sw, sh = serial_box

        raw_serial_box_img = card_pil.crop((sx, sy, sx + sw, sy + sh))
        serial_crop, badge_crop, has_badge = self._split_serial_and_badge(raw_serial_box_img)

        # EPIC area sits right of top boxes (serial + optional Additions section box)
        rightmost_top = max((b[0] + b[2] for b in top_boxes), default=int(cw * 0.44))
        epic_x0 = max(rightmost_top + 6, int(cw * 0.48))
        epic_y1 = max(sy + sh + 6, int(ch * 0.22))
        epic_raw = card_pil.crop((min(epic_x0, cw - 20), 0, cw - 2, epic_y1))
        epic_crop = self._pad_white(epic_raw, 14)

        # Photo box strictly excluded from text block
        if photo_box is not None:
            px, py, pw_box, ph_box = photo_box
            photo_x1 = max(int(cw * 0.55), px - 6)
            photo_crop = card_pil.crop((px, py, min(cw, px + pw_box), min(ch, py + ph_box)))
        else:
            photo_x1 = int(cw * 0.72)
            photo_crop = card_pil.crop((photo_x1, int(ch * 0.20), cw, ch))

        # Text block: strictly below serial/EPIC header row and strictly left of photo box
        text_y0 = max(sy + sh + 2, int(ch * 0.19))
        details_raw = card_pil.crop((4, text_y0, max(20, photo_x1), max(text_y0 + 10, ch - 4)))
        details_crop = self._pad_white(details_raw, 16)

        bbox_info = CardBoundingBox(
            x=crop_x1,
            y=crop_y1,
            w=crop_x2 - crop_x1,
            h=crop_y2 - crop_y1,
            row_idx=row_idx,
            col_idx=col_idx,
            page_num=page_num,
            card_id=card_id,
        )

        return CardCropResult(
            bbox_info=bbox_info,
            full_image=card_pil,
            serial_image=serial_crop,
            badge_image=badge_crop,
            epic_image=epic_crop,
            details_image=details_crop,
            photo_image=photo_crop,
            has_left_badge=has_badge,
        )
