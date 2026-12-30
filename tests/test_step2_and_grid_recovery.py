"""Unit and integration tests for grid recovery, Step 2 re-verification, and updated API endpoints."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import openpyxl
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import server
from src.excel_exporter import ExcelExporter
from src.field_extractor import FieldExtractor
from src.layout_detector import LayoutDetector
from src.models import (
    ElectorStatus,
    GenderEnum,
    PageClassificationLog,
    PageType,
    RelationshipEnum,
    ValidationReport,
    VoterRecord,
)
from src.ocr_engine import OCREngine
from src.reverifier import Step2Reverifier
from src.status_detector import StatusDetector
from src.voter_card_detector import VoterCardDetector


class _DummyPDFProcessor:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def render_page(self, page_index: int, dpi: int = 400):
        # Match normalized A4 at 400 DPI (~3307x4677 or matching 300 -> 400 ratio)
        return Image.new("RGB", (3200, 4400), color="white"), dpi


class TestStep2AndGridRecovery(unittest.TestCase):
    def test_rebuild_missing_grid_slot_skips_empty_and_recovers_ink_slot(self):
        w, h = 2400, 3400
        img = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(img)

        # 3x3 grid of cards (valid aspect ratio ~2.2, width ~680px, height ~280px)
        col_xs = [120, 860, 1600]
        row_ys = [200, 520, 840]
        cw, ch = 680, 280

        for r_idx, ry in enumerate(row_ys):
            for c_idx, cx in enumerate(col_xs):
                if r_idx == 1 and c_idx == 1:
                    # Missed border card (no border lines), but has heavy interior ink/text blocks
                    for ty in range(ry + 50, ry + ch - 40, 28):
                        draw.rectangle([cx + 40, ty, cx + 420, ty + 14], fill="black")
                    continue
                if r_idx == 2 and c_idx == 2:
                    # Truly empty grid position (even without border or content) -> must be skipped
                    continue

                draw.rectangle([cx, ry, cx + cw, ry + ch], outline="black", width=4)
                for ty in range(ry + 50, ry + ch - 40, 30):
                    draw.rectangle([cx + 35, ty, cx + 380, ty + 12], fill="black")

        detector = LayoutDetector()
        cards = detector.detect_active_cards(img, page_num=3, deskew=False)

        # Should detect 7 bordered cards + 1 rebuilt occupied card (middle slot) = 8 cards (empty slot skipped)
        self.assertEqual(len(cards), 8)
        rebuilt_cards = [c for c in cards if c.get("rebuilt_from_neighbors")]
        self.assertEqual(len(rebuilt_cards), 1)
        rb_x, rb_y, rb_w, rb_h = rebuilt_cards[0]["bbox"]
        self.assertAlmostEqual(rb_x, 860, delta=25)
        self.assertAlmostEqual(rb_y, 520, delta=25)

    def test_step2_reverifier_agree_disagree_and_neighbor_serial_inference(self):
        exporter = ExcelExporter()
        reverifier = Step2Reverifier(
            ocr_engine=OCREngine(),
            field_extractor=FieldExtractor(),
            status_detector=StatusDetector(),
            layout_detector=LayoutDetector(),
            card_detector=VoterCardDetector(),
            max_workers=1,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            voters_xlsx = tmp_dir / "voters.xlsx"
            crop1 = tmp_dir / "p003_c01.png"
            Image.new("RGB", (300, 120), "white").save(crop1)

            records = [
                VoterRecord(
                    serial_number=1,
                    voter_id="ABC1234567",
                    name="",  # Blank -> should be FILLED when 2 passes agree
                    relationship_type=RelationshipEnum.FATHER,
                    relative_name="KRISHNA",
                    father_name="KRISHNA",
                    house_no="1-2",
                    age=40,
                    gender=GenderEnum.MALE,
                    raw_gender_text="Male",
                    page_no=3,
                    card_index=1,
                    card_id="P003_C01_R00_C00",
                    crop_image_path=str(crop1),
                    status=ElectorStatus.OK,
                ),
                VoterRecord(
                    serial_number=None,  # Missing serial -> inferred from prev=1 & next=3 -> 2
                    voter_id="ABC1234568",
                    name="X9BAD",  # Bad value -> REPLACED when 2 passes agree on valid SITA DEVI
                    relationship_type=RelationshipEnum.HUSBAND,
                    relative_name="RAMA",
                    father_name="",  # Non-father remains blank
                    house_no="",  # Blank + disagreed readings -> stays blank & YELLOW
                    age=35,
                    gender=GenderEnum.FEMALE,
                    raw_gender_text="Female",
                    page_no=3,
                    card_index=2,
                    card_id="P003_C02_R00_C01",
                    crop_image_path=str(crop1),
                    status=ElectorStatus.OK,
                ),
                VoterRecord(
                    serial_number=3,
                    voter_id="ABC1234569",
                    name="MOHAN",
                    relationship_type=RelationshipEnum.FATHER,
                    relative_name="RAMESH",
                    father_name="RAMESH",
                    house_no="1-9",
                    age=28,
                    gender=GenderEnum.MALE,
                    raw_gender_text="Male",
                    page_no=3,
                    card_index=3,
                    card_id="P003_C03_R00_C02",
                    crop_image_path=str(crop1),
                    status=ElectorStatus.OK,
                ),
            ]
            exporter.export_voters_xlsx(records, voters_xlsx)

            card_meta = {
                f"P003_C0{i}_R00_C0{i-1}": {
                    "card_id": f"P003_C0{i}_R00_C0{i-1}",
                    "bbox": (100 * i, 100, 600, 250),
                    "page_num": 3,
                    "card_index": i,
                    "row_idx": 0,
                    "col_idx": i - 1,
                    "has_left_badge": False,
                }
                for i in (1, 2, 3)
            }

            variants_map = {
                "P003_C01_R00_C00": {
                    "gray": {"Serial No": "1", "Voter ID": "ABC1234567", "Name": "RAMA KRISHNA", "Father Name": "KRISHNA", "House No": "1-2", "Age": "40", "Gender": "Male", "_relation_type": "Father"},
                    "adapt": {"Serial No": "1", "Voter ID": "ABC1234567", "Name": "RAMA KRISHNA", "Father Name": "KRISHNA", "House No": "1-2", "Age": "40", "Gender": "Male", "_relation_type": "Father"},
                    "paddle_used": False,
                },
                "P003_C02_R00_C01": {
                    "gray": {"Serial No": "", "Voter ID": "ABC1234568", "Name": "SITA DEVI", "Father Name": "", "House No": "1-2", "Age": "35", "Gender": "Female", "_relation_type": "Husband"},
                    "adapt": {"Serial No": "", "Voter ID": "ABC1234568", "Name": "SITA DEVI", "Father Name": "", "House No": "1-3", "Age": "35", "Gender": "Female", "_relation_type": "Husband"},
                    "paddle_used": False,
                },
                "P003_C03_R00_C02": {
                    "gray": {"Serial No": "3", "Voter ID": "ABC1234569", "Name": "MOHAN", "Father Name": "RAMESH", "House No": "1-9", "Age": "28", "Gender": "Male", "_relation_type": "Father"},
                    "adapt": {"Serial No": "3", "Voter ID": "ABC1234569", "Name": "MOHAN", "Father Name": "RAMESH", "House No": "1-9", "Age": "28", "Gender": "Male", "_relation_type": "Father"},
                    "paddle_used": False,
                },
            }

            with patch("src.reverifier.PDFProcessor", _DummyPDFProcessor), patch.object(
                Step2Reverifier,
                "_ocr_card_400_variants",
                side_effect=lambda crop400, has_stamp: variants_map[crop400.card_id],
            ):
                rep, yellow = reverifier.reverify_workbook(
                    pdf_path=tmp_dir / "dummy.pdf",
                    voters_xlsx_path=voters_xlsx,
                    active_records=records,
                    all_records_incl_deleted=records,
                    card_meta_by_id=card_meta,
                    page_sizes_300={3: (2400, 3300)},
                    page_logs=[PageClassificationLog(page_no=3, page_type=PageType.VOTER_GRID, card_count=3, evidence="3 cards")],
                    page_card_counts={3: 3},
                    total_cards_detected=3,
                    summary_counts=None,
                    supplement_logs=[],
                    detected_language="eng",
                    language_details="English roll",
                )

            wb = openpyxl.load_workbook(voters_xlsx)
            ws = wb["Voters"]
            # Row 2 (serial 1): Name filled to RAMA KRISHNA
            self.assertEqual(ws.cell(2, 3).value, "RAMA KRISHNA")
            # Row 3 (serial 2): Serial inferred as 2; Name replaced to SITA DEVI; House No stays blank + YELLOW
            self.assertEqual(ws.cell(3, 1).value, 2)
            self.assertEqual(ws.cell(3, 3).value, "SITA DEVI")
            self.assertEqual(ws.cell(3, 5).value in (None, ""), True)
            self.assertTrue(str(ws.cell(3, 5).fill.start_color.rgb).endswith("FFFF00"))
            self.assertIn((3, "House No"), yellow)

            # Summary counters
            self.assertEqual(rep.reverification_summary.filled_on_reverification, 1)
            self.assertEqual(rep.reverification_summary.replaced_on_reverification, 1)
            self.assertEqual(rep.reverification_summary.inferred_serials, 1)
            self.assertEqual(rep.reverification_summary.blank_cells_remaining, 1)
            self.assertEqual(len(rep.non_father_relations), 1)

    def test_server_updated_download_report_bundle_and_save_edited(self):
        client = TestClient(server.app)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            crops_dir = out_dir / "crops"
            crops_dir.mkdir(parents=True, exist_ok=True)
            crop_png = crops_dir / "p003_c01.png"
            Image.new("RGB", (200, 100), "white").save(crop_png)

            rec = VoterRecord(
                serial_number=1,
                voter_id="ABC1234567",
                name="RAMA",
                relationship_type=RelationshipEnum.FATHER,
                relative_name="KRISHNA",
                father_name="KRISHNA",
                house_no="1-2",
                age=30,
                gender=GenderEnum.MALE,
                raw_gender_text="Male",
                page_no=3,
                card_index=1,
                card_id="p003_c01",
                crop_image_path=str(crop_png),
                status=ElectorStatus.OK,
            )
            voters_p = out_dir / "voters.xlsx"
            report_p = out_dir / "verification_report.xlsx"
            rep = ValidationReport(
                verification_status="NOT VERIFIED",
                total_cards_detected=1,
                valid_records_count=1,
                page_logs=[PageClassificationLog(page_no=3, page_type=PageType.VOTER_GRID, card_count=1, evidence="1 card")],
            )
            server.pipeline_instance.excel_exporter.export_voters_xlsx([rec], voters_p)
            server.pipeline_instance.excel_exporter.export_verification_report_xlsx(rep, report_p)

            job_id = "testjob99"
            server.jobs_db[job_id] = {
                "job_id": job_id,
                "filename": "sample.pdf",
                "status": "completed",
                "output_dir": str(out_dir),
                "pipeline_report": rep,
                "pipeline_records": [rec],
                "pipeline_yellow_cells": set(),
                "result": {
                    "verification_status": "NOT VERIFIED",
                    "output_file": str(voters_p),
                    "report_file": str(report_p),
                },
            }
            try:
                self.assertEqual(client.get(f"/api/card-image/{job_id}/p003_c01").status_code, 200)
                self.assertEqual(client.get(f"/api/download/{job_id}/voters").status_code, 200)
                self.assertEqual(client.get(f"/api/download/{job_id}/report").status_code, 200)
                jobs_resp = client.get("/api/jobs")
                self.assertEqual(jobs_resp.status_code, 200)
                self.assertTrue(any(j["job_id"] == job_id for j in jobs_resp.json()["jobs"]))

                bnd = client.get(f"/api/download/{job_id}/bundle")
                self.assertEqual(bnd.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(bnd.content)) as zf:
                    self.assertIn("voters.xlsx", zf.namelist())
                    self.assertIn("verification_report.xlsx", zf.namelist())

                save_resp = client.post(
                    f"/api/save-edited/{job_id}",
                    json={
                        "records": [
                            {
                                "card_id": "p003_c01",
                                "page": 3,
                                "card": 1,
                                "serial_no": "1",
                                "voter_id": "ABC1234567",
                                "name": "RAMA RAO",
                                "father_name": "KRISHNA",
                                "relation_type": "Father",
                                "relation_name": "KRISHNA",
                                "house_no": "1-2",
                                "age": "30",
                                "gender": "Male",
                                "status": "OK",
                                "review_reason": "",
                            }
                        ]
                    },
                )
                self.assertEqual(save_resp.status_code, 200)
                wb = openpyxl.load_workbook(voters_p)
                self.assertEqual(wb["Voters"].cell(2, 3).value, "RAMA RAO")
            finally:
                server.jobs_db.pop(job_id, None)

    def test_epic_crop_ignores_right_side_glyph_contours(self):
        img = Image.new("RGB", (765, 295), "white")
        draw = ImageDraw.Draw(img)
        # Left header serial box
        draw.rectangle([8, 7, 262, 61], outline="black", width=3)
        # Simulated dark glyph rectangles on top-right EPIC region (x=610..700)
        draw.rectangle([610, 18, 660, 48], fill="black")
        draw.rectangle([665, 18, 712, 48], fill="black")
        cd = VoterCardDetector()
        crop = cd.crop_card(
            img,
            {"card_id": "P005_C05", "page_num": 5, "card_index": 5, "row_idx": 1, "col_idx": 1, "bbox": (0, 0, 765, 295)},
        )
        # Full right half (~380px + padding) must stay in epic_image, never sliced at x=712!
        self.assertGreater(crop.epic_image.width, 320)


if __name__ == "__main__":
    unittest.main()
