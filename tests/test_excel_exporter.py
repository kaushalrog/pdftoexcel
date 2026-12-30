"""Unit tests for ExcelExporter (strict 7-col voters.xlsx + separate verification_report.xlsx)."""

import tempfile
import unittest
from pathlib import Path
import openpyxl
from PIL import Image

from src.excel_exporter import ExcelExporter, VOTERS_HEADERS
from src.models import (
    DeletedEntryLog,
    DoubtfulCellLog,
    ElectorStatus,
    GenderEnum,
    NonFatherRelationLog,
    RelationshipEnum,
    ReverificationLogEntry,
    ReverificationSummary,
    ValidationReport,
    VoterRecord,
)


class TestExcelExporter(unittest.TestCase):
    def setUp(self):
        self.exporter = ExcelExporter()

    def test_export_voters_xlsx_strict_seven_cols_text_and_excludes_deleted(self):
        records = [
            VoterRecord(
                serial_number=1,
                voter_id="0012345",
                name="RAMA",
                relationship_type=RelationshipEnum.FATHER,
                relative_name="KRISHNA",
                father_name="KRISHNA",
                house_no="01/23-A",
                age=32,
                gender=GenderEnum.MALE,
                raw_gender_text="Male",
                page_no=3,
                card_index=1,
                card_id="P003_C01",
                status=ElectorStatus.OK,
            ),
            VoterRecord(
                serial_number=2,
                voter_id="ABC0001234",
                name="SITA",
                relationship_type=RelationshipEnum.HUSBAND,
                relative_name="RAMA",
                father_name="",
                house_no="01/23-A",
                age=29,
                gender=GenderEnum.FEMALE,
                raw_gender_text="Female",
                page_no=3,
                card_index=2,
                card_id="P003_C02",
                status=ElectorStatus.OK,
            ),
            VoterRecord(
                serial_number=3,
                voter_id="DEL9999999",
                name="DELETED PERSON",
                relationship_type=RelationshipEnum.FATHER,
                relative_name="SOMEONE",
                father_name="SOMEONE",
                house_no="9-1",
                age=70,
                gender=GenderEnum.MALE,
                raw_gender_text="Male",
                page_no=3,
                card_index=3,
                card_id="P003_C03",
                status=ElectorStatus.DELETED,
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            out_voters = Path(tmp) / "voters.xlsx"
            yellow = {(3, "House No")}  # row 3 (serial 2), House No flagged doubtful
            self.exporter.export_voters_xlsx(records, out_voters, yellow_cells=yellow)

            wb = openpyxl.load_workbook(out_voters)
            self.assertEqual(wb.sheetnames, ["Voters"])
            ws = wb["Voters"]
            headers = [ws.cell(row=1, column=i).value for i in range(1, 8)]
            self.assertEqual(headers, VOTERS_HEADERS)
            # Only 2 active rows (row 2 & row 3); DELETED excluded
            self.assertEqual(ws.max_row, 3)

            # Text formats preserved for Voter ID (col 2) & House No (col 5)
            self.assertEqual(ws.cell(row=2, column=2).number_format, "@")
            self.assertEqual(ws.cell(row=2, column=2).value, "0012345")
            self.assertEqual(ws.cell(row=2, column=5).number_format, "@")
            self.assertEqual(ws.cell(row=2, column=5).value, "01/23-A")

            # Father Name blank when Husband
            self.assertEqual(ws.cell(row=2, column=4).value, "KRISHNA")
            self.assertEqual(ws.cell(row=3, column=4).value in (None, ""), True)

            # Doubtful cell highlighted yellow (FFFF00)
            fill_rgb = str(ws.cell(row=3, column=5).fill.start_color.rgb)
            self.assertTrue(fill_rgb.endswith("FFFF00"))

    def test_export_verification_report_xlsx_sheets_and_crop_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            crop_path = Path(tmp) / "p003_c02.png"
            card_img = Image.new("RGB", (300, 120), color="white")
            card_img.save(crop_path)

            rep = ValidationReport(
                is_valid=False,
                verification_status="NOT VERIFIED",
                detected_language="eng",
                language_details="English roll detected",
                total_cards_detected=3,
                valid_records_count=2,
                flagged_count=1,
                deleted_count=1,
                doubtful_cells=[
                    DoubtfulCellLog(
                        page_no=3,
                        card_index=2,
                        card_id="P003_C02",
                        serial_no=2,
                        column_name="House No",
                        excel_value="",
                        all_readings="300dpi: '' | 400_gray: '1-2' | 400_adapt: '1-3'",
                        reason="Reads disagree",
                        crop_image_path=str(crop_path),
                    )
                ],
                deleted_entries=[
                    DeletedEntryLog(
                        page_no=3,
                        card_index=3,
                        card_id="P003_C03",
                        serial_no=3,
                        voter_id="DEL9999999",
                        name="DELETED PERSON",
                        deletion_marker="DELETED stamp",
                    )
                ],
                non_father_relations=[
                    NonFatherRelationLog(
                        page_no=3,
                        card_index=2,
                        serial_no=2,
                        voter_id="ABC0001234",
                        name="SITA",
                        relation_type="Husband",
                        relation_name="RAMA",
                    )
                ],
                reverification_logs=[
                    ReverificationLogEntry(
                        page_no=3,
                        card_index=1,
                        card_id="P003_C01",
                        column_name="Name",
                        action="FILLED",
                        before_value="",
                        after_value="RAMA",
                        readings="400_gray: 'RAMA' | 400_adapt: 'RAMA'",
                        note="Filled by 2-of-3 agreement",
                    )
                ],
                reverification_summary=ReverificationSummary(
                    total_rows_checked=2,
                    blank_cells_remaining=1,
                    filled_on_reverification=1,
                    replaced_on_reverification=0,
                    inferred_serials=0,
                    flagged_cells_count=1,
                    deleted_excluded_count=1,
                ),
            )

            out_report = Path(tmp) / "verification_report.xlsx"
            self.exporter.export_verification_report_xlsx(rep, out_report, card_images={"P003_C02": card_img})

            wb = openpyxl.load_workbook(out_report)
            for sheet_name in (
                "Summary & Checks",
                "Doubtful Cells & Crops",
                "Deleted Entries",
                "Non-Father Relations",
                "Reverification Log",
                "Page & Supplement Log",
            ):
                self.assertIn(sheet_name, wb.sheetnames)

            ws_doubt = wb["Doubtful Cells & Crops"]
            self.assertEqual(len(ws_doubt._images), 1)
            self.assertEqual(wb["Deleted Entries"].cell(row=2, column=4).value, "DEL9999999")
            self.assertEqual(wb["Non-Father Relations"].cell(row=2, column=6).value, "Husband")

    def test_export_from_dict_list_seven_columns_excludes_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "voters.xlsx"
            self.exporter.export_from_dict_list(
                [
                    {
                        "serial_no": "1",
                        "voter_id": "0012345",
                        "name": "A",
                        "relation_type": "Husband",
                        "relation_name": "B",
                        "house_no": "001/2",
                        "age": "25",
                        "gender": "Female",
                        "status": "OK",
                    },
                    {
                        "serial_no": "2",
                        "voter_id": "DEL1111111",
                        "name": "C",
                        "relation_type": "Father",
                        "relation_name": "D",
                        "house_no": "1-2",
                        "age": "30",
                        "gender": "Male",
                        "status": "DELETED",
                    },
                ],
                out_file,
            )
            wb = openpyxl.load_workbook(out_file)
            ws = wb["Voters"]
            self.assertEqual(ws.max_row, 2)
            self.assertEqual(ws.max_column, 7)
            self.assertEqual(ws.cell(row=2, column=4).value in (None, ""), True)
            self.assertEqual(ws.cell(row=2, column=5).number_format, "@")


if __name__ == "__main__":
    unittest.main()
