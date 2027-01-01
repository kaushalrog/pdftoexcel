"""OCR primitives for the single-run engine.

* `stack_tesseract`: many small crops are stacked into ONE tall image and read with ONE Tesseract
  call (Tesseract's per-call process start-up, ~0.2-0.4 s on Windows, dominated the old runtime).
  Words are mapped back to their crop by vertical slot.
* `RapidRec`: RapidOCR recognition-only (no text detection) on pre-cropped lines, batched.
* `split_words`: image-based word segmentation from ink gaps, so a second read gets its word
  spacing from the pixels rather than from a model that tends to drop spaces.
"""

import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import pytesseract
from PIL import Image

from src.config import TESSERACT_CMD

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

Word = Tuple[float, float, float, float, str, float]  # x0, y0, x1, y1 (crop coords), text, conf


def clean_bg(gray: np.ndarray, cut: int = 222) -> np.ndarray:
    out = gray.copy()
    out[out > cut] = 255
    return out


def upscale(gray: np.ndarray, factor: float) -> np.ndarray:
    if factor == 1.0:
        return gray
    return cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)


def pad(gray: np.ndarray, px: int = 4) -> np.ndarray:
    return cv2.copyMakeBorder(gray, px, px, px, px, cv2.BORDER_CONSTANT, value=255)


def gamma(gray: np.ndarray, g: float = 2.0) -> np.ndarray:
    """Darken faint strokes without thresholding (keeps glyph shape; unlike Otsu it never fills counters)."""
    return (255.0 * (gray.astype(np.float32) / 255.0) ** g).astype(np.uint8)


