"""Re-verification agent: a rule-based loop that runs after extraction and rescan, before the workbook is written.

No LLM decides any value. The agent only re-reads what failed, with methods the extraction did not use, and
accepts a value only when Tesseract and RapidOCR agree on the same new crop and validation passes.

This module builds the work list (what failed and which action answers it) and, in later steps, executes it.
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

VOTER_PAGE_TYPES = ("VOTER_GRID", "ADDITIONS", "DELETIONS", "CORRECTIONS")

# trigger -> action (the table in docs/REVERIFY_AGENT.md)
TRIGGERS: Dict[str, str] = {
    "counts_unreadable": "Re-crop the first page / summary page, more OCR variants, compare the two pages",
    "unknown_page": "Deskew, rotate, reclassify",
    "worker_crashed": "Retry that page alone",
    "fewer_cards": "New detection settings, rebuild grid slots",
    "serial_missing_or_repeated": "Re-read that page and its neighbours",
    "engines_disagree": "Re-read that field with new crops",
    "blank_or_invalid": "Wider crop, higher zoom, gamma",
    "stamp_covers_text": "Several stamp-removal variants",
    "duplicate_active_voter_id": "Re-read both cards",
    "excel_differs": "Rewrite, verify again",
    "unknown_layout": "Stop this file and show sample crops for approval",
}

# workbook column -> card cell key
COL_TO_CELL = {"Serial No": "serial", "Voter ID": "epic", "Name": "name", "Father Name": "rel",
               "Other Relation": "rel", "House No": "house", "Age": "age", "Gender": "gender"}
BLANK_REASONS = ("No valid read", "Not readable", "Label not found", "Relation label not readable",
                 "Father Name blank on a Father card")
MAX_ATTEMPTS = 5


@dataclass
class Task:
    trigger: str
    scope: str                      # "doc" | "page" | "cell"
    page: Optional[int] = None
    card_index: Optional[int] = None
    column: Optional[str] = None
    detail: str = ""
    action: str = ""
    attempts: List[Dict[str, Any]] = field(default_factory=list)

    def __post_init__(self):
        if not self.action:
            self.action = TRIGGERS[self.trigger]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _int(v: Any) -> Optional[int]:
    s = str(v or "").strip()
    return int(s) if s.isdigit() else None


def is_human(card: Dict[str, Any], column: str) -> bool:
    """A cell a person has edited is never touched again by the agent."""
    return column in (card.get("human_edits") or {})


def grid_holes(cards: List[Dict[str, Any]]) -> int:
    """
    Empty grid slots BEFORE the last card of a page (reading order). A page that ends a section may end in a
    partial row; a hole in the middle means the detector missed a card.
    """
    if len(cards) < 3:
        return 0
    boxes = [c["bbox"] for c in cards]
    med_w = sorted(b[2] for b in boxes)[len(boxes) // 2]
    med_h = sorted(b[3] for b in boxes)[len(boxes) // 2]

    def clusters(vals: List[float], tol: float) -> List[float]:
        out: List[List[float]] = []
        for v in sorted(vals):
            if out and abs(v - sum(out[-1]) / len(out[-1])) <= tol:
                out[-1].append(v)
            else:
                out.append([v])
        return [sum(c) / len(c) for c in out]

    cols = clusters([b[0] for b in boxes], med_w * 0.45)
    rows = clusters([b[1] for b in boxes], med_h * 0.45)
    filled = set()
    for b in boxes:
        r = min(range(len(rows)), key=lambda k: abs(rows[k] - b[1]))
        c = min(range(len(cols)), key=lambda k: abs(cols[k] - b[0]))
        filled.add((r, c))
    last = max(filled)
    return sum(1 for r in range(len(rows)) for c in range(len(cols)) if (r, c) < last and (r, c) not in filled)


def serial_pages(cards: List[Dict[str, Any]], rec: Dict[str, Any], voter_pages: List[int]) -> Dict[int, str]:
    """Pages holding (or bordering) a missing or repeated serial, plus their voter-page neighbours."""
    by_page: Dict[int, List[int]] = {}
    for c in cards:
        s = _int(c["values"]["Serial No"]) if c["cells"]["serial"]["resolved"] else None
        if s is not None:
            by_page.setdefault(c["page"], []).append(s)
    ranges = {p: (min(v), max(v)) for p, v in by_page.items()}
    hit: Dict[int, str] = {}
    for m in rec.get("missing_serials", []):
        pages = [p for p, (lo, hi) in ranges.items() if lo <= m <= hi]
        if not pages:
            before = [p for p, (lo, hi) in ranges.items() if hi < m]
            after = [p for p, (lo, hi) in ranges.items() if lo > m]
            pages = ([max(before, key=lambda p: ranges[p][1])] if before else []) + \
                    ([min(after, key=lambda p: ranges[p][0])] if after else [])
        for p in pages:
            hit.setdefault(p, f"missing serial {m}")
    rep = set(rec.get("repeated_serials", []))
    for c in cards:
        s = _int(c["values"]["Serial No"])
        if s in rep:
            hit.setdefault(c["page"], f"repeated serial {s}")
    out = dict(hit)
    vp = sorted(voter_pages)
    for p, why in hit.items():
        if p in vp:
            k = vp.index(p)
            for q in vp[max(0, k - 1):k + 2]:
                out.setdefault(q, f"neighbour of page {p} ({why})")
    return {p: w for p, w in out.items() if p in voter_pages}


def unknown_layout(page_res: Dict[int, Dict[str, Any]], cover: Optional[Dict[str, Any]]) -> bool:
    """No first-page counts and not a single page with voter cards: this is not a layout the engine knows."""
    with_cards = [p for p, r in page_res.items() if r.get("cards")]
    return not with_cards and not (cover and cover.get("found"))


def _cell_trigger(card: Dict[str, Any], column: str, reason: str, dup_epics: set, rep_serials: set) -> str:
    stamped = card["values"].get("Status") == "Deleted" or card.get("stamp_score", 0) >= 250
    if column == "Voter ID" and card["values"]["Voter ID"] in dup_epics and card["values"]["Status"] == "Active":
        return "duplicate_active_voter_id"
    if column == "Serial No":
        return "serial_missing_or_repeated"
    if stamped:
        return "stamp_covers_text"
    if reason in BLANK_REASONS or not card["values"].get(column):
        return "blank_or_invalid"
    return "engines_disagree"


def build_work_list(page_res: Dict[int, Dict[str, Any]], cards: List[Dict[str, Any]],
                    cover: Optional[Dict[str, Any]], summary: Optional[Dict[str, Any]],
                    rec: Dict[str, Any], reopen: Optional[Dict[str, Any]] = None) -> List[Task]:
    """Every failure the run left behind, mapped to the agent action that answers it (see TRIGGERS)."""
    tasks: List[Task] = []
    if unknown_layout(page_res, cover):
        return [Task("unknown_layout", "doc", detail="no first-page counts and no page with voter cards")]

    # ---- document level ----------------------------------------------------------------------------
    if not (cover and cover.get("found")):
        tasks.append(Task("counts_unreadable", "doc", detail="first-page counts: " + ((cover or {}).get("note") or "not read")))
    net = ("net_male", "net_female", "net_third", "net_total")
    if not summary or any(summary.get(k) is None for k in net):
        tasks.append(Task("counts_unreadable", "doc", detail="summary page net counts not read"))
    if reopen is not None and not reopen.get("ok", True):
        tasks.append(Task("excel_differs", "doc", detail=f"{len(reopen.get('mismatches', []))} cell(s) differ after reopening"))

    # ---- page level ----------------------------------------------------------------------------------
    voter_pages = [p for p, r in page_res.items() if r.get("page_type") in VOTER_PAGE_TYPES or r.get("cards")]
    for p in sorted(page_res):
        r = page_res[p]
        if r.get("error"):
            tasks.append(Task("worker_crashed", "page", page=p, detail=str(r["error"])[:200]))
        elif r.get("page_type") == "UNKNOWN" and not r.get("cards"):
            tasks.append(Task("unknown_page", "page", page=p, detail="page class UNKNOWN, no cards"))
        elif r.get("cards"):
            holes = grid_holes(r["cards"])
            if holes:
                tasks.append(Task("fewer_cards", "page", page=p, detail=f"{holes} empty grid slot(s) before the last card"))
    for p, why in sorted(serial_pages(cards, rec, voter_pages).items()):
        tasks.append(Task("serial_missing_or_repeated", "page", page=p, detail=why))

    # ---- cell level ----------------------------------------------------------------------------------
    dup = set(rec.get("dup_epics", []))
    rep = set(rec.get("repeated_serials", []))
    for c in cards:
        cols = dict(c.get("unresolved", {}))
        if c["values"]["Status"] == "Active" and c["values"]["Voter ID"] in dup:
            cols.setdefault("Voter ID", "Duplicate Voter ID among Active rows")
        s = _int(c["values"]["Serial No"])
        if s in rep:
            cols.setdefault("Serial No", f"Serial {s} appears more than once")
        for col, reason in cols.items():
            if col == "Status" or is_human(c, col):
                continue
            tasks.append(Task(_cell_trigger(c, col, reason, dup, rep), "cell", page=c["page"],
                              card_index=c["card_index"], column=col, detail=reason))
    return tasks


DEFAULT_TIME_LIMIT_S = 120.0


def time_limit_s(value: Optional[float] = None) -> float:
    """Agent time limit: argument > PDF2XL_AGENT_SECONDS > 120 s."""
    import os

    if value is not None:
        return float(value)
    env = os.getenv("PDF2XL_AGENT_SECONDS", "")
    try:
        return float(env) if env else DEFAULT_TIME_LIMIT_S
    except ValueError:
        return DEFAULT_TIME_LIMIT_S


def run_agent(pdf: str, page_res: Dict[int, Dict[str, Any]], cards: List[Dict[str, Any]],
              cover: Optional[Dict[str, Any]], summary: Optional[Dict[str, Any]], rec: Dict[str, Any],
              out_dir: str, workers: int, time_limit: Optional[float] = None) -> Dict[str, Any]:
    """
    Run the agent over everything the extraction left unresolved. Returns the agent log
    ({"work_list", "summary", "updates", "stopped", "elapsed_s", ...}); page_res / cards are updated in place.
    """
    import time

    t0 = time.perf_counter()
    limit = time_limit_s(time_limit)
    tasks = build_work_list(page_res, cards, cover, summary, rec)
    log: Dict[str, Any] = {
        "time_limit_s": limit,
        "work_list_summary": summarize(tasks),
        "work_list": [t.to_dict() for t in tasks],
        "updates": [],
        "stopped": "",
    }
    if tasks and tasks[0].trigger == "unknown_layout":
        log["stopped"] = "unknown_layout"
    log["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return log


def summarize(tasks: List[Task]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for t in tasks:
        out[t.trigger] = out.get(t.trigger, 0) + 1
    return out


def deleted_readded_suggestions(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    A Voter ID that is confirmed on a Deleted row and on an Active row may be a voter who was deleted and added
    again. Shown as a suggestion in the Check sheet only; nothing is copied between the rows.
    """
    by_id: Dict[str, List[Dict[str, Any]]] = {}
    for c in cards:
        if c["cells"]["epic"]["resolved"] and c["values"]["Voter ID"]:
            by_id.setdefault(c["values"]["Voter ID"], []).append(c)
    out = []
    for vid, cs in by_id.items():
        dels = [c for c in cs if c["values"]["Status"] == "Deleted"]
        acts = [c for c in cs if c["values"]["Status"] == "Active"]
        for d in dels:
            for a in acts:
                out.append({"voter_id": vid, "deleted_serial": d["values"]["Serial No"], "active_serial": a["values"]["Serial No"],
                            "note": "Same Voter ID on a Deleted and an Active row: possibly deleted and re-added. "
                                    "Suggestion only; no values were copied."})
    return out
