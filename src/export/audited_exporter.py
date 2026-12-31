"""Audited Excel Exporter: Produces <pdf>_voters.xlsx + 8-sheet <pdf>_report.xlsx and round-trip verifies both (Milestone 5)."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from PIL import Image

from src.validation.lifecycle import VOTER_COLUMNS


class ExportVerificationError(RuntimeError):
    """Raised when reopened Excel workbooks disagree with source data or schema rules."""


class AuditedExcelExporter:
    """Writes strictly formatted voters + 8-sheet report workbooks and verifies them on disk via openpyxl."""

    HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
    YELLOW_FILL = PatternFill(start_color="FFF59D", end_color="FFF59D", fill_type="solid")
    PASS_FILL = PatternFill(start_color="C8E6C9", end_color="C8E6C9", fill_type="solid")
    FAIL_FILL = PatternFill(start_color="FFCDD2", end_color="FFCDD2", fill_type="solid")

    def export_all(
        self,
        pdf_stem: str,
        output_dir: Path,
        current_voters: List[Dict[str, Any]],
        deleted_voters: List[Dict[str, Any]],
        all_records: List[Dict[str, Any]],
        correction_logs: List[Dict[str, Any]],
        reconciliation: Dict[str, Any],
        pages_audit: Optional[List[Dict[str, Any]]] = None,
        audit_history: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = "".join(c if (c.isalnum() or c in "-_") else "_" for c in pdf_stem).strip("_") or "roll"

        voters_path = out_dir / f"{safe_stem}_voters.xlsx"
        report_path = out_dir / f"{safe_stem}_report.xlsx"

        self._write_voters_workbook(voters_path, current_voters)
        self._write_report_workbook(
            report_path=report_path,
            current_voters=current_voters,
            deleted_voters=deleted_voters,
            all_records=all_records,
            correction_logs=correction_logs,
            reconciliation=reconciliation,
            pages_audit=pages_audit or [],
            audit_history=audit_history or [],
        )
        verification = self.verify_exported_workbooks(
            voters_path=voters_path,
            report_path=report_path,
            expected_current=current_voters,
            expected_deleted=deleted_voters,
        )
        return {
            "voters_xlsx": str(voters_path),
            "report_xlsx": str(report_path),
            "roundtrip_verification": verification,
        }

    def _style_headers(self, ws, headers: List[str]):
        ws.append(headers)
        for col_i in range(1, len(headers) + 1):
            c = ws.cell(1, col_i)
            c.fill = self.HEADER_FILL
            c.font = self.HEADER_FONT
            c.alignment = Alignment(horizontal="center", vertical="center")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{openpyxl.utils.get_column_letter(len(headers))}1"

    def _write_voters_workbook(self, path: Path, current_voters: List[Dict[str, Any]]) -> None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Voters"
        self._style_headers(ws, list(VOTER_COLUMNS))

        for row_idx, rec in enumerate(current_voters, start=2):
            ser_val = int(rec["serial_no"]) if str(rec.get("serial_no", "")).isdigit() else (rec.get("serial_no") or None)
            age_val = int(rec["age"]) if str(rec.get("age", "")).isdigit() else (rec.get("age") if rec.get("age") not in ("", None) else None)
            father_val = "" if rec.get("relation_type", "Father") != "Father" else str(rec.get("father_name") or "")

            vals = [
                ser_val,
                str(rec.get("voter_id") or ""),
                str(rec.get("name") or ""),
                father_val,
                str(rec.get("house_no") or ""),
                age_val,
                str(rec.get("gender") or ""),
            ]
            fstat = rec.get("field_statuses") or {}
            for col_i, col_name in enumerate(VOTER_COLUMNS, start=1):
                cell = ws.cell(row_idx, col_i, vals[col_i - 1])
                if col_name in ("Voter ID", "House No"):
                    cell.number_format = "@"
                if fstat.get(col_name) in ("NEEDS_REVIEW", "MISSING", "INVALID"):
                    cell.fill = self.YELLOW_FILL

        widths = [11, 16, 26, 26, 15, 8, 13]
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        wb.save(str(path))

    def _write_report_workbook(
        self,
        report_path: Path,
        current_voters: List[Dict[str, Any]],
        deleted_voters: List[Dict[str, Any]],
        all_records: List[Dict[str, Any]],
        correction_logs: List[Dict[str, Any]],
        reconciliation: Dict[str, Any],
        pages_audit: List[Dict[str, Any]],
        audit_history: List[Dict[str, Any]],
    ) -> None:
        wb = openpyxl.Workbook()

        # 1. Count Checks
        ws_chk = wb.active
        ws_chk.title = "Count Checks"
        ws_chk.append(["Verification Verdict", reconciliation.get("verdict", "UNCONFIRMED")])
        ws_chk["B1"].fill = self.PASS_FILL if reconciliation.get("verdict") == "VERIFIED" else self.FAIL_FILL
        ws_chk["B1"].font = Font(bold=True)
        ws_chk.append(["Pages Involved", str(reconciliation.get("pages_involved", []))])
        ws_chk.append([])
        ws_chk.append(["Check", "Expected", "Actual", "Passed"])
        for cp in reconciliation.get("checks", []):
            ws_chk.append([cp["check"], str(cp["expected"]), str(cp["actual"]), "PASS" if cp["passed"] else "FAIL"])
            ws_chk.cell(ws_chk.max_row, 4).fill = self.PASS_FILL if cp["passed"] else self.FAIL_FILL

        # 2. Doubtful Cells (with embedded cropped card PNG images)
        ws_dbl = wb.create_sheet("Doubtful Cells")
        self._style_headers(ws_dbl, ["Page", "Card", "Serial No", "Column", "Status", "Excel Value", "Alternatives", "Card Crop"])
        ws_dbl.column_dimensions["G"].width = 36
        ws_dbl.column_dimensions["H"].width = 26
        for r in current_voters:
            fstat = r.get("field_statuses") or {}
            fevid = r.get("field_evidence") or {}
            for col in VOTER_COLUMNS:
                st = fstat.get(col)
                if st in ("NEEDS_REVIEW", "MISSING", "INVALID"):
                    val_attr = {"Serial No": "serial_no", "Voter ID": "voter_id", "Name": "name", "Father Name": "father_name", "House No": "house_no", "Age": "age", "Gender": "gender"}[col]
                    alts = fevid.get(col, {}).get("alternatives", [])
                    ws_dbl.append([r.get("page_no"), r.get("card_index"), r.get("serial_no", ""), col, st, str(r.get(val_attr) or ""), " | ".join(str(a) for a in alts), ""])
                    row_num = ws_dbl.max_row
                    ws_dbl.cell(row_num, 5).fill = self.YELLOW_FILL
                    cpath = r.get("crop_image_path")
                    if cpath and Path(cpath).exists():
                        try:
                            with Image.open(cpath) as im:
                                w, h = im.size
                            scale = min(180.0 / max(1, w), 85.0 / max(1, h), 1.0)
                            xl_img = XLImage(str(cpath))
                            xl_img.width = max(40, int(w * scale))
                            xl_img.height = max(25, int(h * scale))
                            ws_dbl.row_dimensions[row_num].height = max(68, xl_img.height + 6)
                            ws_dbl.add_image(xl_img, f"H{row_num}")
                        except Exception:
                            pass

        # 3. Deleted Entries
        ws_del = wb.create_sheet("Deleted Entries")
        self._style_headers(ws_del, ["Page", "Card", "Serial No", "Voter ID", "Name", "Deletion Code", "Change History"])
        for d in deleted_voters:
            ws_del.append([
                d.get("page_no"), d.get("card_index"), d.get("serial_no", ""), d.get("voter_id", ""),
                d.get("name", ""), d.get("deletion_code", ""), str(d.get("change_history", [])),
            ])

        # 4. Other Relations
        ws_rel = wb.create_sheet("Other Relations")
        self._style_headers(ws_rel, ["Page", "Card", "Serial No", "Voter ID", "Name", "Relation Type", "Relative Name"])
        for r in all_records:
            rt = r.get("relation_type", "Father")
            if rt != "Father":
                ws_rel.append([r.get("page_no"), r.get("card_index"), r.get("serial_no", ""), r.get("voter_id", ""), r.get("name", ""), rt, r.get("relative_name", "")])

        # 5. Corrections
        ws_cor = wb.create_sheet("Corrections")
        self._style_headers(ws_cor, ["Status", "Source Page", "Card", "Serial No", "Voter ID", "Field", "Before", "After", "Note"])
        for cl in correction_logs:
            ws_cor.append([cl.get("status"), cl.get("source_page"), cl.get("card_index"), cl.get("serial_no"), cl.get("voter_id"), cl.get("field"), cl.get("before"), cl.get("after"), cl.get("note")])

        # 6. Failed Pages
        ws_pg = wb.create_sheet("Failed Pages")
        self._style_headers(ws_pg, ["Page", "Page Type", "Status", "Duplicate Of", "Out Of Order", "Blank", "Damaged", "Rotation", "Error / Evidence"])
        for pa in pages_audit:
            if pa.get("status") in ("FAILED", "REVIEW") or pa.get("is_blank") or pa.get("is_damaged") or pa.get("is_duplicate_of") or pa.get("is_out_of_order") or pa.get("page_type") == "UNKNOWN":
                ws_pg.append([
                    pa.get("page_no"), pa.get("page_type"), pa.get("status"), pa.get("is_duplicate_of"),
                    bool(pa.get("is_out_of_order")), bool(pa.get("is_blank")), bool(pa.get("is_damaged")),
                    pa.get("rotation_deg"), pa.get("error") or pa.get("evidence"),
                ])

        # 7. Duplicates
        ws_dup = wb.create_sheet("Duplicates")
        self._style_headers(ws_dup, ["Category", "Identifier", "Count / Details"])
        for epic, cnt in reconciliation.get("duplicate_epics", {}).items():
            ws_dup.append(["Current Voter EPIC", epic, cnt])
        for sec, dups in reconciliation.get("section_serial_duplicates", {}).items():
            ws_dup.append(["Section Serial Repeat", sec, str(dups)])

        # 8. Audit History
        ws_aud = wb.create_sheet("Audit History")
        self._style_headers(ws_aud, ["Voter UID", "Serial No", "Voter ID", "Lifecycle State", "Overall Status", "History Events / Actor"])
        for r in all_records:
            ws_aud.append([r.get("voter_uid", ""), r.get("serial_no", ""), r.get("voter_id", ""), r.get("lifecycle_state", ""), r.get("overall_status", ""), str(r.get("change_history", []))])
        for ev in audit_history:
            ws_aud.append([ev.get("voter_uid", ""), "", "", ev.get("action", ""), ev.get("actor", ""), f"{ev.get('field_name')}: {ev.get('before_value')} -> {ev.get('after_value')} ({ev.get('note')})"])

        wb.save(str(report_path))

    @staticmethod
    def verify_exported_workbooks(
        voters_path: Path,
        report_path: Path,
        expected_current: List[Dict[str, Any]],
        expected_deleted: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Reopen both workbooks via openpyxl and confirm headers, row counts, text formatting, and cell integrity."""
        vwb = openpyxl.load_workbook(str(voters_path))
        if "Voters" not in vwb.sheetnames or len(vwb.sheetnames) != 1:
            raise ExportVerificationError(f"Expected single 'Voters' sheet, got {vwb.sheetnames}")
        vws = vwb["Voters"]
        headers = [vws.cell(1, c).value for c in range(1, vws.max_column + 1)]
        if tuple(headers) != VOTER_COLUMNS:
            raise ExportVerificationError(f"Column header mismatch: {headers}")

        reopened_rows = vws.max_row - 1
        if reopened_rows != len(expected_current):
            raise ExportVerificationError(f"Row count mismatch: excel={reopened_rows} vs expected={len(expected_current)}")

        for offset, rec in enumerate(expected_current, start=2):
            epic_cell = vws.cell(offset, 2)
            house_cell = vws.cell(offset, 5)
            if epic_cell.number_format != "@" or house_cell.number_format != "@":
                raise ExportVerificationError(f"Row {offset}: Voter ID or House No is not formatted as text ('@')")
            if str(epic_cell.value or "") != str(rec.get("voter_id") or ""):
                raise ExportVerificationError(f"Row {offset}: Voter ID mismatch after save/reopen")
            if str(house_cell.value or "") != str(rec.get("house_no") or ""):
                raise ExportVerificationError(f"Row {offset}: House No mismatch after save/reopen")
        vwb.close()

        rwb = openpyxl.load_workbook(str(report_path))
        required_sheets = {
            "Count Checks", "Doubtful Cells", "Deleted Entries", "Other Relations",
            "Corrections", "Failed Pages", "Duplicates", "Audit History",
        }
        missing_sheets = required_sheets - set(rwb.sheetnames)
        if missing_sheets:
            raise ExportVerificationError(f"Report missing sheets: {missing_sheets}")
        del_rows = rwb["Deleted Entries"].max_row - 1
        if del_rows != len(expected_deleted):
            raise ExportVerificationError(f"Deleted Entries count mismatch: {del_rows} vs {len(expected_deleted)}")
        rwb.close()

        return {
            "verified": True,
            "voters_rows": reopened_rows,
            "deleted_rows": del_rows,
            "report_sheets": list(required_sheets),
        }
