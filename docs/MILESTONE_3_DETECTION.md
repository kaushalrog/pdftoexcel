# Milestone 3: Dynamic OpenCV & YOLO Fallback Card Detection

## Components Implemented
- **`CardDetectionOrchestrator` (`src/detection/card_detector.py`)**:
  - **Stage 1**: Dynamic profile-configured OpenCV border contour detection + IoU dedupe + missing-slot grid neighbor rebuild (`LayoutDetector`, no hardcoded 3x10 layout or page coordinates).
  - **Stage 2**: OpenCV morphological line-gap closing (`MORPH_CLOSE` + `MORPH_OPEN`) grid reconstruction fallback when faded/dashed borders break contour loops (`opencv_projection_grid`).
  - **Stage 3**: Optional local YOLO single-class `voter_card` fallback (`YOLOCardDetector` in `src/detection/yolo_detector.py`), supporting local `onnxruntime` (`models/yolo_voter_card.onnx`) or `ultralytics` (`models/yolo_voter_card.pt`), invoked only when OpenCV detection returns empty or disagrees with expected grid counts.
- **`ProfileZoneCropper` (`src/detection/zone_cropper.py`)**: Extracts Serial, EPIC, and Photo-excluded text blocks using `LayoutProfile.card_zones` hints (`photo_side="left"` or `"right"`).

## Verification Results
- **Automated Tests (`pytest -v`)**: **39 / 39 passed in `16.20s`**, verifying broken-border recovery (`12/12` dashed grid cards via `opencv_projection_grid`), selective YOLO fallback hook, and both right-side and left-side photo zone cropping.
- **Full-Roll Card Count Verification at 300 DPI across 4 Real PDFs (`2,000 / 2,000` cards)**:
  - `234 CHOWTURU.pdf` (12 grid/add pages): `263 / 263` (`ok=True`)
  - `143 Mandal Parishad Primary School, Nishankadurgam.pdf` (10 grid/add pages): `248 / 248` (`ok=True`)
  - `100 KARVETINAGARAM 7.pdf` (26 grid/add pages): `703 / 703` (`ok=True`)
  - `Booth 23 KAVURUVARIPALLE.pdf` (31 grid/add pages): `786 / 786` (`ok=True`)
