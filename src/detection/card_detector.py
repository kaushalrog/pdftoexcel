"""Dynamic Card Detection Orchestrator: Profile-guided OpenCV Contours -> Projection Grid Fallback -> YOLO Fallback."""

from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image

from src.detection.yolo_detector import YOLOCardDetector
from src.layout_detector import LayoutDetector
from src.profiles.profile_manager import LayoutProfile


class CardDetectionOrchestrator:
    """
    Detects voter card bounding boxes using:
    1. OpenCV contours + border-line clustering + neighbor slot rebuild, configured from LayoutProfile (if provided).
    2. OpenCV horizontal/vertical ink-projection fallback for weak/broken-border grids.
    3. YOLO single-class fallback when OpenCV fails or disagrees with expected grid/count bounds.
    """

    def __init__(
        self,
        profile: Optional[LayoutProfile] = None,
        yolo_detector: Optional[YOLOCardDetector] = None,
    ):
        self.profile = profile
        grid_cfg = profile.grid_shape if profile else {}
        self.layout_detector = LayoutDetector(
            min_card_width_ratio=float(grid_cfg.get("min_card_width_ratio", 0.18)),
            max_card_width_ratio=float(grid_cfg.get("max_card_width_ratio", 0.45)),
            min_card_height_ratio=float(grid_cfg.get("min_card_height_ratio", 0.05)),
            max_card_height_ratio=float(grid_cfg.get("max_card_height_ratio", 0.16)),
        )
        self.yolo_detector = yolo_detector or YOLOCardDetector()

    def _projection_grid_fallback(self, work_img: Image.Image, page_num: int, skew_angle: float) -> List[Dict[str, Any]]:
        """
        Infer columns & rows via morphological line amplification + projection peaks
        when faint scans break standard contour loops. Returns empty list if no valid grid forms.
        """
        rgb = np.array(work_img.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        h, w = gray.shape
        _, binary = cv2.threshold(gray, 205, 255, cv2.THRESH_BINARY_INV)

        # Bridge small scan gaps along horizontal & vertical border lines before opening long grid lines
        h_gap = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (14, 1)))
        v_gap = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 14)))
        h_k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, w // 30), 1))
        v_k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, h // 45)))
        h_lines = cv2.morphologyEx(h_gap, cv2.MORPH_OPEN, h_k)
        v_lines = cv2.morphologyEx(v_gap, cv2.MORPH_OPEN, v_k)
        grid = cv2.dilate(cv2.bitwise_or(h_lines, v_lines), cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))

        contours, _ = cv2.findContours(grid, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cands: List[Tuple[int, int, int, int]] = []
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            wr = cw / float(w)
            hr = ch / float(h)
            if not (self.layout_detector.min_card_width_ratio <= wr <= self.layout_detector.max_card_width_ratio):
                continue
            if not (self.layout_detector.min_card_height_ratio <= hr <= self.layout_detector.max_card_height_ratio):
                continue
            ar = cw / float(max(1, ch))
            if self.layout_detector.min_aspect_ratio <= ar <= self.layout_detector.max_aspect_ratio:
                cands.append((x, y, cw, ch))

        if not cands:
            return []

        cands.sort(key=lambda b: b[2] * b[3], reverse=True)
        deduped: List[Tuple[int, int, int, int]] = []
        for box in cands:
            if any(self.layout_detector._iou(box, prev) > 0.40 or self.layout_detector._is_contained_in(box, prev) for prev in deduped):
                continue
            bx, by, bw, bh = box
            interior = binary[by + 4:by + bh - 4, bx + 4:bx + bw - 4]
            if interior.size == 0 or (cv2.countNonZero(interior) / float(interior.size)) < self.layout_detector.min_ink_density:
                continue
            deduped.append(box)

        if not deduped:
            return []

        deduped, rebuilt_set = self.layout_detector._rebuild_missing_grid_slots(deduped, binary, w, h)
        med_h = float(np.median([b[3] for b in deduped]))
        row_tol = max(12.0, med_h * 0.45)
        deduped.sort(key=lambda b: (b[1] + b[3] / 2.0, b[0]))
        rows: List[List[Tuple[int, int, int, int]]] = []
        for box in deduped:
            yc = box[1] + box[3] / 2.0
            if not rows or abs(yc - float(np.mean([b[1] + b[3] / 2.0 for b in rows[-1]]))) > row_tol:
                rows.append([box])
            else:
                rows[-1].append(box)

        out: List[Dict[str, Any]] = []
        seq = 0
        for r_idx, row_boxes in enumerate(rows):
            row_boxes.sort(key=lambda b: b[0])
            for c_idx, (x, y, cw, ch) in enumerate(row_boxes):
                seq += 1
                out.append({
                    "card_id": f"P{page_num:03d}_C{seq:02d}_R{r_idx:02d}_C{c_idx:02d}",
                    "card_index": seq,
                    "page_num": page_num,
                    "row_idx": r_idx,
                    "col_idx": c_idx,
                    "bbox": (int(x), int(y), int(cw), int(ch)),
                    "skew_angle": skew_angle,
                    "detection_method": "opencv_projection_grid",
                    "rebuilt_from_neighbors": (x, y, cw, ch) in rebuilt_set,
                })
        return out

    def detect_cards(
        self,
        pil_image: Image.Image,
        page_num: int,
        expected_min_count: Optional[int] = None,
        deskew: bool = True,
    ) -> Tuple[List[Dict[str, Any]], Image.Image, str]:
        """
        Detect voter cards dynamically. Falls back from OpenCV contours -> OpenCV morphological line grid -> YOLO.
        Returns (cards_list, working_image, detection_method).
        """
        work_img = pil_image
        skew_angle = 0.0
        if deskew:
            work_img, skew_angle = self.layout_detector.deskew_image(pil_image)

        cards = self.layout_detector.detect_active_cards(work_img, page_num=page_num, deskew=False)
        for c in cards:
            c.setdefault("detection_method", "opencv_contours")

        # Trigger Stage 2 if contours missed or came in below expected count
        disagreed = expected_min_count is not None and len(cards) < expected_min_count
        if len(cards) == 0 or disagreed:
            proj_cards = self._projection_grid_fallback(work_img, page_num=page_num, skew_angle=skew_angle)
            if len(proj_cards) > len(cards):
                cards = proj_cards

        disagreed_after_cv = (expected_min_count is not None and len(cards) != expected_min_count)
        if (len(cards) == 0 or disagreed_after_cv) and self.yolo_detector.is_available:
            yolo_cards = self.yolo_detector.detect_cards(work_img, page_num=page_num)
            if len(yolo_cards) > len(cards) or (expected_min_count is not None and abs(len(yolo_cards) - expected_min_count) < abs(len(cards) - expected_min_count)):
                cards = yolo_cards

        method = cards[0]["detection_method"] if cards else ("none_yolo_unavailable" if not self.yolo_detector.is_available else "none")
        return cards, work_img, method
