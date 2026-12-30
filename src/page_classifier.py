"""Page Classifier: Image + OCR classification with strict logging (no silent skips)."""

from typing import Optional, Tuple
import pytesseract
from PIL import Image

from src.config import TESSERACT_CMD
from src.layout_detector import LayoutDetector
from src.models import PageType

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class PageClassificationError(RuntimeError):
    """Raised when a PDF page cannot be positively classified."""


class PageClassifier:
    """
    Classifies electoral roll pages using OCR on the rendered 300 DPI image
    and OpenCV card-border detection. Never guesses by page number and never
    silently skips unclassifiable pages.
    """

    def __init__(self, layout_detector: Optional[LayoutDetector] = None):
        self.layout_detector = layout_detector or LayoutDetector()

    def _ocr_crop(self, image: Image.Image, psm: int = 6) -> str:
        try:
            return pytesseract.image_to_string(image, lang="eng", config=f"--psm {psm}").strip()
        except Exception:
            return ""

    def classify_with_evidence(
        self,
        page_num: int,
        page_image: Image.Image,
        detected_cards_count: Optional[int] = None,
    ) -> Tuple[PageType, str]:
        """
        Classify a rendered page image and return (PageType, evidence_string).
        Returns (PageType.UNKNOWN, reason) when positive evidence is missing.
        """
        w, h = page_image.size
        # Top 10% banner contains Constituency, Part No, and Section/Supplement/Summary/Map header
        header_crop = page_image.crop((0, 0, w, int(h * 0.10)))
        header_text = self._ocr_crop(header_crop, psm=6)
        hdr_upper = header_text.upper()

        # Fast-path header checks (avoids extra OCR on voter grid pages)
        if "SUMMARY OF ELECTORS" in hdr_upper or "SUMMARY OF ROLL" in hdr_upper:
            return PageType.SUMMARY, "Header matched SUMMARY OF ELECTORS/ROLL"

        if "LIST OF ADDITIONS" in hdr_upper or "ADDITIONS LIST" in hdr_upper:
            return PageType.ADDITIONS, "Header matched LIST OF ADDITIONS"

        if "LIST OF DELETIONS" in hdr_upper or "DELETIONS LIST" in hdr_upper:
            return PageType.DELETIONS, "Header matched LIST OF DELETIONS"

        if "LIST OF CORRECTIONS" in hdr_upper or "LIST OF MODIFICATIONS" in hdr_upper:
            return PageType.CORRECTIONS, "Header matched LIST OF CORRECTIONS/MODIFICATIONS"

        if any(kw in hdr_upper for kw in ("NAZRI NAKSHA", "GOOGLE MAP", "KEY MAP", "POLLING STATION BUILDING")):
            return PageType.MAPS_PHOTOS, "Header matched map/photo labels"

        cards_count = detected_cards_count
        if cards_count is None:
            cards_count = len(self.layout_detector.detect_active_cards(page_image, page_num))

        # Fast-path voter grid ONLY when Section header is explicitly present (Cover/Summary never say Section No)
        if cards_count > 0 and ("SECTION NO" in hdr_upper or "SECTION" in hdr_upper):
            return PageType.VOTER_GRID, f"Header matched Section & OpenCV found {cards_count} card(s)"

        # Deeper check on top half for Cover, Summary, Map, or Supplement pages
        top_half_text = self._ocr_crop(page_image.crop((0, 0, w, int(h * 0.55))), psm=6).upper()

        # Check SUMMARY before COVER (both mention Electoral Roll / Roll Identification)
        if (
            "SUMMARY OF ELECTORS" in top_half_text
            or "SUMMARY OF ROLL" in top_half_text
            or ("MOTHER ROLL" in top_half_text and "NUMBER OF ELECTORS" in top_half_text)
            or ("NET ELECTOR" in top_half_text and "ROLL TYPE" in top_half_text)
        ):
            return PageType.SUMMARY, "Top half matched SUMMARY OF ELECTORS"

        if "LIST OF ADDITIONS" in top_half_text:
            return PageType.ADDITIONS, "Top half matched LIST OF ADDITIONS"

        if "LIST OF DELETIONS" in top_half_text:
            return PageType.DELETIONS, "Top half matched LIST OF DELETIONS"

        if "LIST OF CORRECTIONS" in top_half_text or "LIST OF MODIFICATIONS" in top_half_text:
            return PageType.CORRECTIONS, "Top half matched LIST OF CORRECTIONS/MODIFICATIONS"

        if any(kw in top_half_text for kw in ("NAZRI NAKSHA", "GOOGLE MAP VIEW", "POLLING STATION BUILDING", "POLLING STATION FRONT VIEW", "CAD VIEW", "KEY MAP VIEW")):
            return PageType.MAPS_PHOTOS, "Top half matched map/photo labels"

        if "ELECTORAL ROLL" in top_half_text and any(
            kw in top_half_text for kw in ("DETAILS OF REVISION", "POLLING STATION", "NO. NAME AND RESERVATION", "MAIN TOWN OR VILLAGE")
        ):
            return PageType.COVER, "Top half matched COVER roll details"

        if cards_count >= 1:
            return PageType.VOTER_GRID, f"OpenCV detected {cards_count} bordered voter card(s)"

        return PageType.UNKNOWN, f"No matching page keywords or voter cards (header={header_text[:80]!r})"

    def classify(
        self,
        page_num: int,
        page_image: Optional[Image.Image] = None,
        extracted_text: str = "",
    ) -> PageType:
        """Classify a page; raises PageClassificationError if page cannot be classified."""
        if page_image is None:
            norm = (extracted_text or "").upper()
            if "SUMMARY OF ELECTORS" in norm:
                return PageType.SUMMARY
            if "LIST OF ADDITIONS" in norm:
                return PageType.ADDITIONS
            if "LIST OF DELETIONS" in norm:
                return PageType.DELETIONS
            if "LIST OF CORRECTIONS" in norm:
                return PageType.CORRECTIONS
            if "NAZRI NAKSHA" in norm or "GOOGLE MAP" in norm:
                return PageType.MAPS_PHOTOS
            if "ELECTORAL ROLL" in norm and "NUMBER OF ELECTORS" in norm:
                return PageType.COVER
            raise PageClassificationError(f"Page {page_num}: cannot classify without image or recognizable text")

        page_type, evidence = self.classify_with_evidence(page_num, page_image)
        if page_type == PageType.UNKNOWN:
            raise PageClassificationError(f"Page {page_num} could not be classified: {evidence}")
        return page_type

    def should_extract_voters(self, page_type: PageType) -> bool:
        """Return True if this page type contains voter cards."""
        return page_type in (PageType.VOTER_GRID, PageType.ADDITIONS, PageType.DELETIONS, PageType.CORRECTIONS)
