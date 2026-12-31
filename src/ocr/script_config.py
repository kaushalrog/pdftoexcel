"""Script-aware OCR language configuration & structured character/line OCR evidence models (Milestone 4)."""

import subprocess
from typing import Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from src.config import TESSERACT_CMD

SCRIPT_TO_TESSERACT: Dict[str, str] = {
    "Latin": "eng",
    "Devanagari": "hin+eng",
    "Telugu": "tel+eng",
    "Tamil": "tam+eng",
    "Kannada": "kan+eng",
    "Malayalam": "mal+eng",
    "Bengali": "ben+eng",
    "Gujarati": "guj+eng",
    "Gurmukhi": "pan+eng",
    "Oriya": "ori+eng",
}


class CharEvidence(BaseModel):
    char: str
    confidence: Optional[float] = None
    bbox: Optional[Tuple[int, int, int, int]] = None


class LineEvidence(BaseModel):
    text: str
    confidence: float = 0.0
    bbox: Optional[Tuple[int, int, int, int]] = None
    chars: List[CharEvidence] = Field(default_factory=list)


class ZoneOCRResult(BaseModel):
    engine: str
    variant: str = "raw"
    language: str = "eng"
    raw_text: str = ""
    mean_confidence: float = 0.0
    lines: List[LineEvidence] = Field(default_factory=list)
    elapsed_ms: float = 0.0


def get_installed_tesseract_langs() -> List[str]:
    cmd = TESSERACT_CMD or "tesseract"
    try:
        cp = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=5)
        lines = (cp.stdout or "").splitlines() + (cp.stderr or "").splitlines()
        langs = []
        for ln in lines:
            t = ln.strip()
            if not t or "list of available" in t.lower() or "\\" in t or "/" in t:
                continue
            langs.append(t)
        return sorted(set(langs))
    except Exception:
        return ["eng"]


def resolve_tesseract_lang(script: str, installed_langs: Optional[List[str]] = None) -> Tuple[str, bool, str]:
    """
    Resolve `<script>+eng` for Tesseract. Never silently ignore missing script traineddata:
    returns (lang_arg, exact_script_available, note).
    """
    installed = set(installed_langs if installed_langs is not None else get_installed_tesseract_langs())
    desired = SCRIPT_TO_TESSERACT.get(script, "eng")
    parts = [p for p in desired.split("+") if p]
    available_parts = [p for p in parts if p in installed]
    missing_parts = [p for p in parts if p not in installed]
    if not available_parts:
        available_parts = ["eng"] if "eng" in installed else []
    lang_arg = "+".join(available_parts) if available_parts else "eng"
    if missing_parts:
        return lang_arg, False, f"Missing local Tesseract traineddata for {missing_parts}; using '{lang_arg}'"
    return lang_arg, True, f"Resolved script '{script}' -> Tesseract '{lang_arg}'"
