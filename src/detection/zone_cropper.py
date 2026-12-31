"""Profile-Aware Zone Cropper: Wraps VoterCardDetector cleanly while supporting left/right photo placement from LayoutProfile."""

from typing import Any, Dict, Optional
import cv2
import numpy as np
from PIL import Image

from src.profiles.profile_manager import LayoutProfile
from src.voter_card_detector import CardCropResult, VoterCardDetector


class ProfileZoneCropper:
    """Crops serial, EPIC, photo-excluded text block, and optional badge zones based on LayoutProfile hints."""

    def __init__(self, profile: Optional[LayoutProfile] = None):
        self.profile = profile
        self.legacy_detector = VoterCardDetector()

    def crop_zones(self, page_image: Image.Image, card_meta: Dict[str, Any]) -> CardCropResult:
        zones = self.profile.card_zones if self.profile else {}
        photo_side = str(zones.get("photo_side", "right")).lower()
        if photo_side != "left":
            # Standard ECI right-side photo layout: use proven internal-box + right-glyph-safe detector
            return self.legacy_detector.crop_card(page_image, card_meta)

        # Alternate left-side photo layout (generalized without hardcoding ECI AP geometry)
        bx, by, bw, bh = card_meta["bbox"]
        card_img = page_image.crop((bx, by, bx + bw, by + bh))
        hdr_ratio = float(zones.get("header_height_ratio", 0.27))
        ser_ratio = float(zones.get("serial_box_max_x_ratio", 0.45))
        photo_end_ratio = float(zones.get("photo_x_end_ratio", 0.265))

        hy = int(bh * hdr_ratio)
        sx = int(bw * ser_ratio)
        px = int(bw * photo_end_ratio)

        serial_band = self.legacy_detector._trim_border_edges(card_img.crop((0, 0, sx, hy)))
        epic_img = self.legacy_detector._pad_white(self.legacy_detector._trim_border_edges(card_img.crop((sx, 0, bw, hy))))
        serial_clean, badge_img, has_badge = self.legacy_detector._split_serial_and_badge(serial_band)
        details_img = self.legacy_detector._pad_white(self.legacy_detector._trim_border_edges(card_img.crop((px, hy, bw, bh))), pad=14)
        photo_img = card_img.crop((4, hy + 2, px, bh - 4))

        return CardCropResult(
            bbox_info=card_meta,
            full_image=card_img,
            serial_image=serial_clean,
            badge_image=badge_img,
            epic_image=epic_img,
            details_image=details_img,
            photo_image=photo_img,
            has_left_badge=has_badge,
        )
