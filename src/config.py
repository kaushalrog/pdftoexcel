"""Configuration and constants for the Electoral Roll Extraction Pipeline."""

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = BASE_DIR / "src"
CONFIG_DIR = BASE_DIR / "config"
OUTPUT_DIR = BASE_DIR / "output"
LABELS_CONFIG_PATH = CONFIG_DIR / "labels.json"


def detect_tesseract_path() -> Optional[str]:
    """Auto-detect Tesseract executable path on Windows and Linux/macOS."""
    env_path = os.getenv("TESSERACT_CMD")
    if env_path and os.path.exists(env_path):
        return env_path

    which_path = shutil.which("tesseract")
    if which_path:
        return which_path

    common_windows_paths = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    ]
    for path in common_windows_paths:
        if os.path.exists(path):
            return path
    return None


def load_labels_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load printed field labels, known genders, and roll marker definitions from JSON config."""
    path = Path(config_path) if config_path else LABELS_CONFIG_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


TESSERACT_CMD = detect_tesseract_path()
TESSERACT_LANG = "eng"
TESSERACT_PSM_BLOCK = 6
TESSERACT_PSM_LINE = 7
TESSERACT_PSM_SPARSE = 11

# Optional second OCR engine (only runs on flagged cards when explicitly enabled & installed)
ENABLE_PADDLE_OCR = os.getenv("ENABLE_PADDLE_OCR", "false").lower() in ("true", "1", "yes")

# Render DPI settings (override via env for low-RAM containers)
RENDER_DPI_PRIMARY = int(os.getenv("RENDER_DPI_PRIMARY", "300"))
RENDER_DPI_RETRY = int(os.getenv("RENDER_DPI_RETRY", "400"))

# OCR confidence review threshold (0-100 scale)
OCR_MIN_CONFIDENCE = float(os.getenv("OCR_MIN_CONFIDENCE", "65.0"))

# Image preprocessing constants
UPSCALE_FACTOR = 2
CLAHE_CLIP_LIMIT = 2.0
CLAHE_GRID_SIZE = (8, 8)
ISOLATION_MARGIN_PX = 3
GRID_COLUMNS = 3
MAX_GRID_ROWS = 10
MAX_CARDS_PER_PAGE = 30

# Deletion codes legend (standard ECI Form 20)
DELETION_CODE_LEGEND: Dict[str, str] = {
    "E": "Expired",
    "S": "Shifted/Change of Residence",
    "R": "Duplicate",
    "M": "Missing",
    "Q": "Disqualified",
}
