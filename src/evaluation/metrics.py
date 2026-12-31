"""Evaluation metrics for Electoral Roll PDF extraction (CER, WER, per-column accuracy, auto-accept error rate)."""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VOTER_COLUMNS = ("Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender")


def levenshtein_distance(seq_a: Any, seq_b: Any) -> int:
    """Compute exact Levenshtein edit distance for characters or word token lists."""
    n, m = len(seq_a), len(seq_b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        ai = seq_a[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ai == seq_b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[m]


def char_error_rate(pred: Optional[str], truth: Optional[str]) -> float:
    """Character Error Rate = edit_distance(pred, truth) / max(1, len(truth))."""
    p = "" if pred is None else str(pred).strip()
    t = "" if truth is None else str(truth).strip()
    if t == "" and p == "":
        return 0.0
    if t == "":
        return 1.0
    return levenshtein_distance(p, t) / float(len(t))


def word_error_rate(pred: Optional[str], truth: Optional[str]) -> float:
    """Word Error Rate over whitespace-tokenized Unicode words."""
    p_toks = ("" if pred is None else str(pred).strip()).split()
    t_toks = ("" if truth is None else str(truth).strip()).split()
    if not t_toks and not p_toks:
        return 0.0
    if not t_toks:
        return 1.0
    return levenshtein_distance(p_toks, t_toks) / float(len(t_toks))


def normalize_cell_str(col: str, val: Any) -> str:
    """Normalize value strictly by type without altering spelling or lookalike characters."""
    if val is None:
        return ""
    s = str(val).strip()
    if col in ("Serial No", "Age") and s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return re.sub(r"\s+", " ", s)


def load_ground_truth(jsonl_path: Path) -> List[Dict[str, Any]]:
    """Load hand-checked ground truth cards from JSONL."""
    items: List[Dict[str, Any]] = []
    with open(jsonl_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def evaluate_against_ground_truth(
    gt_cards: List[Dict[str, Any]],
    active_rows: List[Dict[str, Any]],
    deleted_rows: Optional[List[Dict[str, Any]]] = None,
    doubtful_cells: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Compare extracted predictions against hand-checked ground truth cards.
    Matches each GT card to extracted output by (page_no, card_index) OR printed Serial No / Voter ID.
    Tracks per-column errors, CER/WER, row exact match, and auto-accept error rate separately.
    """
    deleted_rows = deleted_rows or []
    doubtful_cells = doubtful_cells or []

    # Index active rows by (page_no, card_index), by Serial No, and by Voter ID
    active_by_pos: Dict[Tuple[int, int], Dict[str, Any]] = {}
    active_by_ser: Dict[str, Dict[str, Any]] = {}
    active_by_epic: Dict[str, Dict[str, Any]] = {}
    for row in active_rows:
        pno = row.get("_page_no")
        cidx = row.get("_card_index")
        if pno is not None and cidx is not None:
            active_by_pos[(int(pno), int(cidx))] = row
        s_str = normalize_cell_str("Serial No", row.get("Serial No"))
        if s_str:
            active_by_ser.setdefault(s_str, row)
        e_str = normalize_cell_str("Voter ID", row.get("Voter ID"))
        if e_str:
            active_by_epic.setdefault(e_str, row)

    del_by_pos: Dict[Tuple[int, int], Dict[str, Any]] = {}
    del_by_ser: Dict[str, Dict[str, Any]] = {}
    del_by_epic: Dict[str, Dict[str, Any]] = {}
    for d in deleted_rows:
        pno = d.get("page_no")
        cidx = d.get("card_index")
        if pno is not None and cidx is not None:
            del_by_pos[(int(pno), int(cidx))] = d
        s_str = normalize_cell_str("Serial No", d.get("serial_no"))
        if s_str:
            del_by_ser.setdefault(s_str, d)
        e_str = normalize_cell_str("Voter ID", d.get("voter_id"))
        if e_str:
            del_by_epic.setdefault(e_str, d)

    flagged_lookup = set()
    for dc in doubtful_cells:
        pno = dc.get("page_no")
        col = dc.get("column_name")
        cidx = dc.get("card_index")
        ser = normalize_cell_str("Serial No", dc.get("serial_no"))
        if pno is not None and cidx is not None and col:
            flagged_lookup.add(("pos", int(pno), int(cidx), col))
        if ser and col:
            flagged_lookup.add(("ser", ser, col))

    col_stats: Dict[str, Dict[str, Any]] = {
        col: {
            "total": 0,
            "exact": 0,
            "errors": 0,
            "blanks": 0,
            "flagged": 0,
            "auto_accepted_total": 0,
            "auto_accepted_errors": 0,
            "cer_sum": 0.0,
            "wer_sum": 0.0,
        }
        for col in VOTER_COLUMNS
    }

    status_correct = 0
    total_gt = len(gt_cards)
    matched_cards = 0
    full_row_exact = 0
    active_gt_total = 0
    per_pdf: Dict[str, Dict[str, Any]] = {}

    for gt in gt_cards:
        pdf_name = gt["pdf"]
        pdf_bucket = per_pdf.setdefault(pdf_name, {"total": 0, "matched": 0, "status_ok": 0, "row_exact": 0, "col_errors": {c: 0 for c in VOTER_COLUMNS}})
        pdf_bucket["total"] += 1

        pno = int(gt["page_no"])
        cidx = gt.get("card_index")
        gt_status = gt.get("status", "OK")
        gt_ser = normalize_cell_str("Serial No", gt["Serial No"])
        gt_epic = normalize_cell_str("Voter ID", gt["Voter ID"])

        pred_active = (
            active_by_pos.get((pno, int(cidx))) if cidx is not None else None
        )
        if pred_active is None:
            pred_active = active_by_epic.get(gt_epic) or active_by_ser.get(gt_ser)

        pred_deleted = (
            del_by_pos.get((pno, int(cidx))) if cidx is not None else None
        )
        if pred_deleted is None:
            pred_deleted = del_by_epic.get(gt_epic) or del_by_ser.get(gt_ser)

        if gt_status == "DELETED":
            # Prefer exact page/card positional match or exact serial match so a re-added EPIC later in Supplements
            # does not mask a properly deleted Mother Roll entry on this page/card.
            pos_del = del_by_pos.get((pno, int(cidx))) if cidx is not None else None
            pos_act = active_by_pos.get((pno, int(cidx))) if cidx is not None else None
            ser_del = del_by_ser.get(gt_ser)
            epic_del = del_by_epic.get(gt_epic)
            if pos_del is not None:
                status_correct += 1
                matched_cards += 1
                pdf_bucket["status_ok"] += 1
                pdf_bucket["matched"] += 1
            elif pos_act is not None:
                matched_cards += 1
                pdf_bucket["matched"] += 1
            elif ser_del is not None or epic_del is not None:
                status_correct += 1
                matched_cards += 1
                pdf_bucket["status_ok"] += 1
                pdf_bucket["matched"] += 1
            elif pred_active is not None:
                matched_cards += 1
                pdf_bucket["matched"] += 1
            continue

        # Active voter card evaluation across all 7 Excel columns
        active_gt_total += 1
        if pred_active is None:
            if pred_deleted is not None:
                # Falsely excluded active voter as deleted!
                matched_cards += 1
                pdf_bucket["matched"] += 1
            for col in VOTER_COLUMNS:
                col_stats[col]["total"] += 1
                col_stats[col]["errors"] += 1
                col_stats[col]["blanks"] += 1
                pdf_bucket["col_errors"][col] += 1
            continue

        matched_cards += 1
        status_correct += 1
        pdf_bucket["matched"] += 1
        pdf_bucket["status_ok"] += 1

        row_all_exact = True
        pred_pno = pred_active.get("_page_no", pno)
        pred_cidx = pred_active.get("_card_index", cidx)
        pred_ser = normalize_cell_str("Serial No", pred_active.get("Serial No"))

        for col in VOTER_COLUMNS:
            st = col_stats[col]
            st["total"] += 1
            truth_v = normalize_cell_str(col, gt.get(col, ""))
            # Non-father card: Father Name expected blank (not applicable, not missing)
            if col == "Father Name" and gt.get("relation_type", "Father") != "Father":
                truth_v = ""

            pred_v = normalize_cell_str(col, pred_active.get(col, ""))
            is_flagged = (
                ("pos", int(pred_pno), int(pred_cidx), col) in flagged_lookup
                if pred_cidx is not None
                else False
            ) or (("ser", pred_ser, col) in flagged_lookup)

            is_exact = (pred_v == truth_v)
            if pred_v == "" and truth_v != "":
                st["blanks"] += 1
            if is_flagged:
                st["flagged"] += 1
            else:
                st["auto_accepted_total"] += 1
                if not is_exact:
                    st["auto_accepted_errors"] += 1

            if is_exact:
                st["exact"] += 1
            else:
                st["errors"] += 1
                pdf_bucket["col_errors"][col] += 1
                row_all_exact = False

            st["cer_sum"] += char_error_rate(pred_v, truth_v)
            st["wer_sum"] += word_error_rate(pred_v, truth_v)

        if row_all_exact:
            full_row_exact += 1
            pdf_bucket["row_exact"] += 1

    columns_summary = {}
    for col, st in col_stats.items():
        tot = max(1, st["total"])
        aa_tot = max(1, st["auto_accepted_total"])
        columns_summary[col] = {
            "total": st["total"],
            "exact": st["exact"],
            "errors": st["errors"],
            "blanks": st["blanks"],
            "flagged": st["flagged"],
            "exact_match_pct": round(100.0 * st["exact"] / tot, 2),
            "cer_pct": round(100.0 * st["cer_sum"] / tot, 2),
            "wer_pct": round(100.0 * st["wer_sum"] / tot, 2),
            "auto_accepted_total": st["auto_accepted_total"],
            "auto_accepted_errors": st["auto_accepted_errors"],
            "auto_accept_error_rate_pct": round(100.0 * st["auto_accepted_errors"] / aa_tot, 2) if st["auto_accepted_total"] else 0.0,
        }

    return {
        "total_gt_cards": total_gt,
        "active_gt_cards": active_gt_total,
        "card_detection_matched": matched_cards,
        "card_recall_pct": round(100.0 * matched_cards / max(1, total_gt), 2),
        "status_accuracy_pct": round(100.0 * status_correct / max(1, total_gt), 2),
        "full_row_exact": full_row_exact,
        "full_row_exact_pct": round(100.0 * full_row_exact / max(1, active_gt_total), 2),
        "columns": columns_summary,
        "per_pdf": per_pdf,
    }
