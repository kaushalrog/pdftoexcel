"""Integration tests for page classification error handling and OpenCV card ordering."""

import unittest
import cv2
import numpy as np
from PIL import Image

from src.layout_detector import LayoutDetector
from src.page_classifier import PageClassificationError, PageClassifier


class TestPipelineIntegration(unittest.TestCase):

    def test_unclassifiable_page_raises_error_not_skip(self):
        classifier = PageClassifier()
        blank = Image.new("RGB", (2480, 3508), color=(255, 255, 255))
        with self.assertRaises(PageClassificationError):
            classifier.classify(1, blank)

    def test_opencv_card_detection_not_hardcoded_and_left_to_right_top_to_bottom(self):
        # Build synthetic 2-column x 2-row page (NOT 3x10!) to verify dynamic OpenCV detection
        canvas = np.full((3508, 2480, 3), 255, dtype=np.uint8)
        coords = [
            (100, 300, 900, 320),   # Row 1 Col 1 (wider than 3-col)
            (1100, 300, 900, 320),  # Row 1 Col 2
            (100, 700, 900, 320),   # Row 2 Col 1
            (1100, 700, 900, 320),  # Row 2 Col 2
        ]
        for x, y, w, h in coords:
            cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 0, 0), 4)
            cv2.putText(canvas, "Name : VOTER TEST ONE", (x + 30, y + 100), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 3)
            cv2.putText(canvas, "Fathers Name: FATHER TEST", (x + 30, y + 170), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 3)
            cv2.putText(canvas, "House Number : 1-2 Age : 30", (x + 30, y + 240), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 3)

        detector = LayoutDetector()
        cards = detector.detect_active_cards(Image.fromarray(canvas), page_num=3, deskew=False)
        self.assertEqual(len(cards), 4)
        self.assertEqual([(c["row_idx"], c["col_idx"]) for c in cards], [(0, 0), (0, 1), (1, 0), (1, 1)])


if __name__ == "__main__":
    unittest.main()
