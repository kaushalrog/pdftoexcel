"""YOLO Fallback Detector & ONNX Interface for single-class 'voter_card' detection (Milestone 3)."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import cv2
import numpy as np
from PIL import Image

from src.config import BASE_DIR


class YOLOCardDetector:
    """
    Loads a local YOLO voter_card detector (ONNX Runtime preferred, or Ultralytics .pt fallback).
    Triggered ONLY when OpenCV grid/projection detection fails or counts disagree.
    Gracefully reports unavailable if no trained weights have been deployed yet.
    """

    def __init__(
        self,
        onnx_path: Optional[Path] = None,
        pt_path: Optional[Path] = None,
        conf_threshold: float = 0.35,
        iou_threshold: float = 0.45,
        input_size: int = 640,
    ):
        self.onnx_path = Path(onnx_path or (BASE_DIR / "models" / "yolo_voter_card.onnx"))
        self.pt_path = Path(pt_path or (BASE_DIR / "models" / "yolo_voter_card.pt"))
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.input_size = input_size
        self._ort_session = None
        self._pt_model = None
        self.backend = self._probe_backend()

    def _probe_backend(self) -> str:
        if self.onnx_path.exists():
            try:
                import onnxruntime as ort
                self._ort_session = ort.InferenceSession(
                    str(self.onnx_path),
                    providers=["CPUExecutionProvider"],
                )
                return "onnx"
            except Exception:
                self._ort_session = None
        if self.pt_path.exists():
            try:
                from ultralytics import YOLO
                self._pt_model = YOLO(str(self.pt_path))
                return "ultralytics"
            except Exception:
                self._pt_model = None
        return "none"

    @property
    def is_available(self) -> bool:
        return self.backend in ("onnx", "ultralytics")

    @staticmethod
    def _nms_boxes(boxes: List[Tuple[int, int, int, int]], scores: List[float], iou_thresh: float) -> List[int]:
        if not boxes:
            return []
        np_boxes = [[x, y, w, h] for (x, y, w, h) in boxes]
        idxs = cv2.dnn.NMSBoxes(np_boxes, scores, score_threshold=0.0, nms_threshold=iou_thresh)
        if len(idxs) == 0:
            return []
        return [int(i) for i in np.array(idxs).flatten().tolist()]

    def detect_cards(self, pil_image: Image.Image, page_num: int) -> List[Dict[str, Any]]:
        """Run YOLO single-class 'voter_card' inference and return sorted CardBoundingBox-style dicts."""
        if not self.is_available:
            return []

        w_orig, h_orig = pil_image.size
        raw_boxes: List[Tuple[int, int, int, int]] = []
        raw_scores: List[float] = []

        if self.backend == "onnx" and self._ort_session is not None:
            rgb = np.array(pil_image.convert("RGB"))
            resized = cv2.resize(rgb, (self.input_size, self.input_size))
            blob = resized.transpose(2, 0, 1).astype(np.float32) / 255.0
            blob = np.expand_dims(blob, axis=0)
            in_name = self._ort_session.get_inputs()[0].name
            outputs = self._ort_session.run(None, {in_name: blob})[0]
            preds = outputs[0]
            if preds.shape[0] < preds.shape[1]:
                preds = preds.T
            sx = w_orig / float(self.input_size)
            sy = h_orig / float(self.input_size)
            for row in preds:
                conf = float(np.max(row[4:])) if len(row) > 4 else 0.0
                if conf < self.conf_threshold:
                    continue
                cx, cy, bw, bh = float(row[0]) * sx, float(row[1]) * sy, float(row[2]) * sx, float(row[3]) * sy
                x1 = max(0, int(round(cx - bw / 2.0)))
                y1 = max(0, int(round(cy - bh / 2.0)))
                w = min(w_orig - x1, max(1, int(round(bw))))
                h = min(h_orig - y1, max(1, int(round(bh))))
                raw_boxes.append((x1, y1, w, h))
                raw_scores.append(conf)
        elif self.backend == "ultralytics" and self._pt_model is not None:
            res = self._pt_model.predict(source=pil_image, conf=self.conf_threshold, iou=self.iou_threshold, verbose=False)
            for r in res:
                for b in r.boxes:
                    xyxy = b.xyxy[0].tolist()
                    conf = float(b.conf[0])
                    x1, y1 = max(0, int(xyxy[0])), max(0, int(xyxy[1]))
                    w = max(1, int(xyxy[2] - x1))
                    h = max(1, int(xyxy[3] - y1))
                    raw_boxes.append((x1, y1, w, h))
                    raw_scores.append(conf)

        kept = self._nms_boxes(raw_boxes, raw_scores, self.iou_threshold)
        if not kept:
            return []

        boxes = [raw_boxes[i] for i in kept]
        scores = [raw_scores[i] for i in kept]
        med_h = float(np.median([b[3] for b in boxes]))
        row_tol = max(12.0, med_h * 0.45)

        paired = sorted(zip(boxes, scores), key=lambda item: (item[0][1] + item[0][3] / 2.0, item[0][0]))
        rows: List[List[Tuple[Tuple[int, int, int, int], float]]] = []
        for b, sc in paired:
            yc = b[1] + b[3] / 2.0
            if not rows or abs(yc - float(np.mean([x[0][1] + x[0][3] / 2.0 for x in rows[-1]]))) > row_tol:
                rows.append([(b, sc)])
            else:
                rows[-1].append((b, sc))

        out: List[Dict[str, Any]] = []
        seq = 0
        for r_idx, row_items in enumerate(rows):
            row_items.sort(key=lambda item: item[0][0])
            for c_idx, ((x, y, w, h), sc) in enumerate(row_items):
                seq += 1
                out.append({
                    "card_id": f"P{page_num:03d}_C{seq:02d}_R{r_idx:02d}_C{c_idx:02d}",
                    "card_index": seq,
                    "page_num": page_num,
                    "row_idx": r_idx,
                    "col_idx": c_idx,
                    "bbox": (x, y, w, h),
                    "confidence": round(sc, 4),
                    "detection_method": f"yolo_{self.backend}",
                    "rebuilt_from_neighbors": False,
                })
        return out
