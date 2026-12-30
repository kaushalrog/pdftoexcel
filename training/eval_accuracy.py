"""Strict field-level exact-match & CER evaluation harness with >=98% gate."""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import openpyxl

FIELDS = [
    ("serial_no", "Serial No"),
    ("voter_id", "Voter ID"),
    ("name", "Name"),
    ("father_name", "Father Name"),
    ("house_no", "House No"),
    ("age", "Age"),
    ("gender", "Gender"),
]


def _norm(v) -> str:
    if v is None:
        return ""
    return " ".join(str(v).strip().split())


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def load_xlsx(path: Path) -> List[Dict[str, str]]:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb["Voters"] if "Voters" in wb.sheetnames else wb.active
    headers = [_norm(c.value) for c in ws[1]]
    col_map = {h: i for i, h in enumerate(headers)}
    rows: List[Dict[str, str]] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        item = {}
        for key, col_name in FIELDS:
            idx = col_map.get(col_name)
            item[key] = _norm(row[idx]) if idx is not None and idx < len(row) else ""
        rows.append(item)
    return rows


def load_jsonl(path: Path) -> List[Dict[str, str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if "prediction" in obj and isinstance(obj["prediction"], dict):
            data = obj["prediction"]
        elif "messages" in obj:
            data = json.loads(obj["messages"][-1]["content"])
        else:
            data = obj
        rows.append({k: _norm(data.get(k, "")) for k, _ in FIELDS})
    return rows


def load_records(path: Path) -> List[Dict[str, str]]:
    if path.suffix.lower() == ".jsonl":
        return load_jsonl(path)
    return load_xlsx(path)


def evaluate(pred_rows: List[Dict[str, str]], gt_rows: List[Dict[str, str]]) -> Dict:
    total = max(len(gt_rows), len(pred_rows), 1)
    field_hits = {k: 0 for k, _ in FIELDS}
    field_chars = {k: 0 for k, _ in FIELDS}
    field_errs = {k: 0 for k, _ in FIELDS}
    exact_rows = 0
    mismatches = []

    for idx in range(len(gt_rows)):
        gt = gt_rows[idx]
        pr = pred_rows[idx] if idx < len(pred_rows) else {k: "" for k, _ in FIELDS}
        all_ok = True
        for k, _ in FIELDS:
            g_val = gt.get(k, "")
            p_val = pr.get(k, "")
            if g_val == p_val:
                field_hits[k] += 1
            else:
                all_ok = False
                if len(mismatches) < 25:
                    mismatches.append({"row": idx + 1, "field": k, "gt": g_val, "pred": p_val})
            field_chars[k] += max(len(g_val), 1)
            field_errs[k] += _levenshtein(g_val, p_val)
        if all_ok:
            exact_rows += 1

    per_field = {}
    for k, _ in FIELDS:
        acc = (field_hits[k] / total) * 100.0
        cer = (field_errs[k] / max(field_chars[k], 1)) * 100.0
        per_field[k] = {"exact_accuracy_pct": round(acc, 2), "cer_pct": round(cer, 2)}

    overall_field_acc = (sum(field_hits.values()) / (total * len(FIELDS))) * 100.0
    return {
        "gt_rows": len(gt_rows),
        "pred_rows": len(pred_rows),
        "overall_field_accuracy_pct": round(overall_field_acc, 2),
        "full_row_exact_match_pct": round((exact_rows / total) * 100.0, 2),
        "per_field": per_field,
        "sample_mismatches": mismatches,
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate voters.xlsx or JSONL predictions vs ground truth")
    parser.add_argument("--pred", type=Path, required=True)
    parser.add_argument("--gt", type=Path, required=True)
    parser.add_argument("--target", type=float, default=98.0, help="Pass/fail threshold (%)")
    args = parser.parse_args()

    report = evaluate(load_records(args.pred), load_records(args.gt))
    passed = report["overall_field_accuracy_pct"] >= args.target
    report["target_pct"] = args.target
    report["passed"] = passed
    print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
