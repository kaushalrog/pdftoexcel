"""Native page access: use each page's embedded scan at its own resolution (no re-rasterising)."""

from typing import Optional, Any, Dict, Tuple

import cv2
import numpy as np
import pymupdf

# Pages without a single full-page scan are rendered so the page is ~this many pixels wide.
FALLBACK_RENDER_WIDTH_PX = 1700
# Embedded scans narrower than this are too coarse to use directly; render instead.
MIN_NATIVE_WIDTH_PX = 900


def _pixmap_to_gray(pix: "pymupdf.Pixmap") -> np.ndarray:
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)  # drop alpha
    if pix.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 1:
        return arr[:, :, 0].copy()
    return cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)


def load_page_gray(doc: "pymupdf.Document", page_index: int) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Return the page as an 8-bit grayscale array.

    If the page is a single axis-aligned scan covering the page, the embedded image is decoded
    at its native size (no upscaling of the whole page; OCR upscales only small crops).
    Otherwise the page is rendered at ~FALLBACK_RENDER_WIDTH_PX wide.
    """
    page = doc[page_index]
    rect = page.rect
    meta: Dict[str, Any] = {"page": page_index + 1, "source": "render"}
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:
        infos = []
    if len(infos) == 1 and infos[0].get("xref"):
        info = infos[0]
        bx0, by0, bx1, by1 = info["bbox"]
        cover = ((bx1 - bx0) * (by1 - by0)) / max(1.0, rect.width * rect.height)
        a, b, c, d, _, _ = info.get("transform", (1, 0, 0, 1, 0, 0))
        axis_aligned = abs(b) < 1e-6 and abs(c) < 1e-6 and a > 0 and d > 0
        if cover >= 0.95 and axis_aligned:
            try:
                pix = pymupdf.Pixmap(doc, info["xref"])
                if pix.width >= MIN_NATIVE_WIDTH_PX:
                    gray = _pixmap_to_gray(pix)
                    meta.update(source="embedded", width=gray.shape[1], height=gray.shape[0], xref=info["xref"])
                    return gray, meta
            except Exception as exc:  # fall through to rendering
                meta["embedded_error"] = str(exc)

    zoom = FALLBACK_RENDER_WIDTH_PX / max(1.0, rect.width)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    meta.update(width=gray.shape[1], height=gray.shape[0], zoom=round(zoom, 4))
    return gray, meta


def fast_skew_angle(gray: np.ndarray) -> float:
    """
    Estimate skew from long horizontal rules only (card borders), not from every text edge.
    The old full-page Hough at 0.1 deg over all Canny edges cost 1-3 s per page; isolating
    horizontal rules first makes it a few milliseconds.
    """
    h, w = gray.shape
    scale = min(1.0, 1000.0 / float(w))
    small = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    _, bw = cv2.threshold(small, 170, 255, cv2.THRESH_BINARY_INV)
    kern = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, small.shape[1] // 30), 1))
    horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, kern)
    lines = cv2.HoughLinesP(
        horiz, rho=1, theta=np.pi / 1800.0, threshold=60,
        minLineLength=max(60, int(small.shape[1] * 0.18)), maxLineGap=8,
    )
    if lines is None:
        return 0.0
    angles = []
    for x1, y1, x2, y2 in lines[:, 0, :]:
        if abs(x2 - x1) < 20:
            continue
        ang = float(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        if abs(ang) <= 8.0:
            angles.append(ang)
    if len(angles) < 3:
        return 0.0
    med = float(np.median(angles))
    return 0.0 if abs(med) < 0.12 else med


def deskew_gray(gray: np.ndarray, angle: Optional[float] = None) -> Tuple[np.ndarray, float]:
    """Level the page. `angle` re-applies a known skew (the agent rebuilds the exact page a worker read)."""
    if angle is None:
        angle = fast_skew_angle(gray)
    if angle == 0.0:
        return gray, 0.0
    h, w = gray.shape
    rot = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    out = cv2.warpAffine(gray, rot, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
    return out, round(angle, 3)
