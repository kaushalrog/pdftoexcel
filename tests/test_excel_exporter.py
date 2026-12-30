"""Unit tests for ExcelExporter unified 3-sheet workbook (Voters, Review, Summary)."""

import tempfile
import unittest
from pathlib import Path
import openpyxl
from PIL import Image

from src.cross_verifier import CrossVerifier
from src.excel_exporter import ExcelExporter, VOTERS_HEADERS
from src.models import (
    ElectorStatus,
    GenderEnum,
    PageClassificationLog,
    PageType,
    RecordType,
    RelationshipEnum,
    SummaryCounts,
    VoterRecord,
)


class TestExcelExporter(unittest.TestCase):

    def setUp(self):
        self.exporter = ExcelExporter()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_export_three_sheets_with_text_formats_and_review_image(self):
        records = [
            VoterRecord(
                serial_number=1,
                voter_id="WWB1222660",
                name="VENKATESH G",
                father_name="GOPAL G",
                relationship_type=RelationshipEnum.FATHER,
                relative_name="GOPAL G",
                house_no="001-23/A",
                age=34,
                gender=GenderEnum.MALE,
                raw_gender_text="Male",
                status=ElectorStatus.OK,
                page_no=3,
                card_index=1,
                card_id="P003_C01",
                ocr_confidence=95.0,
            ),
            VoterRecord(
                serial_number=2,
                voter_id="0WB9999999",
                name="LAKSHMI",
                father_name="",
                relationship_type=RelationshipEnum.HUSBAND,
                relative_name="RAJU",
                house_no="002",
                age=40,
                gender=GenderEnum.FEMALE,
                raw_gender_text="Female",
                status=ElectorStatus.REVIEW,
                review_reasons=["EPIC '0WB9999999' is not 3 letters + 7 digits"],
                page_no=3,
                card_index=2,
                card_id="P003_C02",
                ocr_confidence=85.0,
            ),
        ]
        summary = SummaryCounts(
            mother_male=1, mother_female=1, mother_third=0, mother_total=2,
            additions_total=0, deletions_total=0, gender_diff_total=0,
            net_male=1, net_female=1, net_third=0, net_total=2,
        )
        plogs = [PageClassificationLog(page_no=3, page_type=PageType.VOTER_GRID, card_count=2)]
        rep = CrossVerifier().reconcile(records, {3: 2}, 2, plogs, summary)

        card_img = Image.new("RGB", (300, 120), color=(240, 240, 240))
        out_file = self.tmp_path / "roll.xlsx"
        self.exporter.export_workbook(records, rep, out_file, card_images={"P003_C02": card_img})

        wb = openpyxl.load_workbook(str(out_file))
        self.assertEqual(wb.sheetnames, ["Voters", "Review", "Summary"])

        ws_v = wb["Voters"]
        for idx, hdr in enumerate(VOTERS_HEADERS, start=1):
            self.assertEqual(ws_v.cell(1, idx).value, hdr)

        # Text columns (Voter ID = col 2, House No = col 5) must preserve leading zeros & '@' format
        self.assertEqual(ws_v.cell(2, 5).value, "001-23/A")
        self.assertEqual(ws_v.cell(2, 5).number_format, "@")
        self.assertEqual(ws_v.cell(2, 2).number_format, "@")
        # Row 3 Husband relation -> Father Name must be blank while Relation Name is RAJU
        self.assertEqual(ws_v.cell(3, 4).value or "", "")
        self.assertEqual(ws_v.cell(3, 8).value, "Husband")
        self.assertEqual(ws_v.cell(3, 9).value, "RAJU")

        ws_r = wb["Review"]
        self.assertEqual(ws_r.max_row, 2)  # Header + 1 flagged row
        self.assertEqual(len(ws_r._images), 1)  # Embedded card image

        ws_s = wb["Summary"]
        self.assertEqual(ws_s.cell(1, 2).value, "VERIFIED")


if __name__ == "__main__":
    unittest.main()