def binarize(gray: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    _, th = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return th


def stack_tesseract(
    crops: Sequence[np.ndarray],
    scale: float = 3.0,
    psm: int = 6,
    whitelist: Optional[str] = None,
    gap: int = 36,
    margin: int = 24,
) -> List[List[Dict]]:
    """
    OCR many grayscale crops with a single Tesseract call.

    Returns, per crop, a list of lines; each line is {"text", "words": [Word...], "conf"} with word
    boxes in the ORIGINAL crop's pixel coordinates.
    """
    if not crops:
        return []
    ups = [clean_bg(upscale(c, scale)) for c in crops]
    width = max(u.shape[1] for u in ups) + 2 * margin
    height = sum(u.shape[0] + gap for u in ups) + gap
    canvas = np.full((height, width), 255, dtype=np.uint8)
    slots: List[Tuple[int, int]] = []
    y = gap
    for u in ups:
        canvas[y:y + u.shape[0], margin:margin + u.shape[1]] = u
        slots.append((y, y + u.shape[0]))
        y += u.shape[0] + gap

    cfg = f"--psm {psm} -c tessedit_do_invert=0"
    if whitelist:
        cfg += f" -c tessedit_char_whitelist={whitelist}"
    data = pytesseract.image_to_data(Image.fromarray(canvas), lang="eng", config=cfg, output_type=pytesseract.Output.DICT)

    starts = np.array([s for s, _ in slots])
    per_slot: List[Dict[Tuple[int, int, int], List[Word]]] = [dict() for _ in crops]
    for i, raw in enumerate(data["text"]):
        txt = (raw or "").strip()
        if not txt:
            continue
        top, hgt = int(data["top"][i]), int(data["height"][i])
        yc = top + hgt / 2.0
        k = int(np.searchsorted(starts, yc, side="right")) - 1
        if k < 0:
            k = 0
        s0, s1 = slots[k]
        if yc > s1 + gap / 2.0 and k + 1 < len(slots):
            k += 1
            s0, s1 = slots[k]
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        left = int(data["left"][i])
        wdt = int(data["width"][i])
        word: Word = (
            (left - margin) / scale,
            (top - s0) / scale,
            (left + wdt - margin) / scale,
            (top + hgt - s0) / scale,
            txt,
            conf,
        )
        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        per_slot[k].setdefault(key, []).append(word)

    out: List[List[Dict]] = []
    for groups in per_slot:
        lines = []
        for words in groups.values():
            words.sort(key=lambda w: w[0])
            confs = [w[5] for w in words if w[5] >= 0]
            lines.append({
                "text": " ".join(w[4] for w in words),
                "words": words,
                "conf": (sum(confs) / len(confs)) if confs else 0.0,
                "y0": min(w[1] for w in words),
                "y1": max(w[3] for w in words),
            })
        # Merge lines Tesseract split into separate blocks but which sit on the same visual row
        lines.sort(key=lambda ln: (ln["y0"] + ln["y1"]) / 2.0)
        merged: List[Dict] = []
        for ln in lines:
            if merged:
                prev = merged[-1]
                pc = (prev["y0"] + prev["y1"]) / 2.0
                lc = (ln["y0"] + ln["y1"]) / 2.0
                if abs(pc - lc) < max(3.0, 0.45 * (prev["y1"] - prev["y0"])):
                    words = sorted(prev["words"] + ln["words"], key=lambda w: w[0])
                    confs = [w[5] for w in words if w[5] >= 0]
                    merged[-1] = {
                        "text": " ".join(w[4] for w in words), "words": words,
                        "conf": (sum(confs) / len(confs)) if confs else 0.0,
                        "y0": min(prev["y0"], ln["y0"]), "y1": max(prev["y1"], ln["y1"]),
                    }
                    continue
            merged.append(ln)
        out.append(merged)
    return out


def slot_text(lines: List[Dict]) -> Tuple[str, float]:
    """Join all words of a single-line slot (serial / EPIC) into one string."""
    words = [w for ln in lines for w in ln["words"]]
    if not words:
        return "", 0.0
    words.sort(key=lambda w: w[0])
    confs = [w[5] for w in words if w[5] >= 0]
    return "".join(w[4] for w in words), (min(confs) if confs else 0.0)


class RapidRec:
    """RapidOCR PP-OCRv4 recognition-only wrapper (loaded once per worker process)."""

    def __init__(self):
        # Load ONLY the recognition model (no text detector / angle classifier sessions): less RAM per worker.
        from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer
        from rapidocr_onnxruntime.main import DEFAULT_CFG_PATH
        from rapidocr_onnxruntime.utils import read_yaml, update_model_path

        cfg = update_model_path(read_yaml(DEFAULT_CFG_PATH))["Rec"]
        threads = int(os.getenv("RAPID_THREADS", "1"))
        cfg["intra_op_num_threads"] = threads
        cfg["inter_op_num_threads"] = 1
        self._rec = TextRecognizer(cfg)
        # Keep PP-OCR's default 48x320 input. Shrinking the minimum width (tried: 48/96/160) is ~2x faster
        # on short crops but the model then drops a trailing thin "I" ("TESTI" -> "JYOT", "DILLI" -> "DILL").
        self.calls = 0
        self.images = 0

    def rec(self, crops: Sequence[np.ndarray], xstretch: float = 1.3) -> List[Tuple[str, float]]:
        """
        Recognise each (grayscale) crop as a single text line. Returns (text, conf 0-100).

        `xstretch` widens the crop before recognition. PP-OCR is a CTC model: when characters are packed
        densely it collapses doubled characters ("ABC1233550" -> "ABC123350"). On Booth 23 Voter IDs,
        agreement with Tesseract went 17/30 (x1.0) -> 28/30 (x1.6); words are best at x1.0-1.3
        (x1.6 drops a trailing thin "I").
        """
        if not crops:
            return []
        imgs = []
        for c in crops:
            if xstretch != 1.0:
                c = cv2.resize(c, None, fx=xstretch, fy=1.0, interpolation=cv2.INTER_CUBIC)
            h = c.shape[0]
            padded = cv2.copyMakeBorder(c, max(3, h // 4), max(3, h // 4), max(6, h // 2), max(6, h // 2),
                                        cv2.BORDER_CONSTANT, value=255)
            imgs.append(cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR))
        res, _ = self._rec(imgs)
        self.calls += 1
        self.images += len(imgs)
        return [(str(t or "").strip(), round(float(c or 0.0) * 100.0, 1)) for t, c in res]


def ink_columns(gray: np.ndarray, thr: int = 160) -> np.ndarray:
    return (gray < thr).sum(axis=0)


# Measured on Booth 23 at threshold 190 (native ~150 DPI): letter gaps are 1-2 px (3 px in ~6% of
# cases, e.g. round a "T" stem), word spaces are 4-6 px (3 px in ~13% of cases, e.g. "A V").
WORD_GAP_THR = 190
WORD_GAP_MIN = 3        # split candidates
WORD_GAP_SURE = 4       # a gap this wide is a space even if Tesseract ran the words together

# All pixel sizes above (and the dot / colon / bar sizes below) were measured on Booth 23, whose cards are
# ~385 px wide at the scan's native ~150 DPI. Other rolls are scanned at other resolutions (e.g. 1983 px
# pages, ~240 DPI), so every pixel size is multiplied by SCALE = (median card width on the page) / 385,
# set once per page by the card reader (each worker process reads one page at a time).
REF_CARD_WIDTH = 385.0
SCALE = 1.0


def set_scale(card_width_px: float):
    global SCALE
    SCALE = max(0.5, min(4.0, float(card_width_px) / REF_CARD_WIDTH)) if card_width_px else 1.0


def px(v: float) -> int:
    """A Booth 23-calibrated pixel size at the current page's resolution."""
    return max(1, int(round(v * SCALE)))


def sure_gap() -> int:
    return px(WORD_GAP_SURE)


def split_words(gray: np.ndarray, min_gap: Optional[int] = None, thr: int = WORD_GAP_THR) -> List[Tuple[int, int]]:
    """
    Split a single text line into word x-ranges using blank-column gaps of >= `min_gap` px.
    At native ~150 DPI the inter-letter gap is 0-2 px and a word space is 3-6 px.

    Dots are handled separately: a small baseline blob ("." or ",") always belongs to the glyph before it
    ("E." / "PI."), so the gap that decides a space is the one AFTER the dot ("E.TESTI" vs "I. SAMPLERI").
    """
    if min_gap is None:
        min_gap = px(WORD_GAP_MIN)
    inv = (gray < thr).astype(np.uint8)
    if not inv.any():
        return []
    n, labels, stats, cents = cv2.connectedComponentsWithStats(inv, connectivity=8)
    dw, dh, da = px(4), px(5), 16 * SCALE * SCALE
    big = [k for k in range(1, n) if not (stats[k][2] <= dw and stats[k][3] <= dh and stats[k][4] <= da)]
    if big:
        top = min(stats[k][1] for k in big)
        bot = max(stats[k][1] + stats[k][3] for k in big)
    else:
        top, bot = 0, gray.shape[0]
    mid = (top + bot) / 2.0
    dots = [k for k in range(1, n) if k not in big and cents[k][1] >= mid]
    body = inv.copy()
    for k in range(1, n):
        if k not in big:
            body[labels == k] = 0
    cols = body.sum(axis=0) > 0
    runs: List[Tuple[int, int]] = []
    start = None
    for x, on in enumerate(cols):
        if on and start is None:
            start = x
        elif not on and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, len(cols)))
    if not runs:
        return []
    words = [list(runs[0])]
    for s_, e in runs[1:]:
        if s_ - words[-1][1] >= min_gap:
            words.append([s_, e])
        else:
            words[-1][1] = e
    words = [w for w in words if (gray[:, w[0]:w[1]] < min(thr, 190)).sum() >= 3]
    words.sort()
    predot = [0] * len(words)
    for k in dots:
        dx0 = int(stats[k][0])
        dx1 = dx0 + int(stats[k][2])
        # only a blob sitting in the GAP between two words is a trailing dot; blobs inside a word stay there
        if any(w[0] - 1 <= dx0 and dx1 <= w[1] + 1 for w in words):
            continue
        left = [i for i, w in enumerate(words) if w[1] <= dx0 + 1]
        if not left:
            continue
        i = max(left, key=lambda j: words[j][1])
        nxt = words[i + 1][0] if i + 1 < len(words) else None
        if nxt is not None and dx1 > nxt:
            continue
        # The dot is read as part of the word before it (RapidOCR reads "R." / "P." well but not a leading
        # ".TESTMURTI"); the gap between that word's last letter and the dot is remembered, because "R .TESTMURTI"
        # (5 px before the dot, 1 px after) differs from "P.SAMPLAIAH" (2 px before, 1 px after).
        predot[i] = max(0, dx0 - words[i][1])
        words[i][1] = max(words[i][1], dx1)
    LAST_PREDOT[:] = predot
    return [(s_, e) for s_, e in words]


