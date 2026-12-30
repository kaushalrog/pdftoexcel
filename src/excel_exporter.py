"""Excel Exporter: Writes 7-column voters.xlsx and separate verification_report.xlsx."""

import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image as PILImage

from src.models import ElectorStatus, ValidationReport, VoterRecord


VOTERS_HEADERS = [
    "Serial No",
    "Voter ID",
    "Name",
    "Father Name",
    "House No",
    "Age",
    "Gender",
]


class ExcelExporter:
    """Exports strict 7-column voters.xlsx (1 sheet) and multi-sheet verification_report.xlsx."""

    def __init__(self):
        self.header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        self.header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        self.zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
        self.white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
        self.yellow_fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
        self.deleted_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
        self.pass_fill = PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid")
        self.fail_fill = PatternFill(start_color="FFE4E6", end_color="FFE4E6", fill_type="solid")

        self.thin_border = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )
        self.bold_font = Font(name="Calibri", size=11, bold=True)
        self.regular_font = Font(name="Calibri", size=10)

    @staticmethod
    def _style_header(ws, row_idx: int, col_count: int, fill, font):
        for col_idx in range(1, col_count + 1):
            c = ws.cell(row=row_idx, column=col_idx)
            c.fill = fill
            c.font = font
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[row_idx].height = 26

    @staticmethod
    def _auto_adjust_columns(ws, min_w: int = 10, max_w: int = 48, skip_cols: Optional[set] = None):
        skip_cols = skip_cols or set()
        for col in ws.columns:
            col_idx = col[0].column
            if col_idx in skip_cols:
                continue
            max_len = 0
            col_letter = get_column_letter(col_idx)
            for cell in col:
                val = str(cell.value or "")
                max_len = max(max_len, len(val))
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, min_w), max_w)

    @staticmethod
    def _embed_card_image(ws, row_idx: int, col_letter: str, pil_card: Optional[PILImage.Image], crop_path: Optional[str]):
        if pil_card is None and crop_path and Path(crop_path).exists():
            pil_card = PILImage.open(crop_path)
        if pil_card is None:
            ws.row_dimensions[row_idx].height = 22
            return
        thumb = pil_card.copy()
        thumb.thumbnail((320, 135), PILImage.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format="PNG")
        buf.seek(0)
        xl_img = XLImage(buf)
        xl_img.width = thumb.width
        xl_img.height = thumb.height
        ws.add_image(xl_img, f"{col_letter}{row_idx}")
        ws.row_dimensions[row_idx].height = max(106, int(thumb.height * 0.80) + 10)

    def export_voters_xlsx(
        self,
        records: List[VoterRecord],
        output_path: Union[str, Path],
        yellow_cells: Optional[Set[Tuple[int, str]]] = None,
    ) -> Path:
        """
        Write voters.xlsx with ONE sheet and EXACTLY 7 columns in order:
        Serial No | Voter ID | Name | Father Name | House No | Age | Gender.
        - Excludes DELETED entries (those go into verification_report.xlsx).
        - Stores Voter ID and House No as Excel text ('@').
        - Highlights doubtful cells yellow if yellow_cells ((row_num, col_name)) is provided.
        """
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        yellow_cells = yellow_cells or set()

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Voters"
        ws.views.sheetView[0].showGridLines = True
        ws.append(VOTERS_HEADERS)
        self._style_header(ws, 1, len(VOTERS_HEADERS), self.header_fill, self.header_font)

        active_records = [
            r for r in sorted(records, key=lambda r: (r.page_no, r.card_index))
            if r.status != ElectorStatus.DELETED
        ]

        text_cols = {2, 5}  # Voter ID, House No stored as text
        center_cols = {1, 2, 6, 7}

        for row_idx, r in enumerate(active_records, start=2):
            rel_type_str = r.relationship_type.value if r.relationship_type else ""
            father_name = r.relative_name if rel_type_str == "Father" else ""
            gender_str = r.raw_gender_text or (r.gender.value if r.gender else "")
            serial_val: Any = r.serial_number if r.serial_number is not None else (r.raw_serial_text or "")
            age_val: Any = r.age if r.age is not None else (r.raw_age_text or "")

            row_vals = [
                serial_val,
                str(r.voter_id or ""),
                r.name or "",
                father_name,
                str(r.house_no or ""),
                age_val,
                gender_str,
            ]
            ws.append(row_vals)

            base_fill = self.zebra_fill if row_idx % 2 == 0 else self.white_fill
            for col_idx, col_name in enumerate(VOTERS_HEADERS, start=1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.fill = self.yellow_fill if (row_idx, col_name) in yellow_cells else base_fill
                c.font = self.regular_font
                c.border = self.thin_border
                if col_idx in text_cols:
                    c.number_format = "@"
                    c.value = str(c.value or "")
                c.alignment = Alignment(
                    horizontal="center" if col_idx in center_cols else "left",
                    vertical="center",
                )
            ws.row_dimensions[row_idx].height = 20

        ws.freeze_panes = "A2"
        self._auto_adjust_columns(ws)
        wb.save(str(out_file))
        return out_file

    def export_verification_report_xlsx(
        self,
        report: ValidationReport,
        output_path: Union[str, Path],
        card_images: Optional[Dict[str, PILImage.Image]] = None,
    ) -> Path:
        """
        Write separate verification_report.xlsx containing all logs, doubts, crops,
        deleted entries, non-Father relations, reverification log, and summary checks.
        """
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        card_images = card_images or {}

        wb = openpyxl.Workbook()

        # ------------------------------------------------------------------
        # Sheet 1: Summary & Checks
        # ------------------------------------------------------------------
        ws_sum = wb.active
        ws_sum.title = "Summary & Checks"
        ws_sum.views.sheetView[0].showGridLines = True

        ws_sum.append(["Verification Status", report.verification_status, "Failing Pages", ", ".join(map(str, report.pages_involved)) or "None"])
        scell = ws_sum.cell(1, 2)
        scell.fill = self.pass_fill if report.verification_status == "VERIFIED" else self.fail_fill
        scell.font = Font(name="Calibri", size=12, bold=True)
        for ci in (1, 3, 4):
            ws_sum.cell(1, ci).font = self.bold_font

        ws_sum.append(["Detected Roll Language", report.detected_language, "Details", report.language_details])
        ws_sum.append([])

        # Re-verification counters
        rs = report.reverification_summary
        ws_sum.append(["Step 2 Re-Verification Metric", "Count", "", ""])
        self._style_header(ws_sum, 4, 2, self.header_fill, self.header_font)
        for label, val in [
            ("Rows Checked in voters.xlsx", rs.total_rows_checked),
            ("Blank Cells Remaining", rs.blank_cells_remaining),
            ("Filled on Re-Verification", rs.filled_on_reverification),
            ("Replaced on Re-Verification", rs.replaced_on_reverification),
            ("Inferred Serials (from neighbours)", rs.inferred_serials),
            ("Doubtful / Flagged Cells (highlighted yellow)", rs.flagged_cells_count),
            ("Deleted Entries Excluded from voters.xlsx", rs.deleted_excluded_count),
            ("PaddleOCR Second Engine Used", "Yes" if rs.paddle_used else "No (not installed/unsupported)"),
        ]:
            ws_sum.append([label, val])
            r_n = ws_sum.max_row
            ws_sum.cell(r_n, 1).border = self.thin_border
            ws_sum.cell(r_n, 2).border = self.thin_border

        ws_sum.append([])
        chk_hdr = ws_sum.max_row + 1
        ws_sum.append(["Check", "Result", "Details", "Pages Involved"])
        self._style_header(ws_sum, chk_hdr, 4, self.header_fill, self.header_font)
        for cp in report.checkpoints:
            ws_sum.append([
                cp.checkpoint_name,
                "PASS" if cp.passed else "FAIL",
                cp.details,
                ", ".join(map(str, cp.pages_involved)) if cp.pages_involved else "",
            ])
            r_n = ws_sum.max_row
            rc = ws_sum.cell(r_n, 2)
            rc.fill = self.pass_fill if cp.passed else self.fail_fill
            rc.font = self.bold_font
            rc.alignment = Alignment(horizontal="center", vertical="center")
            for ci in range(1, 5):
                ws_sum.cell(r_n, ci).border = self.thin_border

        ws_sum.append([])
        cnt_hdr = ws_sum.max_row + 1
        ws_sum.append(["Summary Count Metric", "Roll Summary Page", "Pipeline Extracted", "Match?"])
        self._style_header(ws_sum, cnt_hdr, 4, self.header_fill, self.header_font)
        sc = report.summary_counts
        ext = report.extracted_totals
        for label, exp_v, ext_v, m_key in [
            ("Mother Roll Total", sc.mother_total if sc else None, ext.get("mother_total", 0), "mother_total"),
            ("Additions Total", sc.additions_total if sc else None, ext.get("additions", 0), "additions"),
            ("Deletions Total", sc.deletions_total if sc else None, ext.get("deletions", 0), "deletions"),
            ("Net Male", sc.net_male if sc else None, ext.get("net_male", 0), "net_male"),
            ("Net Female", sc.net_female if sc else None, ext.get("net_female", 0), "net_female"),
            ("Net Third Gender", sc.net_third if sc else None, ext.get("net_third_gender", 0), "net_third_gender"),
            ("Net Total Electors", sc.net_total if sc else None, ext.get("net_total", 0), "net_total"),
            ("Cards Detected == Rows + Deleted", None, f"{ext.get('net_total', 0)} + {ext.get('deletions', 0)} = {ext.get('total_cards', 0)}", report.closure_assertion_passed),
        ]:
            mv = report.match_results.get(m_key) if m_key else report.closure_assertion_passed
            mstr = "PASS" if mv is True else ("FAIL" if mv is False else "INFO")
            ws_sum.append([label, exp_v if exp_v is not None else "N/A", ext_v, mstr])
            r_n = ws_sum.max_row
            mc = ws_sum.cell(r_n, 4)
            if mv is True:
                mc.fill = self.pass_fill
            elif mv is False:
                mc.fill = self.fail_fill
            mc.alignment = Alignment(horizontal="center", vertical="center")
            for ci in range(1, 5):
                ws_sum.cell(r_n, ci).border = self.thin_border

        self._auto_adjust_columns(ws_sum, max_w=65)

        # ------------------------------------------------------------------
        # Sheet 2: Doubtful Cells & Crops
        # ------------------------------------------------------------------
        ws_d = wb.create_sheet("Doubtful Cells & Crops")
        ws_d.views.sheetView[0].showGridLines = True
        d_hdrs = ["Page", "Card", "Serial No", "Column", "Excel Value", "All Readings", "Reason", "Card Crop"]
        ws_d.append(d_hdrs)
        self._style_header(ws_d, 1, len(d_hdrs), self.header_fill, self.header_font)
        ws_d.column_dimensions["H"].width = 46

        for r_idx, dc in enumerate(report.doubtful_cells, start=2):
            ws_d.append([dc.page_no, dc.card_index, dc.serial_no or "", dc.column_name, dc.excel_value, dc.all_readings, dc.reason, ""])
            for ci in range(1, len(d_hdrs) + 1):
                c = ws_d.cell(r_idx, ci)
                c.fill = self.yellow_fill if ci == 5 else self.zebra_fill
                c.border = self.thin_border
                c.alignment = Alignment(vertical="center", wrap_text=True)
            self._embed_card_image(ws_d, r_idx, "H", card_images.get(dc.card_id), dc.crop_image_path)
        ws_d.freeze_panes = "A2"
        self._auto_adjust_columns(ws_d, skip_cols={8})

        # ------------------------------------------------------------------
        # Sheet 3: Deleted Entries
        # ------------------------------------------------------------------
        ws_del = wb.create_sheet("Deleted Entries")
        ws_del.views.sheetView[0].showGridLines = True
        del_hdrs = ["Page", "Card", "Serial No", "Voter ID", "Name", "Father Name", "Relation Type", "Relation Name", "House No", "Age", "Gender", "Deletion Marker", "Card Crop"]
        ws_del.append(del_hdrs)
        self._style_header(ws_del, 1, len(del_hdrs), self.header_fill, self.header_font)
        ws_del.column_dimensions["M"].width = 46

        for r_idx, d in enumerate(report.deleted_entries, start=2):
            ws_del.append([
                d.page_no, d.card_index, d.serial_no or "", d.voter_id, d.name, d.father_name,
                d.relation_type, d.relation_name, d.house_no, d.age or "", d.gender, d.deletion_marker, "",
            ])
            for ci in range(1, len(del_hdrs) + 1):
                c = ws_del.cell(r_idx, ci)
                c.fill = self.deleted_fill
                c.border = self.thin_border
                if ci in (4, 9):
                    c.number_format = "@"
                c.alignment = Alignment(vertical="center", wrap_text=True)
            self._embed_card_image(ws_del, r_idx, "M", card_images.get(d.card_id), d.crop_image_path)
        ws_del.freeze_panes = "A2"
        self._auto_adjust_columns(ws_del, skip_cols={13})

        # ------------------------------------------------------------------
        # Sheet 4: Non-Father Relations
        # ------------------------------------------------------------------
        ws_nf = wb.create_sheet("Non-Father Relations")
        ws_nf.views.sheetView[0].showGridLines = True
        nf_hdrs = ["Page", "Card", "Serial No", "Voter ID", "Name", "Relation Type", "Relation Name (Father Name left blank in voters.xlsx)"]
        ws_nf.append(nf_hdrs)
        self._style_header(ws_nf, 1, len(nf_hdrs), self.header_fill, self.header_font)
        for nf in report.non_father_relations:
            ws_nf.append([nf.page_no, nf.card_index, nf.serial_no or "", nf.voter_id, nf.name, nf.relation_type, nf.relation_name])
        ws_nf.freeze_panes = "A2"
        self._auto_adjust_columns(ws_nf)

        # ------------------------------------------------------------------
        # Sheet 5: Reverification Log
        # ------------------------------------------------------------------
        ws_rv = wb.create_sheet("Reverification Log")
        ws_rv.views.sheetView[0].showGridLines = True
        rv_hdrs = ["Page", "Card", "Column", "Action", "Before Value", "After Value", "Readings", "Note"]
        ws_rv.append(rv_hdrs)
        self._style_header(ws_rv, 1, len(rv_hdrs), self.header_fill, self.header_font)
        for entry in report.reverification_logs:
            ws_rv.append([
                entry.page_no, entry.card_index, entry.column_name, entry.action,
                entry.before_value, entry.after_value, entry.readings, entry.note,
            ])
        ws_rv.freeze_panes = "A2"
        self._auto_adjust_columns(ws_rv, max_w=60)

        # ------------------------------------------------------------------
        # Sheet 6: Page & Supplement Log
        # ------------------------------------------------------------------
        ws_pg = wb.create_sheet("Page & Supplement Log")
        ws_pg.views.sheetView[0].showGridLines = True
        ws_pg.append(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"])
        self._style_header(ws_pg, 1, 5, self.header_fill, self.header_font)
        for pl in report.page_logs:
            ws_pg.append([pl.page_no, pl.page_type.value, pl.card_count, pl.skew_angle, pl.error or pl.evidence])
        if report.supplement_logs:
            ws_pg.append([])
            sh_row = ws_pg.max_row + 1
            ws_pg.append(["Action", "Serial No", "Voter ID", "Page", "Original Values", "New Values", "Note"])
            self._style_header(ws_pg, sh_row, 7, self.header_fill, self.header_font)
            for sl in report.supplement_logs:
                ws_pg.append([
                    sl.action, sl.serial_number or "", sl.voter_id, sl.page_no,
                    json.dumps(sl.original_values, ensure_ascii=False) if sl.original_values else "",
                    json.dumps(sl.new_values, ensure_ascii=False) if sl.new_values else "",
                    sl.note,
                ])
        self._auto_adjust_columns(ws_pg, max_w=65)

        wb.save(str(out_file))
        return out_file

    def export_from_dict_list(self, records_data: List[dict], output_path: Union[str, Path]) -> Path:
        """Update 7-column voters.xlsx from Review UI edits (keeping Voter ID & House No as text)."""
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Voters"
        ws.views.sheetView[0].showGridLines = True
        ws.append(VOTERS_HEADERS)
        self._style_header(ws, 1, len(VOTERS_HEADERS), self.header_fill, self.header_font)

        text_cols = {2, 5}
        center_cols = {1, 2, 6, 7}
        for row_idx, r in enumerate(records_data, start=2):
            if str(r.get("status", "OK")).upper() == "DELETED":
                continue
            rel_type = r.get("relation_type", "")
            rel_name = r.get("relation_name", "")
            father_name = rel_name if rel_type == "Father" else r.get("father_name", "")
            if rel_type and rel_type != "Father":
                father_name = ""

            ser_raw = r.get("serial_no")
            ser_val = int(ser_raw) if str(ser_raw or "").isdigit() else (ser_raw or "")
            age_raw = r.get("age")
            age_val = int(age_raw) if str(age_raw or "").isdigit() else (age_raw or "")

            ws.append([
                ser_val,
                str(r.get("voter_id") or ""),
                r.get("name", ""),
                father_name,
                str(r.get("house_no") or ""),
                age_val,
                r.get("gender", ""),
            ])
            base_fill = self.zebra_fill if row_idx % 2 == 0 else self.white_fill
            for col_idx in range(1, len(VOTERS_HEADERS) + 1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.fill = base_fill
                c.font = self.regular_font
                c.border = self.thin_border
                if col_idx in text_cols:
                    c.number_format = "@"
                    c.value = str(c.value or "")
                c.alignment = Alignment(horizontal="center" if col_idx in center_cols else "left", vertical="center")
            ws.row_dimensions[row_idx].height = 20

        ws.freeze_panes = "A2"
        self._auto_adjust_columns(ws)
        wb.save(str(out_file))
        return out_file
