"""PDF Processor: Rasterizes PDF pages at controlled DPI via PyMuPDF."""

import io
from pathlib import Path
from typing import Dict, Tuple, Union
from PIL import Image
import pymupdf  # PyMuPDF


class PDFProcessor:
    """Renders pages from Electoral Roll PDFs to RGB images via PyMuPDF."""

    # Standard A4 physical width in inches (8.2677 in)
    A4_WIDTH_INCHES = 8.2677

    def __init__(self, pdf_path: Union[str, Path]):
        self.pdf_path = Path(pdf_path)
        if not self.pdf_path.exists():
            raise FileNotFoundError(f"PDF file not found: {self.pdf_path}")
        self.doc = pymupdf.open(str(self.pdf_path))
        self.total_pages = len(self.doc)

    def __len__(self) -> int:
        return self.total_pages

    def close(self):
        """Close the PDF document handle."""
        if hasattr(self, "doc") and self.doc:
            self.doc.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def render_page(self, page_index: int, dpi: int = 300) -> Tuple[Image.Image, Dict[str, Union[int, float, str]]]:
        """
        Rasterize a PDF page (0-indexed) at the requested DPI (300 or 400).

        Note: Many ECI PDFs embed a ~240 DPI scan with 1 px = 1 pt metadata
        (e.g. page.rect = 1983x2806 pts instead of standard A4 595x842 pts).
        To avoid blowing up a 1983x2806 page to 8262x11692 px, when page width
        exceeds 1200 pts we treat the page's physical width as A4 (8.27 in)
        so dpi=300 renders ~2480x3508 px and dpi=400 renders ~3307x4677 px.
        """
        if page_index < 0 or page_index >= self.total_pages:
            raise IndexError(f"Page index {page_index} out of range (0..{self.total_pages - 1})")

        page = self.doc[page_index]
        rect = page.rect

        if rect.width > 1200:
            target_width_px = self.A4_WIDTH_INCHES * dpi
            zoom = target_width_px / rect.width
        else:
            zoom = dpi / 72.0

        matrix = pymupdf.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=False)
        pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

        meta: Dict[str, Union[int, float, str]] = {
            "page_num": page_index + 1,
            "extraction_method": "rendered_pixmap",
            "requested_dpi": dpi,
            "zoom": round(zoom, 4),
            "rect_width_pt": round(rect.width, 1),
            "rect_height_pt": round(rect.height, 1),
            "width": pil_img.width,
            "height": pil_img.height,
        }
        return pil_img, meta

    def get_native_page_image(self, page_index: int) -> Tuple[Image.Image, Dict[str, Union[int, float, str]]]:
        """Compatibility wrapper: always rasterize at 300 DPI (never rely on embedded text)."""
        return self.render_page(page_index, dpi=300)

    def get_page_text(self, page_index: int) -> str:
        """Deprecated for extraction: embedded PDF text can be corrupted; returns empty by policy."""
        return ""