LAST_PREDOT: List[int] = []  # gap before the trailing dot of each word of the last split_words() call


def stroke_glyph(word: np.ndarray, thr: int = 190) -> Tuple[bool, bool, bool]:
    """
    Geometry of a word crop: (whole word is one bare vertical stroke, ends with a dot, last glyph is a bare
    vertical stroke). In this sans font I / l / 1 are a plain bar that RapidOCR sometimes drops or turns
    into a CJK character; the geometry tells us a bar is there (which letter it is still comes from OCR).
    """
    inv = (word < thr).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(inv, connectivity=8)
    comps = [tuple(stats[k]) + (cents[k][1],) for k in range(1, n) if stats[k][4] >= 2]
    if not comps:
        return False, False, False
    hmax = max(c[3] for c in comps)
    bodies = [c for c in comps if c[3] >= 0.6 * hmax]
    small = [c for c in comps if c[3] < 0.6 * hmax and c[2] <= px(3) and c[3] <= px(5)]
    is_bar = lambda c: c[2] <= px(3) and c[3] >= 0.75 * hmax and c[3] >= px(6)
    whole = len(bodies) == 1 and is_bar(bodies[0])
    last = max(bodies, key=lambda c: c[0]) if bodies else None
    dot_end = bool(small) and last is not None and max(c[0] for c in small) > last[0] + last[2] - 1
    last_bar = last is not None and is_bar(last) and len(bodies) > 1
    return whole, dot_end, last_bar


