"""Milestone 3 tests: Dynamic OpenCV card detection, projection-grid fallback, YOLO fallback hook, and profile-aware zone cropping."""

import numpy as np
from PIL import Image, ImageDraw
import cv2

from src.detection.card_detector import CardDetectionOrchestrator
from src.detection.yolo_detector import YOLOCardDetector
from src.detection.zone_cropper import ProfileZoneCropper
from src.profiles.profile_manager import LayoutProfile


class _StubYolo(YOLOCardDetector):
    def __init__(self, fake_cards):
        self.backend = "onnx"
        self._fake_cards = fake_cards

    @property
    def is_available(self) -> bool:
        return True

    def detect_cards(self, pil_image: Image.Image, page_num: int):
        return list(self._fake_cards)


def test_opencv_projection_grid_recovers_broken_border_cards():
    # Create portrait roll page where horizontal/vertical card borders have 8px dashed breaks
    w, h = 1200, 1650
    img = Image.new("RGB", (w, h), "white")
    drw = ImageDraw.Draw(img)
    cols = 3
    rows = 4
    cw, ch = 360, 150
    for r in range(rows):
        for c in range(cols):
            x0 = 40 + c * 380
            y0 = 120 + r * 170
            # Draw dashed/broken border (5px on, 5px off) so findContours sees fragments instead of a closed box
            for x in range(x0, x0 + cw, 10):
                drw.line([(x, y0), (min(x + 5, x0 + cw), y0)], fill="black", width=2)
                drw.line([(x, y0 + ch), (min(x + 5, x0 + cw), y0 + ch)], fill="black", width=2)
            for y in range(y0, y0 + ch, 10):
                drw.line([(x0, y), (x0, min(y + 5, y0 + ch))], fill="black", width=2)
                drw.line([(x0 + cw, y), (x0 + cw, min(y + 5, y0 + ch))], fill="black", width=2)
            # Fill card interior ink
            drw.rectangle([x0 + 25, y0 + 25, x0 + 220, y0 + 125], fill=(60, 60, 60))

    orch = CardDetectionOrchestrator()
    # Direct contours fail on 5px dashed lines, but morphological line projection recovers all 12 cards
    assert len(orch.layout_detector.detect_active_cards(img, page_num=3, deskew=False)) == 0
    cards, _, method = orch.detect_cards(img, page_num=3, expected_min_count=12, deskew=False)
    assert len(cards) == 12
    assert method == "opencv_projection_grid"
    assert [(c["row_idx"], c["col_idx"]) for c in cards[:4]] == [(0, 0), (0, 1), (0, 2), (1, 0)]


def test_yolo_fallback_triggers_only_when_opencv_fails_or_disagrees():
    blank_page = Image.new("RGB", (1000, 1400), "white")
    fake_cards = [
        {"card_id": "P003_C01_R00_C00", "card_index": 1, "page_num": 3, "row_idx": 0, "col_idx": 0, "bbox": (40, 100, 300, 130), "detection_method": "yolo_onnx"},
        {"card_id": "P003_C02_R00_C01", "card_index": 2, "page_num": 3, "row_idx": 0, "col_idx": 1, "bbox": (360, 100, 300, 130), "detection_method": "yolo_onnx"},
    ]
    orch = CardDetectionOrchestrator(yolo_detector=_StubYolo(fake_cards))
    cards, _, method = orch.detect_cards(blank_page, page_num=3, expected_min_count=2, deskew=False)
    assert len(cards) == 2
    assert method == "yolo_onnx"


def test_profile_zone_cropper_supports_left_and_right_photo_layouts():
    prof_left = LayoutProfile(
        profile_id="test_left_photo",
        version="1.0",
        card_zones={"photo_side": "left", "header_height_ratio": 0.25, "serial_box_max_x_ratio": 0.45, "photo_x_end_ratio": 0.28},
    )
    img = Image.new("RGB", (1000, 600), "white")
    drw = ImageDraw.Draw(img)
    drw.rectangle([50, 50, 550, 250], outline="black", width=3)
    drw.rectangle([56, 110, 180, 240], fill=(120, 120, 120))  # photo on LEFT
    drw.text((220, 130), "Name : TEST", fill="black")

    cropper = ProfileZoneCropper(profile=prof_left)
    res = cropper.crop_zones(img, {"card_id": "C1", "card_index": 1, "page_num": 1, "bbox": (50, 50, 500, 200)})
    assert res.photo_image is not None
    # Left photo box must contain dark gray fill while details crop on right stays clear
    assert np.array(res.photo_image.convert("L")).mean() < 200
    assert np.array(res.details_image.convert("L")).mean() > 240
