"""Count reconciliation: rows vs the first page's printed counts, cross-checked with the summary page.

Never invents rows or changes a status to make numbers match: it only measures and reports.
"""

from collections import Counter
from typing import Any, Dict, List, Optional

COLUMNS = ["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender", "Other Relation", "Status"]


def _int(v: Any) -> Optional[int]:
    s = str(v or "").strip()
    return int(s) if s.isdigit() else None


def reconcile(cards: List[Dict[str, Any]], cover: Optional[Dict[str, Any]], summary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return {"checks": [...], "verdict", "missing_serials", "repeated_serials", "dup_epics", ...}."""
    rows = cards
    total = len(rows)
    active = [r for r in rows if r["values"]["Status"] == "Active"]
    deleted = [r for r in rows if r["values"]["Status"] == "Deleted"]
    g = Counter(r["values"]["Gender"] for r in active)
    unresolved_cells = sum(len(r["unresolved"]) for r in rows)

    serials = [_int(r["values"]["Serial No"]) for r in rows if r["cells"]["serial"]["resolved"]]
    serials = [s for s in serials if s is not None]
    ser_count = Counter(serials)
    repeated = sorted(s for s, c in ser_count.items() if c > 1)

    epic_count = Counter(r["values"]["Voter ID"] for r in active if r["values"]["Voter ID"])
    dup_epics = sorted(e for e, c in epic_count.items() if c > 1)

    checks: List[Dict[str, Any]] = []

    def add(name: str, expected: Any, extracted: Any, ok: Optional[bool], note: str = ""):
        checks.append({"check": name, "expected": expected, "extracted": extracted,
                       "result": "PASS" if ok else ("FAIL" if ok is False else "NOT CHECKED"), "note": note})

    have_cover = bool(cover and cover.get("found"))
    missing: List[int] = []
    out_of_range: List[int] = []
    if have_cover:
        start, end = cover["start_serial"], cover["end_serial"]
        exp_rows = end - start + 1
        exp_active = cover["net_total"]
        missing = [s for s in range(start, end + 1) if s not in ser_count]
        out_of_range = sorted({s for s in serials if s < start or s > end})
        add("Total rows = end serial - start serial + 1", exp_rows, total, total == exp_rows, f"serials {start}..{end}")
        add("Active rows = net total", exp_active, len(active), len(active) == exp_active)
        add("Deleted rows = total rows - net total", exp_rows - exp_active, len(deleted), len(deleted) == exp_rows - exp_active)
        add("Active Male", cover["male"], g.get("Male", 0), g.get("Male", 0) == cover["male"])
        add("Active Female", cover["female"], g.get("Female", 0), g.get("Female", 0) == cover["female"])
        add("Active Third Gender", cover["third"], g.get("Third Gender", 0), g.get("Third Gender", 0) == cover["third"])
        add("Missing serials", 0, len(missing), not missing, _short(missing))
        add("Serials outside start..end", 0, len(out_of_range), not out_of_range, _short(out_of_range))
    else:
        note = (cover or {}).get("note", "First-page counts not found")
        add("First-page counts read", "start, end, M, F, TG, total", "not read", False, note)
        add("Total rows", "?", total, None)
        add("Active rows", "?", len(active), None)
    add("Repeated serials", 0, len(repeated), not repeated, _short(repeated))
    add("Duplicate Voter IDs among Active rows", 0, len(dup_epics), not dup_epics, _short(dup_epics))
    add("Unresolved cells", 0, unresolved_cells, unresolved_cells == 0)
    unknown_gender = sum(1 for r in active if r["values"]["Gender"] not in ("Male", "Female", "Third Gender"))
    if unknown_gender:
        add("Active rows without a readable Gender", 0, unknown_gender, False)

    # Summary page cross-check
    if summary:
        s = summary
        if have_cover:
            net_ok = all(s.get(k) is not None for k in ("net_male", "net_female", "net_third", "net_total"))
            if net_ok:
                same = (s["net_male"], s["net_female"], s["net_third"], s["net_total"]) == (
                    cover["male"], cover["female"], cover["third"], cover["net_total"])
                add("Summary page net M/F/TG/total = first page",
                    f"{cover['male']}/{cover['female']}/{cover['third']}/{cover['net_total']}",
                    f"{s['net_male']}/{s['net_female']}/{s['net_third']}/{s['net_total']}", same)
            else:
                add("Summary page net counts", "readable", "not read", None, "; ".join(s.get("parse_warnings", [])))
            if s.get("mother_total") is not None and s.get("additions_total") is not None:
                add("Summary: mother roll + additions = total rows", end - start + 1,
                    s["mother_total"] + s["additions_total"], s["mother_total"] + s["additions_total"] == end - start + 1)
            if s.get("deletions_total") is not None:
                add("Summary: deletions = deleted rows", s["deletions_total"], len(deleted), s["deletions_total"] == len(deleted))
    else:
        add("Summary page found", "yes", "no", None)

    verified = have_cover and all(c["result"] != "FAIL" for c in checks)
    return {
        "verdict": "VERIFIED" if verified else "NOT VERIFIED",
        "checks": checks,
        "missing_serials": missing,
        "repeated_serials": repeated,
        "out_of_range_serials": out_of_range,
        "dup_epics": dup_epics,
        "counts": {
            "rows": total, "active": len(active), "deleted": len(deleted),
            "active_male": g.get("Male", 0), "active_female": g.get("Female", 0), "active_third": g.get("Third Gender", 0),
            "unresolved_cells": unresolved_cells,
        },
    }


def _short(vals: List[Any], limit: int = 40) -> str:
    if not vals:
        return ""
    txt = ", ".join(str(v) for v in vals[:limit])
    return txt + (f" ... (+{len(vals) - limit} more)" if len(vals) > limit else "")


def pages_to_rescan(cards: List[Dict[str, Any]], rec: Dict[str, Any], voter_pages: List[int]) -> Dict[int, str]:
    """Pick the pages whose serials or counts do not reconcile."""
    out: Dict[int, str] = {}
    by_page: Dict[int, List[int]] = {}
    for r in cards:
        s = _int(r["values"]["Serial No"]) if r["cells"]["serial"]["resolved"] else None
        if s is not None:
            by_page.setdefault(r["page"], []).append(s)
        if "Serial No" in r["unresolved"]:
            out.setdefault(r["page"], "unresolved serial")
    ranges = {p: (min(v), max(v)) for p, v in by_page.items() if v}
    for m in rec.get("missing_serials", []):
        hit = [p for p, (lo, hi) in ranges.items() if lo <= m <= hi]
        if not hit:
            # gap between pages: the page just before and just after the missing serial
            before = [p for p, (lo, hi) in ranges.items() if hi < m]
            after = [p for p, (lo, hi) in ranges.items() if lo > m]
            hit = ([max(before, key=lambda p: ranges[p][1])] if before else []) + ([min(after, key=lambda p: ranges[p][0])] if after else [])
        for p in hit:
            out.setdefault(p, f"missing serial {m}")
    rep = set(rec.get("repeated_serials", []))
    for r in cards:
        s = _int(r["values"]["Serial No"])
        if s in rep:
            out.setdefault(r["page"], f"repeated serial {s}")
    return {p: why for p, why in out.items() if p in voter_pages}
