"""Excel Exporter: Generates unified Voters / Review (with card images) / Summary workbook."""

import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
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
    "Relation Type",
    "Relation Name",
    "Status",
    "Review Reason",
    "Page",
    "Card",
]


class ExcelExporter:
    """Exports extracted voter records, flagged review cards with images, and reconciliation summary."""

    def __init__(self):
        self.header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        self.header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        self.zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
        self.white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
        self.review_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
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
    def _auto_adjust_columns(ws, min_w: int = 10, max_w: int = 42, skip_cols: Optional[set] = None):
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
    def _record_to_row(r: VoterRecord) -> List[Any]:
        rel_type_str = r.relationship_type.value if r.relationship_type else ""
        father_name = r.relative_name if rel_type_str == "Father" else ""
        gender_str = r.raw_gender_text or (r.gender.value if r.gender else "")
        serial_val: Any = r.serial_number if r.serial_number is not None else r.raw_serial_text
        age_val: Any = r.age if r.age is not None else r.raw_age_text

        return [
            serial_val,
            str(r.voter_id or ""),
            r.name or "",
            father_name,
            str(r.house_no or ""),
            age_val,
            gender_str,
            rel_type_str,
            r.relative_name or "",
            r.status.value,
            r.review_reason_text,
            r.page_no,
            r.card_index,
        ]

    def export_workbook(
        self,
        records: List[VoterRecord],
        report: ValidationReport,
        output_path: Union[str, Path],
        card_images: Optional[Dict[str, PILImage.Image]] = None,
    ) -> Path:
        """
        Write one Excel workbook containing three sheets:
        - Voters: every printed voter entry (13 required columns, text columns formatted as text)
        - Review: flagged rows with embedded card crop images
        - Summary: reconciliation counts, VERIFIED/NOT VERIFIED status, pages log, and supplements log
        """
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        card_images = card_images or {}

        wb = openpyxl.Workbook()

        # ------------------------------------------------------------------
        # Sheet 1: Voters
        # ------------------------------------------------------------------
        ws_voters = wb.active
        ws_voters.title = "Voters"
        ws_voters.views.sheetView[0].showGridLines = True
        ws_voters.append(VOTERS_HEADERS)
        self._style_header(ws_voters, 1, len(VOTERS_HEADERS), self.header_fill, self.header_font)

        # Keep natural extraction order (page, card) or serial order — page/card order matches roll print order
        ordered_records = sorted(records, key=lambda r: (r.page_no, r.card_index))

        text_cols = {2, 5}  # Voter ID, House No MUST be stored as Excel text
        center_cols = {1, 2, 6, 7, 8, 10, 12, 13}

        for row_idx, r in enumerate(ordered_records, start=2):
            row_vals = self._record_to_row(r)
            ws_voters.append(row_vals)

            if r.status == ElectorStatus.DELETED:
                row_fill = self.deleted_fill
            elif r.status == ElectorStatus.REVIEW or r.is_flagged:
                row_fill = self.review_fill
            else:
                row_fill = self.zebra_fill if row_idx % 2 == 0 else self.white_fill

            for col_idx in range(1, len(VOTERS_HEADERS) + 1):
                cell = ws_voters.cell(row=row_idx, column=col_idx)
                cell.fill = row_fill
                cell.font = self.regular_font
                cell.border = self.thin_border
                if col_idx in text_cols:
                    cell.number_format = "@"
                    cell.value = str(cell.value or "")
                cell.alignment = Alignment(
                    horizontal="center" if col_idx in center_cols else "left",
                    vertical="center",
                    wrap_text=(col_idx == 11),
                )
            ws_voters.row_dimensions[row_idx].height = 20

        ws_voters.freeze_panes = "A2"
        self._auto_adjust_columns(ws_voters)

        # ------------------------------------------------------------------
        # Sheet 2: Review (Flagged rows + Card Image)
        # ------------------------------------------------------------------
        ws_rev = wb.create_sheet(title="Review")
        ws_rev.views.sheetView[0].showGridLines = True
        rev_headers = VOTERS_HEADERS + ["Card Image"]
        ws_rev.append(rev_headers)
        self._style_header(ws_rev, 1, len(rev_headers), self.header_fill, self.header_font)

        flagged_records = [r for r in ordered_records if r.is_flagged]
        img_col_idx = len(rev_headers)
        img_col_letter = get_column_letter(img_col_idx)
        ws_rev.column_dimensions[img_col_letter].width = 48

        for row_idx, r in enumerate(flagged_records, start=2):
            row_vals = self._record_to_row(r) + [""]
            ws_rev.append(row_vals)
            row_fill = self.deleted_fill if r.status == ElectorStatus.DELETED else self.review_fill

            for col_idx in range(1, len(rev_headers) + 1):
                cell = ws_rev.cell(row=row_idx, column=col_idx)
                cell.fill = row_fill
                cell.font = self.regular_font
                cell.border = self.thin_border
                if col_idx in text_cols:
                    cell.number_format = "@"
                    cell.value = str(cell.value or "")
                cell.alignment = Alignment(
                    horizontal="center" if col_idx in center_cols else "left",
                    vertical="center",
                    wrap_text=True,
                )

            pil_card = card_images.get(r.card_id)
            if pil_card is None and r.crop_image_path and Path(r.crop_image_path).exists():
                pil_card = PILImage.open(r.crop_image_path)

            if pil_card is not None:
                thumb = pil_card.copy()
                thumb.thumbnail((330, 140), PILImage.Resampling.LANCZOS)
                buf = io.BytesIO()
                thumb.save(buf, format="PNG")
                buf.seek(0)
                xl_img = XLImage(buf)
                xl_img.width = thumb.width
                xl_img.height = thumb.height
                ws_rev.add_image(xl_img, f"{img_col_letter}{row_idx}")
                ws_rev.row_dimensions[row_idx].height = max(110, int(thumb.height * 0.80) + 10)
            else:
                ws_rev.row_dimensions[row_idx].height = 24

        ws_rev.freeze_panes = "A2"
        self._auto_adjust_columns(ws_rev, skip_cols={img_col_idx})

        # ------------------------------------------------------------------
        # Sheet 3: Summary (Reconciliation, Counts, Page Logs, Supplement Logs)
        # ------------------------------------------------------------------
        ws_sum = wb.create_sheet(title="Summary")
        ws_sum.views.sheetView[0].showGridLines = True

        # Overall verification status banner
        ws_sum.append(["Verification Status", report.verification_status, "Pages Involved (if any failed)", ", ".join(map(str, report.pages_involved)) or "None"])
        status_cell = ws_sum.cell(row=1, column=2)
        status_cell.fill = self.pass_fill if report.verification_status == "VERIFIED" else self.fail_fill
        status_cell.font = Font(name="Calibri", size=12, bold=True)
        for c_i in (1, 3, 4):
            ws_sum.cell(row=1, column=c_i).font = self.bold_font

        ws_sum.append([])

        # Reconciliation checks table
        ws_sum.append(["Reconciliation Check", "Result", "Details", "Pages Involved"])
        self._style_header(ws_sum, 3, 4, self.header_fill, self.header_font)
        for cp in report.checkpoints:
            ws_sum.append([
                cp.checkpoint_name,
                "PASS" if cp.passed else "FAIL",
                cp.details,
                ", ".join(map(str, cp.pages_involved)) if cp.pages_involved else "",
            ])
            r_num = ws_sum.max_row
            res_c = ws_sum.cell(row=r_num, column=2)
            res_c.fill = self.pass_fill if cp.passed else self.fail_fill
            res_c.font = self.bold_font
            res_c.alignment = Alignment(horizontal="center", vertical="center")
            for c_i in range(1, 5):
                ws_sum.cell(row=r_num, column=c_i).border = self.thin_border

        ws_sum.append([])

        # Counts comparison table
        hdr_row = ws_sum.max_row + 1
        ws_sum.append(["Count Metric", "Roll Summary Page", "Pipeline Extracted", "Match?"])
        self._style_header(ws_sum, hdr_row, 4, self.header_fill, self.header_font)

        sc = report.summary_counts
        ext = report.extracted_totals
        metrics_rows = [
            ("Mother Roll Total (incl. inline deleted)", sc.mother_total if sc else None, ext.get("mother_total", 0), report.match_results.get("mother_total")),
            ("Additions Total", sc.additions_total if sc else None, ext.get("additions", 0), report.match_results.get("additions")),
            ("Deletions Total", sc.deletions_total if sc else None, ext.get("deletions", 0), report.match_results.get("deletions")),
            ("Net Male (Non-Deleted)", sc.net_male if sc else None, ext.get("net_male", 0), report.match_results.get("net_male")),
            ("Net Female (Non-Deleted)", sc.net_female if sc else None, ext.get("net_female", 0), report.match_results.get("net_female")),
            ("Net Third Gender (Non-Deleted)", sc.net_third if sc else None, ext.get("net_third_gender", 0), report.match_results.get("net_third_gender")),
            ("Net Total Electors", sc.net_total if sc else None, ext.get("net_total", 0), report.match_results.get("net_total")),
            ("Total Cards / Rows Written", None, ext.get("total_cards", 0), report.closure_assertion_passed),
            ("Rows Flagged for REVIEW", None, ext.get("flagged_for_review", 0), None),
            ("Inline # Modifications", sc.modifications if sc else None, ext.get("modifications", 0), None),
        ]
        for label, exp_v, ext_v, match_v in metrics_rows:
            match_str = "PASS" if match_v is True else ("FAIL" if match_v is False else "INFO")
            ws_sum.append([label, exp_v if exp_v is not None else "N/A", ext_v, match_str])
            r_num = ws_sum.max_row
            mc = ws_sum.cell(row=r_num, column=4)
            if match_v is True:
                mc.fill = self.pass_fill
            elif match_v is False:
                mc.fill = self.fail_fill
            mc.alignment = Alignment(horizontal="center", vertical="center")
            for c_i in range(1, 5):
                ws_sum.cell(row=r_num, column=c_i).border = self.thin_border

        ws_sum.append([])

        # Page Classification Log
        pg_hdr = ws_sum.max_row + 1
        ws_sum.append(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"])
        self._style_header(ws_sum, pg_hdr, 5, self.header_fill, self.header_font)
        for plog in report.page_logs:
            ws_sum.append([
                plog.page_no,
                plog.page_type.value,
                plog.card_count,
                plog.skew_angle,
                plog.error or plog.evidence,
            ])

        if report.supplement_logs:
            ws_sum.append([])
            sup_hdr = ws_sum.max_row + 1
            ws_sum.append(["Action", "Serial No", "Voter ID", "Page", "Original Values", "New Values", "Note"])
            self._style_header(ws_sum, sup_hdr, 7, self.header_fill, self.header_font)
            for slog in report.supplement_logs:
                ws_sum.append([
                    slog.action,
                    slog.serial_number if slog.serial_number is not None else "",
                    slog.voter_id,
                    slog.page_no,
                    json.dumps(slog.original_values, ensure_ascii=False) if slog.original_values else "",
                    json.dumps(slog.new_values, ensure_ascii=False) if slog.new_values else "",
                    slog.note,
                ])

        self._auto_adjust_columns(ws_sum, max_w=65)

        wb.save(str(out_file))
        return out_file

    def export_from_dict_list(self, records_data: List[dict], output_path: Union[str, Path]) -> Path:
        """Export edited records from the Review UI back into an Excel workbook."""
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Voters"
        ws.views.sheetView[0].showGridLines = True
        ws.append(VOTERS_HEADERS)
        self._style_header(ws, 1, len(VOTERS_HEADERS), self.header_fill, self.header_font)

        text_cols = {2, 5}
        center_cols = {1, 2, 6, 7, 8, 10, 12, 13}
        for row_idx, r in enumerate(records_data, start=2):
            rel_type = r.get("relation_type", "")
            rel_name = r.get("relation_name", "")
            father_name = rel_name if rel_type == "Father" else r.get("father_name", "")
            row_vals = [
                r.get("serial_no"),
                str(r.get("voter_id") or ""),
                r.get("name", ""),
                father_name if rel_type == "Father" else "",
                str(r.get("house_no") or ""),
                r.get("age"),
                r.get("gender", ""),
                rel_type,
                rel_name,
                r.get("status", "OK"),
                r.get("review_reason", ""),
                r.get("page"),
                r.get("card"),
            ]
            ws.append(row_vals)
            st = str(r.get("status", "OK")).upper()
            row_fill = self.deleted_fill if st == "DELETED" else (self.review_fill if st == "REVIEW" else (self.zebra_fill if row_idx % 2 == 0 else self.white_fill))
            for col_idx in range(1, len(VOTERS_HEADERS) + 1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.fill = row_fill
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