def dot_flags(word: np.ndarray, thr: int = 190) -> Tuple[bool, bool]:
    """(word crop starts with a baseline dot, word crop ends with one) -- a "." the reads must contain."""
    inv = (word < thr).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(inv, connectivity=8)
    comps = [(stats[k], cents[k]) for k in range(1, n) if stats[k][4] >= 2]
    if not comps:
        return False, False
    hmax = max(st[3] for st, _ in comps)
    bodies = [st for st, _ in comps if st[3] >= 0.6 * hmax]
    if not bodies:
        return False, False
    top = min(st[1] for st in bodies)
    bot = max(st[1] + st[3] for st in bodies)
    dots = [(st, ce) for st, ce in comps
            if st[3] < 0.6 * hmax and st[2] <= px(4) and st[3] <= px(4) and ce[1] >= top + 0.55 * (bot - top)]
    first = min(st[0] for st in bodies)
    last = max(st[0] + st[2] for st in bodies)
    start = any(st[0] + st[2] <= first + 1 for st, _ in dots)
    end = any(st[0] >= last - 1 for st, _ in dots)
    return start, end


def glyph_count(word: np.ndarray, thr: int = 190) -> int:
    """Number of letter-sized connected components in a word crop (dots and specks not counted)."""
    inv = (word < thr).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=8)
    comps = [stats[k] for k in range(1, n) if stats[k][4] >= 2]
    if not comps:
        return 0
    hmax = max(c[3] for c in comps)
    return sum(1 for c in comps if c[3] >= 0.6 * hmax)


def find_colons(band: np.ndarray, thr: int = 190) -> List[Tuple[int, int]]:
    """
    Locate ':' glyphs in a text-line band: two small blobs stacked vertically. Used to start a value crop
    right after the label's colon even when OCR misread or fused it ("Name:E", "Name! CHENG...").
    """
    inv = (band < thr).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(inv, connectivity=8)
    small = []
    for k in range(1, n):
        x, y, w, h, area = stats[k]
        if w <= px(4) and h <= px(4) and 2 <= area <= 14 * SCALE * SCALE:
            small.append((cents[k][0], cents[k][1], x, x + w))
    small.sort()
    out = []
    used = set()
    for a in range(len(small)):
        if a in used:
            continue
        for b in range(a + 1, len(small)):
            if small[b][0] - small[a][0] > 2.5 * SCALE:
                break
            dy = abs(small[b][1] - small[a][1])
            if 2.5 * SCALE <= dy <= max(7.0 * SCALE, band.shape[0] * 0.6):
                out.append((int(min(small[a][2], small[b][2])), int(max(small[a][3], small[b][3]))))
                used.update((a, b))
                break
    return sorted(out)


def word_gaps(words: List[Tuple[int, int]]) -> List[int]:
    return [b[0] - a[1] for a, b in zip(words, words[1:])]


def ink_bbox(gray: np.ndarray, thr: int = 160) -> Optional[Tuple[int, int, int, int]]:
    ys, xs = np.where(gray < thr)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


_SPACE_RE = re.compile(r"\s+")


def norm_spaces(s: str) -> str:
    return _SPACE_RE.sub(" ", s or "").strip()
