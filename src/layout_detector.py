"""Layout Detector: Deskewing and OpenCV card border detection (no hardcoded grid)."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image


class LayoutDetector:
    """
    Deskews rendered roll pages and detects bordered voter cards using OpenCV.
    Does NOT hardcode a 3x10 grid or fixed pixel coordinates.
    Orders detected cards left-to-right within each row, then top-to-bottom.
    """

    def __init__(
        self,
        min_card_width_ratio: float = 0.18,
        max_card_width_ratio: float = 0.45,
        min_card_height_ratio: float = 0.05,
        max_card_height_ratio: float = 0.16,
        min_aspect_ratio: float = 1.7,
        max_aspect_ratio: float = 3.4,
        min_ink_density: float = 0.008,
        bin_threshold: int = 200,
        min_border_support: float = 0.70,
    ):
        self.min_card_width_ratio = min_card_width_ratio
        self.max_card_width_ratio = max_card_width_ratio
        self.min_card_height_ratio = min_card_height_ratio
        self.max_card_height_ratio = max_card_height_ratio
        self.min_aspect_ratio = min_aspect_ratio
        self.max_aspect_ratio = max_aspect_ratio
        self.min_ink_density = min_ink_density
        self.bin_threshold = bin_threshold
        self.min_border_support = min_border_support

    def estimate_skew_angle(self, gray: np.ndarray) -> float:
        """
        Estimate page skew angle (degrees) from long horizontal border lines.
        Returns angle in degrees to rotate counter-clockwise to level the page.
        """
        h, w = gray.shape
        # Work on downsampled copy for fast Hough line detection
        scale = min(1.0, 1200.0 / max(w, h))
        small = cv2.resize(gray, (int(w * scale), int(h * scale))) if scale < 1.0 else gray
        edges = cv2.Canny(small, 50, 150, apertureSize=3)

        min_len = max(60, int(small.shape[1] * 0.15))
        lines = cv2.HoughLinesP(
            edges,
            rho=1,
            theta=np.pi / 1800.0,  # 0.1 deg precision
            threshold=80,
            minLineLength=min_len,
            maxLineGap=20,
        )
        if lines is None:
            return 0.0

        angles = []
        for line in lines:
            x1, y1, x2, y2 = line[0]
            dx = x2 - x1
            dy = y2 - y1
            if abs(dx) < 20:
                continue
            ang = float(np.degrees(np.arctan2(dy, dx)))
            # Only consider near-horizontal lines (within +/- 8 degrees)
            if abs(ang) <= 8.0:
                angles.append(ang)

        if len(angles) < 3:
            return 0.0

        median_ang = float(np.median(angles))
        if abs(median_ang) < 0.12:
            return 0.0
        return median_ang

    def deskew_image(self, pil_image: Image.Image) -> Tuple[Image.Image, float]:
        """Deskew a PIL RGB image if significant skew (>= 0.12 deg) is detected."""
        rgb = np.array(pil_image.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        angle = self.estimate_skew_angle(gray)
        if abs(angle) < 0.12:
            return pil_image, 0.0

        h, w = rgb.shape[:2]
        center = (w / 2.0, h / 2.0)
        rot_mat = cv2.getRotationMatrix2D(center, angle, 1.0)
        deskewed = cv2.warpAffine(
            rgb,
            rot_mat,
            (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
        return Image.fromarray(deskewed), round(angle, 3)

    def _iou(self, a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
        ax, ay, aw, ah = a
        bx, by, bw, bh = b
        x1 = max(ax, bx)
        y1 = max(ay, by)
        x2 = min(ax + aw, bx + bw)
        y2 = min(ay + ah, by + bh)
        inter = max(0, x2 - x1) * max(0, y2 - y1)
        if inter == 0:
            return 0.0
        union = aw * ah + bw * bh - inter
        return inter / union if union > 0 else 0.0

    def _is_contained_in(self, inner: Tuple[int, int, int, int], outer: Tuple[int, int, int, int]) -> bool:
        ix, iy, iw, ih = inner
        ox, oy, ow, oh = outer
        return ix >= ox - 4 and iy >= oy - 4 and (ix + iw) <= (ox + ow + 4) and (iy + ih) <= (oy + oh + 4)

    def _border_support(self, binary_borders: np.ndarray, bbox: Tuple[int, int, int, int]) -> float:
        """Measure fraction of the 4 rectangle edges supported by dark border pixels."""
        x, y, w, h = bbox
        bh, bw = binary_borders.shape
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(bw - 1, x + w - 1), min(bh - 1, y + h - 1)
        if x2 <= x1 + 4 or y2 <= y1 + 4:
            return 0.0

        pad = 3
        top = binary_borders[max(0, y1 - pad):min(bh, y1 + pad + 1), x1:x2 + 1].max(axis=0) > 0
        bot = binary_borders[max(0, y2 - pad):min(bh, y2 + pad + 1), x1:x2 + 1].max(axis=0) > 0
        left = binary_borders[y1:y2 + 1, max(0, x1 - pad):min(bw, x1 + pad + 1)].max(axis=1) > 0
        right = binary_borders[y1:y2 + 1, max(0, x2 - pad):min(bw, x2 + pad + 1)].max(axis=1) > 0
        scores = [float(top.mean()), float(bot.mean()), float(left.mean()), float(right.mean())]
        return min(scores)

    def detect_active_cards(
        self,
        pil_image: Image.Image,
        page_num: int,
        deskew: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Deskew and detect bordered voter cards with OpenCV.
        Returns cards ordered left-to-right within rows, top-to-bottom across rows.
        """
        work_img = pil_image
        skew_angle = 0.0
        if deskew:
            work_img, skew_angle = self.deskew_image(pil_image)

        np_img = np.array(work_img.convert("RGB"))
        gray = cv2.cvtColor(np_img, cv2.COLOR_RGB2GRAY)
        page_h, page_w = gray.shape

        # Binary inverse for card borders, closing tiny 1-2px compression breaks
        _, binary = cv2.threshold(gray, self.bin_threshold, 255, cv2.THRESH_BINARY_INV)
        close_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, close_kernel, iterations=1)

        # Ignore top/bottom 2% header/footer margins only when searching? No, keep whole page
        # and rely on geometry + border support + ink density checks.
        contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

        min_w = int(page_w * self.min_card_width_ratio)
        max_w = int(page_w * self.max_card_width_ratio)
        min_h = int(page_h * self.min_card_height_ratio)
        max_h = int(page_h * self.max_card_height_ratio)

        candidates: List[Tuple[int, int, int, int]] = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if not (min_w <= w <= max_w and min_h <= h <= max_h):
                continue
            aspect = w / float(h)
            if not (self.min_aspect_ratio <= aspect <= self.max_aspect_ratio):
                continue

            # Must have rectangular border support on all 4 sides
            if self._border_support(binary, (x, y, w, h)) < self.min_border_support:
                continue

            # Check interior ink density (not an empty frame)
            m = max(4, int(min(w, h) * 0.04))
            interior = binary[y + m:y + h - m, x + m:x + w - m]
            if interior.size == 0:
                continue
            ink_density = float(cv2.countNonZero(interior)) / float(interior.size)
            if ink_density < self.min_ink_density:
                continue

            candidates.append((x, y, w, h))

        if not candidates:
            return []

        # Deduplicate double-detected inner/outer border contours (keep outermost)
        candidates.sort(key=lambda b: b[2] * b[3], reverse=True)
        deduped: List[Tuple[int, int, int, int]] = []
        for cand in candidates:
            if any(self._iou(cand, kept) > 0.75 or self._is_contained_in(cand, kept) for kept in deduped):
                continue
            deduped.append(cand)

        # Consistency check against median card dimensions on this page
        if len(deduped) >= 3:
            med_w = float(np.median([b[2] for b in deduped]))
            med_h = float(np.median([b[3] for b in deduped]))
            deduped = [
                b for b in deduped
                if abs(b[2] - med_w) <= 0.20 * med_w and abs(b[3] - med_h) <= 0.20 * med_h
            ]

        if not deduped:
            return []

        # Rebuild any missed grid positions that contain ink from neighbouring cards
        deduped, rebuilt_set = self._rebuild_missing_grid_slots(deduped, binary, page_w, page_h)

        # Order cards into rows (top-to-bottom), and within each row left-to-right
        med_h = float(np.median([b[3] for b in deduped]))
        row_tol = max(12.0, med_h * 0.45)

        deduped.sort(key=lambda b: (b[1] + b[3] / 2.0, b[0]))
        rows: List[List[Tuple[int, int, int, int]]] = []
        for box in deduped:
            yc = box[1] + box[3] / 2.0
            if not rows:
                rows.append([box])
            else:
                prev_yc = float(np.mean([b[1] + b[3] / 2.0 for b in rows[-1]]))
                if abs(yc - prev_yc) <= row_tol:
                    rows[-1].append(box)
                else:
                    rows.append([box])

        active_cards: List[Dict[str, Any]] = []
        card_seq = 0
        for r_idx, row_boxes in enumerate(rows):
            row_boxes.sort(key=lambda b: b[0])
            for c_idx, (x, y, w, h) in enumerate(row_boxes):
                card_seq += 1
                interior = binary[y + 4:y + h - 4, x + 4:x + w - 4]
                ink_density = float(cv2.countNonZero(interior)) / float(max(1, interior.size))
                active_cards.append({
                    "card_id": f"P{page_num:03d}_C{card_seq:02d}_R{r_idx:02d}_C{c_idx:02d}",
                    "card_index": card_seq,
                    "page_num": page_num,
                    "row_idx": r_idx,
                    "col_idx": c_idx,
                    "bbox": (int(x), int(y), int(w), int(h)),
                    "ink_density": round(ink_density, 4),
                    "skew_angle": skew_angle,
                    "rebuilt_from_neighbors": (x, y, w, h) in rebuilt_set,
                })

        return active_cards

    def _rebuild_missing_grid_slots(
        self,
        detected: List[Tuple[int, int, int, int]],
        binary: np.ndarray,
        page_w: int,
        page_h: int,
    ) -> Tuple[List[Tuple[int, int, int, int]], set]:
        """
        Infer column x-centers and row y-centers from detected cards.
        If a grid cell within the active grid range was missed by border detection
        but contains structured ink (>= min_ink_density), rebuild its bbox from neighbours.
        Skip truly empty positions.
        """
        if len(detected) < 2:
            return detected, set()

        med_w = int(round(float(np.median([b[2] for b in detected]))))
        med_h = int(round(float(np.median([b[3] for b in detected]))))

        # Cluster x positions into columns
        xs_sorted = sorted(b[0] for b in detected)
        col_clusters: List[List[int]] = []
        for x in xs_sorted:
            if not col_clusters or abs(x - float(np.mean(col_clusters[-1]))) > med_w * 0.45:
                col_clusters.append([x])
            else:
                col_clusters[-1].append(x)
        col_xs = [int(round(float(np.mean(cl)))) for cl in col_clusters]

        # Cluster y positions into rows
        ys_sorted = sorted(b[1] for b in detected)
        row_clusters: List[List[int]] = []
        for y in ys_sorted:
            if not row_clusters or abs(y - float(np.mean(row_clusters[-1]))) > med_h * 0.45:
                row_clusters.append([y])
            else:
                row_clusters[-1].append(y)
        row_ys = [int(round(float(np.mean(cl)))) for cl in row_clusters]

        rebuilt = set()
        augmented = list(detected)
        for ry in row_ys:
            for cx in col_xs:
                cand = (
                    max(0, cx),
                    max(0, ry),
                    min(med_w, page_w - max(0, cx)),
                    min(med_h, page_h - max(0, ry)),
                )
                if cand[2] < int(med_w * 0.7) or cand[3] < int(med_h * 0.7):
                    continue
                if any(self._iou(cand, existing) > 0.35 for existing in augmented):
                    continue
                # Check interior ink density (ignoring outer 10px border margin)
                mx = max(8, int(cand[2] * 0.04))
                my = max(8, int(cand[3] * 0.06))
                interior = binary[cand[1] + my:cand[1] + cand[3] - my, cand[0] + mx:cand[0] + cand[2] - mx]
                if interior.size == 0:
                    continue
                ink_density = float(cv2.countNonZero(interior)) / float(interior.size)
                if ink_density >= self.min_ink_density:
                    augmented.append(cand)
                    rebuilt.add(cand)

        return augmented, rebuilt

    def draw_debug_boxes(
        self,
        pil_image: Image.Image,
        cards: List[Dict[str, Any]],
        output_path: Optional[Path] = None,
        page_label: str = "",
    ) -> Image.Image:
        """Draw numbered card bounding boxes (and optional header banner) for Step 1 inspection."""
        canvas = np.array(pil_image.convert("RGB"))
        h, w = canvas.shape[:2]

        for card in cards:
            x, y, cw, ch = card["bbox"]
            idx = card.get("card_index", 0)
            cv2.rectangle(canvas, (x, y), (x + cw, y + ch), (0, 175, 0), 3)
            label = f"#{idx} R{card['row_idx']+1}C{card['col_idx']+1}"
            cv2.rectangle(canvas, (x, max(0, y - 28)), (x + 165, y), (0, 140, 0), -1)
            cv2.putText(
                canvas,
                label,
                (x + 6, max(18, y - 7)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

        if page_label:
            cv2.rectangle(canvas, (0, 0), (w, 46), (25, 45, 95), -1)
            cv2.putText(
                canvas,
                page_label,
                (20, 32),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.9,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

        out_img = Image.fromarray(canvas)
        if output_path is not None:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            out_img.save(str(output_path))
        return out_img
