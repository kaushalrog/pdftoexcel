"""Step 5 & Orchestrator: Controlled Reverse Cross-Verification Agent producing voters_verified.xlsx & verification_report.xlsx."""

from collections import Counter
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from PIL import Image

from src.cross_verifier_agent.cell_reader import run_cell_reverification_loop
from src.cross_verifier_agent.models import (
    CellChangeRecord,
    HumanQueueEntry,
    PageRecoveryRecord,
    WorkListReport,
)
from src.cross_verifier_agent.recovery import run_page_and_card_recovery
from src.cross_verifier_agent.tools import CrossVerificationTools
from src.cross_verifier_agent.worklist import build_work_list
from src.excel_exporter import ExcelExporter, VOTERS_HEADERS
from src.voter_id_validator import VoterIDValidator


_STYLE_EXPORTER = ExcelExporter()
HEADER_FILL = _STYLE_EXPORTER.header_fill
HEADER_FONT = _STYLE_EXPORTER.header_font
YELLOW_FILL = _STYLE_EXPORTER.yellow_fill
_PASS_FONT = Font(color="065F46", bold=True)
_FAIL_FONT = Font(color="991B1B", bold=True)
_INFO_FONT = Font(color="1E40AF", bold=True)


def _clean_val(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _write_and_verify_voters_verified(
    rows: List[Dict[str, Any]],
    human_queue: List[HumanQueueEntry],
    output_path: Path,
) -> Path:
    """Write strictly 7-column voters_verified.xlsx sorted by Serial No with '@' text format and yellow highlights."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Sort ascending by printed integer serial first, non-numeric / missing after
    ordered = sorted(
        rows,
        key=lambda r: (
            0 if str(r.get("Serial No", "")).isdigit() else 1,
            int(r["Serial No"]) if str(r.get("Serial No", "")).isdigit() else 9999999,
            r.get("excel_row", 9999999),
        ),
    )

    hq_by_xl_col = {(h.excel_row, h.column_name) for h in human_queue if h.excel_row is not None}
    hq_by_ser_col = {(h.serial_no, h.column_name) for h in human_queue if h.serial_no}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Voters"
    ws.freeze_panes = "A2"

    for col_idx, header in enumerate(VOTERS_HEADERS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for out_idx, row in enumerate(ordered, start=2):
        orig_xl = row.get("excel_row")
        ser_s = _clean_val(row.get("Serial No"))
        epic_s = _clean_val(row.get("Voter ID"))
        age_s = _clean_val(row.get("Age"))

        vals = [
            int(ser_s) if ser_s.isdigit() else (ser_s or ""),
            epic_s,
            _clean_val(row.get("Name")),
            _clean_val(row.get("Father Name")),
            _clean_val(row.get("House No")),
            int(age_s) if age_s.isdigit() else (age_s or ""),
            _clean_val(row.get("Gender")),
        ]
        for col_idx, (col_name, val) in enumerate(zip(VOTERS_HEADERS, vals), start=1):
            c = ws.cell(row=out_idx, column=col_idx, value=val if val != "" else None)
            if col_name in ("Voter ID", "House No"):
                c.number_format = "@"
                if val is not None and val != "":
                    c.value = str(val)
            if (orig_xl, col_name) in hq_by_xl_col or (ser_s and (ser_s, col_name) in hq_by_ser_col):
                c.fill = YELLOW_FILL

    widths = {"A": 11, "B": 16, "C": 28, "D": 28, "E": 16, "F": 9, "G": 14}
    for col_letter, w in widths.items():
        ws.column_dimensions[col_letter].width = w
    ws.auto_filter.ref = f"A1:G{max(2, len(ordered) + 1)}"

    wb.save(str(output_path))
    wb.close()
    return output_path


def reconcile_reopened_excel(
    voters_verified_path: Path,
    context: Dict[str, Any],
    work_list_before: WorkListReport,
    human_queue: List[HumanQueueEntry],
    recovery_logs: List[PageRecoveryRecord],
    valid_genders: Dict[str, str],
) -> Dict[str, Any]:
    """
    Loop Step 8 (`reconcile`): Reopen voters_verified.xlsx directly from disk via openpyxl,
    verify format, column schema, blanks, serial sequence, EPIC uniqueness, gender/age validity,
    and Roll Summary counts, returning VERIFIED / NOT VERIFIED / UNCONFIRMED + check list.
    """
    wb = openpyxl.load_workbook(str(voters_verified_path))
    assert wb.sheetnames == ["Voters"], f"Expected ['Voters'], got {wb.sheetnames}"
    ws = wb["Voters"]
    headers = [ws.cell(1, c).value for c in range(1, 8)]
    assert tuple(headers) == tuple(VOTERS_HEADERS), f"Unexpected headers {headers}"

    non_father_serials: Set[str] = set(context.get("non_father_serials", set()))
    non_father_epics: Set[str] = set(context.get("non_father_epics", set()))
    deleted_serials: Set[int] = set(context.get("deleted_serials", set()))
    summary_expected: Dict[str, Optional[int]] = context.get("summary_expected") or {}

    epic_validator = VoterIDValidator()
    active_serials: List[int] = []
    active_epics: List[str] = []
    gender_counts: Counter = Counter()
    blank_after = 0
    yellow_after = 0
    invalid_epic = 0
    invalid_age = 0
    invalid_gender = 0
    bad_text_fmt = 0
    total_active = 0

    for r_idx in range(2, ws.max_row + 1):
        vals = [ws.cell(r_idx, c).value for c in range(1, 8)]
        if not any(v is not None and str(v).strip() != "" for v in vals):
            continue
        total_active += 1
        ser_s = _clean_val(vals[0])
        epic_s = _clean_val(vals[1])
        age_s = _clean_val(vals[5])
        gen_s = _clean_val(vals[6])

        for c_i in (2, 5):
            if ws.cell(r_idx, c_i).number_format != "@":
                bad_text_fmt += 1
        for c_i in range(1, 8):
            cell = ws.cell(r_idx, c_i)
            if cell.fill and cell.fill.start_color and str(cell.fill.start_color.rgb).endswith("FFFF00"):
                yellow_after += 1

        is_nf = (ser_s in non_father_serials) or (epic_s in non_father_epics)
        for col_name, v in zip(VOTERS_HEADERS, vals):
            if col_name == "Father Name" and is_nf:
                continue
            if _clean_val(v) == "":
                blank_after += 1

        if ser_s.isdigit():
            active_serials.append(int(ser_s))
        if epic_s:
            active_epics.append(epic_s)
            ok_e, _, _ = epic_validator.validate_epic(epic_s)
            if not ok_e:
                invalid_epic += 1
        if not age_s.isdigit() or not (18 <= int(age_s) <= 120):
            invalid_age += 1
        canon_g = valid_genders.get(gen_s.lower())
        if canon_g:
            gender_counts[canon_g] += 1
        else:
            invalid_gender += 1
    wb.close()

    all_serials = active_serials + sorted(deleted_serials)
    serial_cnt = Counter(all_serials)
    dup_serials = sorted(s for s, c in serial_cnt.items() if c > 1)

    mother_exp = summary_expected.get("Mother Roll Total")
    add_exp = summary_expected.get("Additions Total") or 0
    del_exp = summary_expected.get("Deletions Total")
    exp_max = (mother_exp + add_exp) if mother_exp else max(all_serials or [0])

    missing_after = sorted(set(range(1, exp_max + 1)) - set(all_serials)) if exp_max > 0 else []
    out_range_after = sorted(s for s in all_serials if s < 1 or (exp_max > 0 and s > exp_max))
    dup_epics = [e for e, c in Counter(active_epics).items() if c > 1]

    net_m = gender_counts.get("Male", 0)
    net_f = gender_counts.get("Female", 0)
    net_t = gender_counts.get("Third Gender", 0)

    summary_available = summary_expected.get("Net Total Electors") is not None
    summary_matches = True
    summary_diffs = []
    if summary_available:
        for key, got in [
            ("Deletions Total", len(context.get("deleted_rows", []))),
            ("Net Male", net_m),
            ("Net Female", net_f),
            ("Net Third Gender", net_t),
            ("Net Total Electors", total_active),
        ]:
            exp_val = summary_expected.get(key)
            if exp_val is not None and exp_val != got:
                summary_matches = False
                summary_diffs.append(f"{key}: exp={exp_val} got={got}")

    checks = [
        {
            "check": "Workbook Structure & Text Format (@)",
            "result": "PASS" if bad_text_fmt == 0 else "FAIL",
            "details": f"Voters sheet 7 cols verified; non-text EPIC/House cells={bad_text_fmt}",
        },
        {
            "check": "Serial Continuity (No Gaps, Repeats, or Out-of-Range)",
            "result": "PASS" if (not missing_after and not dup_serials and not out_range_after) else "FAIL",
            "details": f"missing={missing_after}, dup={dup_serials}, out_of_range={out_range_after}",
        },
        {
            "check": "EPIC Format & Uniqueness (Active Voters)",
            "result": "PASS" if (invalid_epic == 0 and not dup_epics) else "FAIL",
            "details": f"invalid_epic={invalid_epic}, duplicate_epic={len(dup_epics)}",
        },
        {
            "check": "Age (18-120) & Printed Gender Validity",
            "result": "PASS" if (invalid_age == 0 and invalid_gender == 0) else "FAIL",
            "details": f"invalid_age={invalid_age}, invalid_gender={invalid_gender}",
        },
        {
            "check": "Human Review Queue Cleared",
            "result": "PASS" if (len(human_queue) == 0 and blank_after == 0) else "FAIL",
            "details": f"human_queue={len(human_queue)}, blanks_remaining={blank_after}",
        },
        {
            "check": "Summary Page Totals Match",
            "result": "UNCONFIRMED" if not summary_available else ("PASS" if summary_matches else "FAIL"),
            "details": "Summary unavailable" if not summary_available else ("Matched cleanly" if summary_matches else "; ".join(summary_diffs)),
        },
    ]

    all_hard_pass = all(c["result"] == "PASS" for c in checks[:5])
    if not summary_available:
        verdict = "UNCONFIRMED" if all_hard_pass else "NOT VERIFIED"
    elif all_hard_pass and summary_matches:
        verdict = "VERIFIED"
    else:
        verdict = "NOT VERIFIED"

    failing_pages = sorted({h.page_no for h in human_queue if h.page_no is not None})
    return {
        "verdict": verdict,
        "failing_pages": failing_pages,
        "active_rows": total_active,
        "deleted_rows": len(context.get("deleted_rows", [])),
        "blank_cells_before": work_list_before.blank_non_father_cells,
        "blank_cells_after": blank_after,
        "missing_rows_before": len(work_list_before.missing_serials),
        "missing_rows_after": len(missing_after),
        "missing_serials_after": missing_after,
        "yellow_cells_after": yellow_after,
        "extracted_counts": {
            "Deletions Total": len(context.get("deleted_rows", [])),
            "Net Male": net_m,
            "Net Female": net_f,
            "Net Third Gender": net_t,
            "Net Total Electors": total_active,
        },
        "summary_expected": summary_expected,
        "checks": checks,
    }


def export_verification_report(
    report_path: Path,
    reconcile_res: Dict[str, Any],
    changes: List[CellChangeRecord],
    human_queue: List[HumanQueueEntry],
    recovery_logs: List[PageRecoveryRecord],
    deleted_rows: List[Dict[str, Any]],
    context: Dict[str, Any],
    orig_report_path: Optional[Path] = None,
) -> Path:
    """Write complete verification_report.xlsx for the Reverse Cross-Verification Agent."""
    wb = openpyxl.Workbook()
    ws_s = wb.active
    ws_s.title = "Summary & Checks"

    meta_rows = [
        ("Verification Status", reconcile_res["verdict"], "Failing Pages", ", ".join(map(str, reconcile_res["failing_pages"])) or "None"),
        ("Active Rows in voters_verified.xlsx", reconcile_res["active_rows"], "Deleted Entries Excluded", reconcile_res["deleted_rows"]),
        ("Missing Rows / Serials (Before -> After)", f"{reconcile_res['missing_rows_before']} -> {reconcile_res['missing_rows_after']}", "Remaining Missing Serials", str(reconcile_res["missing_serials_after"])),
        ("Blank Non-Father Cells (Before -> After)", f"{reconcile_res['blank_cells_before']} -> {reconcile_res['blank_cells_after']}", "Yellow Highlighted Cells After", reconcile_res["yellow_cells_after"]),
        ("Cells Updated by Agent", sum(1 for c in changes if c.status == "UPDATED"), "Sent to Human Review Queue", len(human_queue)),
        ("Human-Protected Cells Preserved", sum(1 for c in changes if c.status == "KEPT_HUMAN"), "Pages Recovered / Re-Scanned", len(recovery_logs)),
    ]
    for r_i, row in enumerate(meta_rows, start=1):
        for c_i, val in enumerate(row, start=1):
            c = ws_s.cell(r_i, c_i, val)
            if c_i in (1, 3):
                c.font = Font(bold=True)
            if r_i == 1 and c_i == 2:
                c.font = _PASS_FONT if val == "VERIFIED" else _FAIL_FONT

    row_ptr = len(meta_rows) + 2
    ws_s.cell(row_ptr, 1, "Check").font = HEADER_FONT
    ws_s.cell(row_ptr, 1).fill = HEADER_FILL
    ws_s.cell(row_ptr, 2, "Result").font = HEADER_FONT
    ws_s.cell(row_ptr, 2).fill = HEADER_FILL
    ws_s.cell(row_ptr, 3, "Details").font = HEADER_FONT
    ws_s.cell(row_ptr, 3).fill = HEADER_FILL
    for chk in reconcile_res["checks"]:
        row_ptr += 1
        ws_s.cell(row_ptr, 1, chk["check"])
        rc = ws_s.cell(row_ptr, 2, chk["result"])
        rc.font = _PASS_FONT if chk["result"] == "PASS" else (_INFO_FONT if chk["result"] == "UNCONFIRMED" else _FAIL_FONT)
        ws_s.cell(row_ptr, 3, chk["details"])

    row_ptr += 2
    for c_i, h in enumerate(["Summary Metric", "Roll Summary Expected", "Verified Workbook Extracted", "Match?"], start=1):
        hc = ws_s.cell(row_ptr, c_i, h)
        hc.fill = HEADER_FILL
        hc.font = HEADER_FONT
    for metric in ("Deletions Total", "Net Male", "Net Female", "Net Third Gender", "Net Total Electors"):
        row_ptr += 1
        exp_v = reconcile_res["summary_expected"].get(metric)
        got_v = reconcile_res["extracted_counts"].get(metric)
        m_str = "N/A" if exp_v is None else ("PASS" if exp_v == got_v else "FAIL")
        ws_s.cell(row_ptr, 1, metric)
        ws_s.cell(row_ptr, 2, exp_v if exp_v is not None else "N/A")
        ws_s.cell(row_ptr, 3, got_v)
        mc = ws_s.cell(row_ptr, 4, m_str)
        mc.font = _PASS_FONT if m_str == "PASS" else (_INFO_FONT if m_str == "N/A" else _FAIL_FONT)

    ws_s.column_dimensions["A"].width = 44
    ws_s.column_dimensions["B"].width = 24
    ws_s.column_dimensions["C"].width = 42
    ws_s.column_dimensions["D"].width = 22

    # Sheet 2: Changes Log (with card crop image path + method)
    ws_c = wb.create_sheet("Changes Log")
    c_headers = ["Item ID", "Page", "Card", "Serial No", "Column", "Old Value", "New Value", "Method", "Attempt #", "Status", "Agreement Reads", "Card Crop"]
    for i, h in enumerate(c_headers, start=1):
        cell = ws_c.cell(1, i, h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for r_i, chg in enumerate(changes, start=2):
        vals = [chg.item_id, chg.page_no, chg.card_index, chg.serial_no, chg.column_name, chg.old_value, chg.new_value, chg.method, chg.attempt_no, chg.status, chg.agreement_reads, ""]
        for c_i, val in enumerate(vals, start=1):
            cell = ws_c.cell(r_i, c_i, val)
            if c_i in (6, 7):
                cell.number_format = "@"
        if chg.card_crop_path and Path(chg.card_crop_path).exists():
            ws_c.cell(r_i, 12, Path(chg.card_crop_path).name)
    for letter, w in [("A", 14), ("B", 8), ("C", 8), ("D", 11), ("E", 14), ("F", 22), ("G", 22), ("H", 28), ("I", 10), ("J", 12), ("K", 42), ("L", 20)]:
        ws_c.column_dimensions[letter].width = w

    # Sheet 3: Human Review Queue (with embedded card images!)
    ws_h = wb.create_sheet("Human Review Queue")
    h_headers = ["Item ID", "Page", "Card", "Serial No", "Column", "Excel Value", "Attempts", "Reason", "All OCR Readings", "Card Image"]
    for i, h in enumerate(h_headers, start=1):
        cell = ws_h.cell(1, i, h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for r_i, hq in enumerate(human_queue, start=2):
        vals = [hq.item_id, hq.page_no, hq.card_index, hq.serial_no, hq.column_name, hq.excel_value, hq.attempts_made, hq.reason, hq.all_readings, ""]
        for c_i, val in enumerate(vals, start=1):
            ws_h.cell(r_i, c_i, val)
        if hq.card_crop_path and Path(hq.card_crop_path).exists():
            ExcelExporter._embed_card_image(ws_h, r_i, "J", None, hq.card_crop_path)
    for letter, w in [("A", 14), ("B", 8), ("C", 8), ("D", 11), ("E", 14), ("F", 20), ("G", 9), ("H", 38), ("I", 45), ("J", 36)]:
        ws_h.column_dimensions[letter].width = w

    # Sheet 4: Page & Card Recovery
    ws_p = wb.create_sheet("Page & Card Recovery")
    for i, h in enumerate(["Page", "Issue", "Action", "Cards Before", "Cards After", "Recovered Serials", "Note"], start=1):
        c = ws_p.cell(1, i, h)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
    for r_i, pr in enumerate(recovery_logs, start=2):
        for c_i, val in enumerate([pr.page_no, pr.issue, pr.action, pr.cards_before, pr.cards_after, str(pr.recovered_serials), pr.note], start=1):
            ws_p.cell(r_i, c_i, val)

    # Preserve Deleted Entries, Non-Father Relations, and Page & Supplement Log cleanly when present
    if orig_report_path and orig_report_path.exists():
        orig_wb = openpyxl.load_workbook(str(orig_report_path), read_only=True)
        for sheet_name in ("Deleted Entries", "Non-Father Relations", "Non-Father Relations (N/A Blank)", "Page & Supplement Log"):
            if sheet_name in orig_wb.sheetnames:
                dest_ws = wb.create_sheet(sheet_name)
                for r_i, row in enumerate(orig_wb[sheet_name].iter_rows(values_only=True), start=1):
                    for c_i, val in enumerate(row, start=1):
                        cell = dest_ws.cell(r_i, c_i, val)
                        if r_i == 1:
                            cell.fill = HEADER_FILL
                            cell.font = HEADER_FONT
        orig_wb.close()
    else:
        ws_d = wb.create_sheet("Deleted Entries")
        ws_d.append(["Page", "Card", "Serial No", "Voter ID", "Crop"])
        for dr in deleted_rows:
            ws_d.append([dr.get("page_no"), dr.get("card_index"), dr.get("serial_no"), dr.get("voter_id"), dr.get("crop_image_path")])
        ws_nf = wb.create_sheet("Non-Father Relations (N/A Blank)")
        ws_nf.append(["Serial No"])
        for s in sorted(context.get("non_father_serials", set())):
            ws_nf.append([s])
        if context.get("page_logs_by_no"):
            ws_pl = wb.create_sheet("Page & Supplement Log")
            for c_i, h in enumerate(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"], start=1):
                c = ws_pl.cell(1, c_i, h)
                c.fill = HEADER_FILL
                c.font = HEADER_FONT
            for r_i, pno in enumerate(sorted(context["page_logs_by_no"]), start=2):
                pl = context["page_logs_by_no"][pno]
                for c_i, v in enumerate([pl.get("page_no"), pl.get("page_type"), pl.get("card_count"), pl.get("skew_angle"), pl.get("note")], start=1):
                    ws_pl.cell(r_i, c_i, v)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(report_path))
    wb.close()
    return report_path


class ReverseCrossVerificationAgent:
    """
    Controlled Python Reverse Cross-Verification Agent (Steps 1-5):
    Re-reads failing/incomplete/suspect rows directly from the original PDF page,
    recovers skipped pages/cards, runs 5-attempt OCR + optional VLM tie-break loop,
    protects human-verified edits, writes voters_verified.xlsx + verification_report.xlsx,
    and reopens the workbook to reconcile final status.
    """

    def __init__(
        self,
        labels_config_path: Optional[Path] = None,
        vision_callable: Optional[Callable[[Image.Image, str, List[str]], Optional[str]]] = None,
        enable_vision_model: bool = False,
    ):
        self.tools = CrossVerificationTools(
            labels_config_path=labels_config_path,
            vision_callable=vision_callable,
        )
        self.enable_vision_model = enable_vision_model

    def run(
        self,
        pdf_path: Path,
        voters_xlsx_path: Path,
        output_dir: Optional[Path] = None,
        report_xlsx_path: Optional[Path] = None,
        human_protected_keys: Optional[Set[Tuple[str, str]]] = None,
        resume: bool = True,
        progress_callback: Optional[Callable[[str, float, str], None]] = None,
    ) -> Dict[str, Any]:
        pdf_path = Path(pdf_path)
        voters_xlsx_path = Path(voters_xlsx_path)
        out_dir = Path(output_dir) if output_dir else voters_xlsx_path.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        orig_report = Path(report_xlsx_path) if report_xlsx_path else (voters_xlsx_path.parent / "verification_report.xlsx")
        crops_dir = out_dir / "crops"
        ckpt_path = (out_dir / "reverse_verify_checkpoint.json") if resume else None

        def emit(stage: str, pct: float, msg: str):
            if progress_callback:
                progress_callback(stage, pct, msg)

        emit("AGENT_STEP1", 10.0, "Building work list from PDF, Excel, and extraction report...")
        work_list_before, context = build_work_list(
            pdf_path=pdf_path,
            voters_xlsx_path=voters_xlsx_path,
            report_xlsx_path=orig_report if orig_report.exists() else None,
            labels_config_path=self.tools.labels_config_path,
            human_protected_keys=human_protected_keys,
        )

        emit("AGENT_STEP2", 25.0, "Recovering missing pages, rotations, and dropped cards...")

        def on_step2_progress(done_cnt: int, total_cnt: int, detail: str):
            pct = round(25.0 + (done_cnt / max(1, total_cnt)) * 29.0, 1)
            emit("AGENT_STEP2", pct, f"Step 2: {detail}")

        rows_after_step2, recovery_logs, _ = run_page_and_card_recovery(
            tools=self.tools,
            pdf_path=pdf_path,
            work_items=work_list_before.items,
            context=context,
            progress_callback=on_step2_progress,
        )

        emit("AGENT_STEP3", 55.0, f"Re-reading {len(work_list_before.items)} flagged/missing items from original PDF...")

        def on_step3_progress(done_cnt: int, total_cnt: int, detail: str):
            pct = round(55.0 + (done_cnt / max(1, total_cnt)) * 29.0, 1)
            emit("AGENT_STEP3", pct, f"Step 3 ({done_cnt}/{total_cnt}): {detail}")

        rows_final, changes, human_queue, loop_stats = run_cell_reverification_loop(
            tools=self.tools,
            pdf_path=pdf_path,
            work_items=work_list_before.items,
            excel_rows=rows_after_step2,
            context=context,
            crops_dir=crops_dir,
            checkpoint_path=ckpt_path,
            enable_vision_model=self.enable_vision_model,
            human_protected_keys=human_protected_keys,
            max_attempts=5,
            progress_callback=on_step3_progress,
        )

        emit("AGENT_STEP5", 85.0, "Writing voters_verified.xlsx & reopening to reconcile...")
        verified_xlsx_path = out_dir / "voters_verified.xlsx"
        _write_and_verify_voters_verified(rows_final, human_queue, verified_xlsx_path)

        reconcile_res = reconcile_reopened_excel(
            voters_verified_path=verified_xlsx_path,
            context=context,
            work_list_before=work_list_before,
            human_queue=human_queue,
            recovery_logs=recovery_logs,
            valid_genders=self.tools.valid_genders,
        )

        final_report_path = out_dir / "verification_report.xlsx"
        export_verification_report(
            report_path=final_report_path,
            reconcile_res=reconcile_res,
            changes=changes,
            human_queue=human_queue,
            recovery_logs=recovery_logs,
            deleted_rows=context.get("deleted_rows", []),
            context=context,
            orig_report_path=orig_report if orig_report.exists() else None,
        )

        emit("COMPLETED", 100.0, f"Reverse cross-verification complete ({reconcile_res['verdict']})")
        return {
            "verdict": reconcile_res["verdict"],
            "voters_verified_path": str(verified_xlsx_path),
            "verification_report_path": str(final_report_path),
            "checkpoint_path": str(ckpt_path) if ckpt_path else None,
            "work_list_before": work_list_before.model_dump(),
            "recovery_logs": [r.model_dump() for r in recovery_logs],
            "changes": [c.model_dump() for c in changes],
            "human_queue": [h.model_dump() for h in human_queue],
            "loop_stats": loop_stats,
            "reconcile": reconcile_res,
        }
