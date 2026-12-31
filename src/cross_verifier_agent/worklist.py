"""Step 1: Work list builder comparing PDF + voters.xlsx + verification_report.xlsx to diagnose every failure."""

from collections import Counter
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple

import fitz
import openpyxl

from src.config import LABELS_CONFIG_PATH, load_labels_config
from src.cross_verifier_agent.models import AgentWorkItem, ProblemCategory, WorkListReport
from src.excel_exporter import VOTERS_HEADERS
from src.voter_id_validator import VoterIDValidator


def _is_yellow_fill(cell) -> bool:
    if not cell or not cell.fill or not cell.fill.start_color:
        return False
    rgb = str(cell.fill.start_color.rgb or "")
    return cell.fill.fill_type == "solid" and rgb.endswith("FFFF00")


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _has_digits_or_stray_symbols(val: str) -> bool:
    v = (val or "").strip()
    if not v:
        return True
    if re.search(r"\d", v):
        return True
    return any(not (ch.isalpha() or ch in (" ", ".", "-", "'")) for ch in v)


def build_work_list(
    pdf_path: Path,
    voters_xlsx_path: Path,
    report_xlsx_path: Optional[Path] = None,
    labels_config_path: Optional[Path] = None,
    human_protected_keys: Optional[Set[Tuple[str, str]]] = None,
) -> Tuple[WorkListReport, Dict[str, Any]]:
    """
    Step 1 tool (`get_work_list`): Compare the PDF, current Excel output, and extraction report
    to enumerate every page issue, missing serial/card, blank/invalid cell, and summary mismatch.
    Returns (WorkListReport, context_dict) for downstream Steps 2-5.
    """
    pdf_path = Path(pdf_path)
    voters_xlsx_path = Path(voters_xlsx_path)
    report_xlsx_path = Path(report_xlsx_path) if report_xlsx_path else (voters_xlsx_path.parent / "verification_report.xlsx")
    labels_cfg = load_labels_config(labels_config_path or LABELS_CONFIG_PATH)
    valid_genders: Set[str] = set()
    for variants in labels_cfg.get("known_genders", {}).values():
        valid_genders.update(v.strip().lower() for v in variants)

    protected = human_protected_keys or set()
    epic_validator = VoterIDValidator()

    # 1. Inspect PDF total pages
    doc = fitz.open(str(pdf_path))
    total_pdf_pages = len(doc)
    doc.close()

    # 2. Load current voters.xlsx
    wb_v = openpyxl.load_workbook(str(voters_xlsx_path))
    ws_v = wb_v["Voters"] if "Voters" in wb_v.sheetnames else wb_v.active
    headers = [ws_v.cell(1, c).value for c in range(1, ws_v.max_column + 1)]
    col_idx = {str(h): idx + 1 for idx, h in enumerate(headers) if h}

    excel_rows: List[Dict[str, Any]] = []
    yellow_cell_coords: Set[Tuple[int, str]] = set()
    for r_i in range(2, ws_v.max_row + 1):
        row_dict: Dict[str, Any] = {"excel_row": r_i}
        has_any = False
        for col_name in VOTERS_HEADERS:
            c_i = col_idx.get(col_name)
            val = ws_v.cell(r_i, c_i).value if c_i else None
            sval = _clean_str(val)
            if sval:
                has_any = True
            row_dict[col_name] = sval
            if c_i and _is_yellow_fill(ws_v.cell(r_i, c_i)):
                yellow_cell_coords.add((r_i, col_name))
        if has_any:
            excel_rows.append(row_dict)
    wb_v.close()

    # 3. Load extraction verification_report.xlsx metadata if available
    page_logs_by_no: Dict[int, Dict[str, Any]] = {}
    doubtful_by_ser_col: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    doubtful_by_epic_col: Dict[Tuple[str, str], Dict[str, Any]] = {}
    deleted_serials: Set[int] = set()
    deleted_rows: List[Dict[str, Any]] = []
    non_father_serials: Set[str] = set()
    non_father_epics: Set[str] = set()
    summary_expected: Dict[str, Optional[int]] = {}
    summary_extracted: Dict[str, Optional[int]] = {}
    has_page_log_sheet = False
    is_agent_report = False

    if report_xlsx_path.exists():
        wb_r = openpyxl.load_workbook(str(report_xlsx_path), read_only=True)
        is_agent_report = ("Human Review Queue" in wb_r.sheetnames) or ("Changes Log" in wb_r.sheetnames)
        if "Page & Supplement Log" in wb_r.sheetnames:
            has_page_log_sheet = True
            for row in list(wb_r["Page & Supplement Log"].iter_rows(values_only=True))[1:]:
                if not row or row[0] is None:
                    continue
                if isinstance(row[0], (int, float)) or str(row[0]).isdigit():
                    pno = int(row[0])
                    page_logs_by_no[pno] = {
                        "page_no": pno,
                        "page_type": str(row[1] or ""),
                        "card_count": int(row[2] or 0) if row[2] is not None else 0,
                        "skew_angle": float(row[3] or 0.0) if row[3] is not None else 0.0,
                        "note": str(row[4] or ""),
                    }
        if "Deleted Entries" in wb_r.sheetnames:
            for row in list(wb_r["Deleted Entries"].iter_rows(values_only=True))[1:]:
                if not row or row[0] is None:
                    continue
                ser_str = _clean_str(row[2])
                if ser_str.isdigit():
                    deleted_serials.add(int(ser_str))
                deleted_rows.append({
                    "page_no": row[0],
                    "card_index": row[1],
                    "serial_no": ser_str,
                    "voter_id": _clean_str(row[3]),
                    "crop_image_path": _clean_str(row[12]) if len(row) > 12 else (_clean_str(row[4]) if len(row) == 5 else ""),
                })
        if "Non-Father Relations" in wb_r.sheetnames:
            for row in list(wb_r["Non-Father Relations"].iter_rows(values_only=True))[1:]:
                if not row or row[0] is None:
                    continue
                s = _clean_str(row[2])
                e = _clean_str(row[3])
                if s:
                    non_father_serials.add(s)
                if e:
                    non_father_epics.add(e)
        elif "Non-Father Relations (N/A Blank)" in wb_r.sheetnames:
            for row in list(wb_r["Non-Father Relations (N/A Blank)"].iter_rows(values_only=True))[1:]:
                if row and row[0] is not None:
                    s = _clean_str(row[0])
                    if s:
                        non_father_serials.add(s)
        if "Doubtful Cells & Crops" in wb_r.sheetnames:
            for row in list(wb_r["Doubtful Cells & Crops"].iter_rows(values_only=True))[1:]:
                if not row or row[0] is None:
                    continue
                ser = _clean_str(row[2])
                col_n = _clean_str(row[3])
                entry = {
                    "page_no": int(row[0]) if str(row[0]).isdigit() else None,
                    "card_index": int(row[1]) if row[1] is not None and str(row[1]).isdigit() else None,
                    "serial_no": ser,
                    "column_name": col_n,
                    "excel_value": _clean_str(row[4]),
                    "all_readings": _clean_str(row[5]),
                    "reason": _clean_str(row[6]),
                    "crop_image_path": _clean_str(row[7]) if len(row) > 7 else "",
                }
                if ser:
                    doubtful_by_ser_col.setdefault((ser, col_n), []).append(entry)
        elif "Human Review Queue" in wb_r.sheetnames:
            for row in list(wb_r["Human Review Queue"].iter_rows(values_only=True))[1:]:
                if not row or row[0] is None:
                    continue
                ser = _clean_str(row[3])
                col_n = _clean_str(row[4])
                entry = {
                    "page_no": int(row[1]) if row[1] is not None and str(row[1]).isdigit() else None,
                    "card_index": int(row[2]) if row[2] is not None and str(row[2]).isdigit() else None,
                    "serial_no": ser,
                    "column_name": col_n,
                    "excel_value": _clean_str(row[5]),
                    "all_readings": _clean_str(row[8]) if len(row) > 8 else "",
                    "reason": _clean_str(row[7]) if len(row) > 7 else "",
                    "crop_image_path": "",
                }
                if ser:
                    doubtful_by_ser_col.setdefault((ser, col_n), []).append(entry)
        if "Summary & Checks" in wb_r.sheetnames:
            in_counts = False
            for row in wb_r["Summary & Checks"].iter_rows(values_only=True):
                if not row or row[0] is None:
                    continue
                k = str(row[0]).strip()
                if k in ("Summary Count Metric", "Summary Metric"):
                    in_counts = True
                    continue
                if in_counts:
                    summary_expected[k] = int(row[1]) if isinstance(row[1], (int, float)) else None
                    summary_extracted[k] = int(row[2]) if isinstance(row[2], (int, float)) else None
        wb_r.close()

    items: List[AgentWorkItem] = []
    pages_with_problems: Set[int] = set()
    item_seq = 0

    def next_id(prefix: str) -> str:
        nonlocal item_seq
        item_seq += 1
        return f"{prefix}_{item_seq:04d}"

    # --- A. Page-level problems (missing/failed/unknown/skewed/too few cards) ---
    voter_page_counts = [
        p["card_count"] for p in page_logs_by_no.values()
        if p["page_type"] in ("VOTER_GRID", "ADDITIONS") and p["card_count"] > 0
    ]
    typical_full_count = max(voter_page_counts) if voter_page_counts else 30

    # Compute section totals vs Summary Page Totals so legitimate section-end pages (e.g. 13/30 cards)
    # are NOT false-flagged when Mother Roll / Additions totals already close without gaps.
    sum_grid_cards = sum(p["card_count"] for p in page_logs_by_no.values() if p["page_type"] == "VOTER_GRID")
    sum_add_cards = sum(p["card_count"] for p in page_logs_by_no.values() if p["page_type"] == "ADDITIONS")
    mother_exp_check = summary_expected.get("Mother Roll Total")
    add_exp_check = summary_expected.get("Additions Total")
    main_roll_shortfall = (mother_exp_check is not None and sum_grid_cards < mother_exp_check)
    add_roll_shortfall = (add_exp_check is not None and sum_add_cards < add_exp_check)

    # Track non-contiguous pages only when page logs are present or Excel itself is empty
    # (prevents spurious full-PDF rescan when reading a Step 5 workbook or standalone voters.xlsx).
    check_pages_range = range(1, total_pdf_pages + 1) if (has_page_log_sheet or not excel_rows) else ()
    for pno in check_pages_range:
        plog = page_logs_by_no.get(pno)
        if plog is None:
            pages_with_problems.add(pno)
            items.append(AgentWorkItem(
                item_id=next_id("PAGE"),
                category=ProblemCategory.PAGE_FAILED_OR_SKIPPED,
                priority=1,
                page_no=pno,
                cause="Page missing from extraction page log; needs render, classify, and card detection",
            ))
            continue

        ptype = plog["page_type"]
        cc = plog["card_count"]
        note_l = plog["note"].lower()
        skew = abs(plog.get("skew_angle", 0.0))

        if ptype == "UNKNOWN" or "error" in note_l or "failed" in note_l:
            pages_with_problems.add(pno)
            items.append(AgentWorkItem(
                item_id=next_id("PAGE"),
                category=ProblemCategory.PAGE_FAILED_OR_SKIPPED,
                priority=1,
                page_no=pno,
                cause=f"Page classified {ptype} ({plog['note'] or 'unprocessed'})",
            ))
        elif ptype == "VOTER_GRID":
            if cc == 0 or (main_roll_shortfall and cc < typical_full_count) or skew > 2.5:
                pages_with_problems.add(pno)
                items.append(AgentWorkItem(
                    item_id=next_id("GRID"),
                    category=ProblemCategory.TOO_FEW_CARDS if (cc == 0 or (main_roll_shortfall and cc < typical_full_count)) else ProblemCategory.PAGE_FAILED_OR_SKIPPED,
                    priority=1,
                    page_no=pno,
                    cause=f"VOTER_GRID page detected {cc}/{typical_full_count} cards (shortfall={main_roll_shortfall}, skew={skew:.2f} deg)",
                ))
        elif ptype == "ADDITIONS" and (cc == 0 or add_roll_shortfall or skew > 2.5):
            pages_with_problems.add(pno)
            items.append(AgentWorkItem(
                item_id=next_id("GRID"),
                category=ProblemCategory.TOO_FEW_CARDS if (cc == 0 or add_roll_shortfall) else ProblemCategory.PAGE_FAILED_OR_SKIPPED,
                priority=1,
                page_no=pno,
                cause=f"ADDITIONS page detected {cc} cards (add_shortfall={add_roll_shortfall}, skew={skew:.2f} deg)",
            ))

    # --- B. Serial sequence & EPIC uniqueness across active + deleted ---
    active_serials = [int(r["Serial No"]) for r in excel_rows if r["Serial No"].isdigit()]
    all_serials = active_serials + sorted(deleted_serials)
    serial_counter = Counter(all_serials)

    mother_exp = summary_expected.get("Mother Roll Total") or 0
    add_exp = summary_expected.get("Additions Total") or 0
    if mother_exp > 0:
        expected_max = max(mother_exp + add_exp, len(excel_rows) + len(deleted_serials))
    else:
        expected_max = max(
            len(excel_rows) + len(deleted_serials),
            max([s for s in all_serials if s <= len(excel_rows) + len(deleted_serials) + 50] or [0]),
        )

    missing_serials = sorted(set(range(1, expected_max + 1)) - set(all_serials)) if expected_max > 0 else []
    duplicate_serials = sorted(s for s, cnt in serial_counter.items() if cnt > 1)
    out_of_range_serials = sorted(s for s in all_serials if s < 1 or (expected_max > 0 and s > expected_max))

    for ms in missing_serials:
        items.append(AgentWorkItem(
            item_id=next_id("SER"),
            category=ProblemCategory.SERIAL_MISSING,
            priority=2,
            serial_no=str(ms),
            cause=f"Serial No {ms} missing from sequence 1..{expected_max} (neither in voters.xlsx nor Deleted Entries)",
        ))

    epic_counter = Counter(r["Voter ID"] for r in excel_rows if r["Voter ID"])
    dup_epics = sorted(e for e, cnt in epic_counter.items() if cnt > 1)

    # --- C. Cell-level blanks, invalids, yellow flags & report entries ---
    seen_cell_keys: Set[Tuple[int, str]] = set()
    blank_non_father_cells = 0

    def add_cell_issue(row_d: Dict[str, Any], col_name: str, cause: str, d_info: Optional[Dict[str, Any]] = None):
        r_no = row_d["excel_row"]
        if (r_no, col_name) in seen_cell_keys:
            return
        ser_s = row_d["Serial No"]
        epic_s = row_d["Voter ID"]
        if (ser_s, col_name) in protected or (epic_s, col_name) in protected:
            return
        seen_cell_keys.add((r_no, col_name))

        pno = d_info.get("page_no") if d_info else None
        cidx = d_info.get("card_index") if d_info else None
        crop_p = d_info.get("crop_image_path") if d_info else None
        readings = d_info.get("all_readings", "") if d_info else ""
        if pno is not None:
            pages_with_problems.add(pno)

        prio = 2 if col_name == "Serial No" else 3
        items.append(AgentWorkItem(
            item_id=next_id("CELL"),
            category=ProblemCategory.CELL_BLANK_OR_INVALID,
            priority=prio,
            page_no=pno,
            card_index=cidx,
            excel_row=r_no,
            serial_no=ser_s,
            column_name=col_name,
            current_value=row_d[col_name],
            cause=cause,
            existing_readings=readings,
            crop_image_path=crop_p or None,
        ))

    # Helper to estimate cumulative card offset per page for exact duplicate-serial matching
    ordered_pages = sorted(p for p in page_logs_by_no if page_logs_by_no[p]["page_type"] in ("VOTER_GRID", "ADDITIONS"))
    page_cum_start: Dict[int, int] = {}
    running_cards = 0
    for pno_k in ordered_pages:
        page_cum_start[pno_k] = running_cards
        running_cards += int(page_logs_by_no[pno_k].get("card_count", 0))

    used_doubtful_ids: Set[int] = set()

    def pick_doubtful_info(row_d: Dict[str, Any], ser_s: str, col_n: str) -> Optional[Dict[str, Any]]:
        if not ser_s:
            return None
        cands = doubtful_by_ser_col.get((ser_s, col_n)) or []
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        approx_pos = int(row_d["excel_row"]) - 1
        best_c = None
        best_dist = 10**9
        for cand in cands:
            if id(cand) in used_doubtful_ids:
                continue
            pno_c = cand.get("page_no") or 1
            cidx_c = cand.get("card_index") or 1
            cand_pos = page_cum_start.get(pno_c, (pno_c - 3) * 30) + cidx_c
            dist = abs(cand_pos - approx_pos)
            if dist < best_dist:
                best_dist = dist
                best_c = cand
        if best_c is None:
            best_c = cands[0]
        used_doubtful_ids.add(id(best_c))
        return best_c

    def infer_page_card_from_neighbors(row_idx_in_list: int, own_ser: str) -> Tuple[Optional[int], Optional[int]]:
        """Locate page/card using reliable serial or median of non-duplicate neighboring serials."""
        if not ordered_pages:
            return None, None
        cands: List[int] = []
        if own_ser.isdigit() and int(own_ser) not in duplicate_serials and int(own_ser) not in out_of_range_serials:
            cands.append(int(own_ser))
        for delta in (-3, -2, -1, 1, 2, 3):
            ni = row_idx_in_list + delta
            if 0 <= ni < len(excel_rows):
                ns = excel_rows[ni].get("Serial No", "")
                if ns.isdigit() and int(ns) not in duplicate_serials and int(ns) not in out_of_range_serials:
                    cands.append(int(ns) - delta)
        if cands:
            cands.sort()
            target_ser = cands[len(cands) // 2]
        else:
            target_ser = row_idx_in_list + 1
        target_ser = max(1, target_ser)
        for pno_k in ordered_pages:
            start_c = page_cum_start[pno_k]
            cc_k = int(page_logs_by_no[pno_k].get("card_count", 0))
            if start_c < target_ser <= start_c + cc_k:
                return pno_k, target_ser - start_c
        return None, None

    for list_idx, row_d in enumerate(excel_rows):
        r_no = row_d["excel_row"]
        ser = row_d["Serial No"]
        epic = row_d["Voter ID"]
        is_non_father = (ser in non_father_serials) or (epic in non_father_epics)

        # Evaluate deterministic field validation first
        for col_name in VOTERS_HEADERS:
            val = row_d[col_name]
            report_d_info = pick_doubtful_info(row_d, ser, col_name)
            loc_info = report_d_info
            if loc_info is None:
                est_p, est_c = infer_page_card_from_neighbors(list_idx, ser)
                if est_p is not None and est_c is not None:
                    loc_info = {"page_no": est_p, "card_index": est_c, "all_readings": "", "reason": "", "crop_image_path": ""}
            is_yellow = (r_no, col_name) in yellow_cell_coords

            if col_name == "Father Name" and is_non_father and val == "":
                # Intentional not-applicable (Husband / Mother / Other), never blank/missing!
                continue

            if val == "":
                blank_non_father_cells += 1
                add_cell_issue(row_d, col_name, report_d_info.get("reason") if report_d_info else "Blank cell", loc_info)
                continue

            if col_name == "Serial No":
                if not val.isdigit() or int(val) in duplicate_serials or int(val) in out_of_range_serials:
                    cause = (
                        report_d_info.get("reason") if report_d_info
                        else (f"Duplicate serial {val}" if val.isdigit() and int(val) in duplicate_serials
                              else f"Serial {val} out of sequence 1..{expected_max}")
                    )
                    add_cell_issue(row_d, col_name, cause, loc_info)
            elif col_name == "Voter ID":
                ok_ep, _, ep_reason = epic_validator.validate_epic(val)
                if not ok_ep or val in dup_epics:
                    add_cell_issue(row_d, col_name, ep_reason or "Duplicate Voter ID", loc_info)
            elif col_name in ("Name", "Father Name"):
                if _has_digits_or_stray_symbols(val):
                    add_cell_issue(row_d, col_name, report_d_info.get("reason") if report_d_info else f"Digits or stray symbols in {col_name}", loc_info)
            elif col_name == "Age":
                if not val.isdigit() or not (18 <= int(val) <= 120):
                    add_cell_issue(row_d, col_name, report_d_info.get("reason") if report_d_info else f"Age '{val}' invalid or outside 18-120", loc_info)
            elif col_name == "Gender":
                if val.strip().lower() not in valid_genders:
                    add_cell_issue(row_d, col_name, report_d_info.get("reason") if report_d_info else f"Invalid printed Gender '{val}'", loc_info)

            if is_yellow or report_d_info is not None:
                add_cell_issue(
                    row_d,
                    col_name,
                    report_d_info.get("reason") if report_d_info else "Highlighted yellow / OCR ambiguity in previous pass",
                    loc_info,
                )

    # Also ensure any Doubtful Cell from report that failed to match by serial still appears in work list
    for (_, col_n), d_list in doubtful_by_ser_col.items():
        for d_info in d_list:
            ser_s = d_info["serial_no"]
            matched_rows = [r for r in excel_rows if r["Serial No"] == ser_s]
            if not matched_rows and (ser_s, col_n) not in protected:
                items.append(AgentWorkItem(
                    item_id=next_id("CELL"),
                    category=ProblemCategory.EXCEL_ROW_SUSPECT,
                    priority=3,
                    page_no=d_info.get("page_no"),
                    card_index=d_info.get("card_index"),
                    serial_no=ser_s,
                    column_name=col_n,
                    current_value=d_info.get("excel_value", ""),
                    cause=d_info.get("reason") or "Reported doubtful cell without serial match in voters.xlsx",
                    existing_readings=d_info.get("all_readings", ""),
                    crop_image_path=d_info.get("crop_image_path") or None,
                ))

    # --- D. Summary count mismatches ---
    for metric in ("Mother Roll Total", "Additions Total", "Deletions Total", "Net Male", "Net Female", "Net Third Gender", "Net Total Electors"):
        exp_v = summary_expected.get(metric)
        ext_v = summary_extracted.get(metric)
        if exp_v is not None and ext_v is not None and exp_v != ext_v:
            items.append(AgentWorkItem(
                item_id=next_id("SUM"),
                category=ProblemCategory.COUNTS_DIFFER_FROM_SUMMARY,
                priority=4,
                cause=f"{metric}: Roll Summary={exp_v} vs Extracted={ext_v} (diff={ext_v - exp_v:+d})",
            ))

    items.sort(key=lambda it: (it.priority, it.page_no or 9999, int(it.serial_no) if (it.serial_no or "").isdigit() else 999999, it.column_name or ""))

    cat_counts = dict(Counter(it.category.value for it in items))
    work_list = WorkListReport(
        pdf_path=str(pdf_path),
        voters_xlsx_path=str(voters_xlsx_path),
        report_xlsx_path=str(report_xlsx_path) if report_xlsx_path.exists() else None,
        total_pdf_pages=total_pdf_pages,
        active_excel_rows=len(excel_rows),
        deleted_rows=len(deleted_rows),
        non_father_rows=len(non_father_serials),
        blank_non_father_cells=blank_non_father_cells,
        yellow_flagged_cells=len(yellow_cell_coords),
        missing_serials=missing_serials,
        duplicate_serials=duplicate_serials,
        out_of_range_serials=out_of_range_serials,
        duplicate_epics=dup_epics,
        pages_with_problems=sorted(pages_with_problems),
        category_counts=cat_counts,
        items=items,
    )

    context = {
        "excel_rows": excel_rows,
        "deleted_rows": deleted_rows,
        "deleted_serials": deleted_serials,
        "non_father_serials": non_father_serials,
        "non_father_epics": non_father_epics,
        "page_logs_by_no": page_logs_by_no,
        "page_cum_start": page_cum_start,
        "summary_expected": summary_expected,
        "summary_extracted": summary_extracted,
        "expected_max_serial": expected_max,
        "valid_genders": valid_genders,
    }
    return work_list, context
