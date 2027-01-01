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


# ------------------------------------------------------------------------------------------------------
# Document / page recovery (step 3)
# ------------------------------------------------------------------------------------------------------

def page_cards(page_res: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in sorted(page_res):
        out.extend(sorted(page_res[p].get("cards", []), key=lambda c: c["card_index"]))
    return out


def serial_problems(cards: List[Dict[str, Any]], cover: Optional[Dict[str, Any]]) -> int:
    """Missing + repeated + out-of-range serials (the quantity a page re-read must not make worse)."""
    from src.engine.reconcile import reconcile

    rec = reconcile(cards, cover, None)
    return len(rec["missing_serials"]) + len(rec["repeated_serials"]) + len(rec.get("out_of_range_serials", []))


def _process_alone(pdf: str, page: int, crops_dir: Optional[str], mode: str, timeout: float) -> Dict[str, Any]:
    """Run one page in its own single-worker process (a crash there cannot take the main run down)."""
    import concurrent.futures as cf

    from src.engine.run import crashed_page
    from src.engine.worker import init_worker, process_page

    try:
        with cf.ProcessPoolExecutor(max_workers=1, initializer=init_worker) as ex:
            return ex.submit(process_page, pdf, page - 1, crops_dir, mode).result(timeout=max(5.0, timeout))
    except Exception as err:
        return crashed_page(page, mode, err)


def _try_page(page_res: Dict[int, Dict[str, Any]], cover: Optional[Dict[str, Any]], page: int,
              new: Dict[str, Any], trigger: str) -> Tuple[bool, str]:
    """Keep a re-read page only if it is better: no crash, more cards or fewer serial problems, never worse."""
    old = page_res.get(page, {})
    if new.get("error"):
        return False, "retry failed: " + new["error"]
    if old.get("error"):
        return True, "page read after retry"
    n_old, n_new = len(old.get("cards", [])), len(new.get("cards", []))
    if trigger == "unknown_page":
        ok = new.get("page_type") != "UNKNOWN" or n_new > n_old
        return ok, f"class {old.get('page_type')} -> {new.get('page_type')}, cards {n_old} -> {n_new}"
    trial = dict(page_res)
    trial[page] = new
    before = serial_problems(page_cards(page_res), cover)
    after = serial_problems(page_cards(trial), cover)
    unres_old = sum(len(c["unresolved"]) for c in old.get("cards", []))
    unres_new = sum(len(c["unresolved"]) for c in new.get("cards", []))
    better = after < before or (after == before and n_new > n_old) or \
        (after == before and n_new == n_old and unres_new < unres_old and trigger == "serial_missing_or_repeated")
    return better and after <= before, f"cards {n_old} -> {n_new}, serial problems {before} -> {after}"


def recover_pages(pdf: str, page_res: Dict[int, Dict[str, Any]], cover: Optional[Dict[str, Any]],
                  tasks: List[Task], crops_dir: Optional[str], workers: int, deadline: float,
                  log: Dict[str, Any]) -> None:
    import time

    from src.engine.run import _run_pages

    mode_of = {"worker_crashed": "normal", "unknown_page": "agent_rotate", "fewer_cards": "agent_detect",
               "serial_missing_or_repeated": "agent_detect"}
    todo: Dict[int, Task] = {}
    for t in tasks:
        if t.scope == "page" and t.page not in todo:
            todo[t.page] = t
    if not todo:
        return
    crashed = [p for p, t in todo.items() if t.trigger == "worker_crashed"]
    others = [p for p in todo if p not in crashed]
    results: Dict[int, Dict[str, Any]] = {}
    for p in crashed:                                   # one page at a time, each in its own process
        if time.time() > deadline:
            break
        results[p] = _process_alone(pdf, p, crops_dir, "normal", deadline - time.time())
        if results[p].get("error"):                     # second retry with the rescan detector
            results[p] = _process_alone(pdf, p, crops_dir, "rescan", deadline - time.time())
    by_mode: Dict[str, List[int]] = {}
    for p in others:
        by_mode.setdefault(mode_of[todo[p].trigger], []).append(p)
    for mode, pages in by_mode.items():
        if time.time() > deadline:
            break
        results.update(_run_pages(pdf, sorted(pages), crops_dir, mode, workers, lambda r: None))
    for p in sorted(todo):
        t = todo[p]
        if p not in results:
            t.attempts.append({"method": mode_of[t.trigger], "result": "skipped: time limit"})
            continue
        ok, note = _try_page(page_res, cover, p, results[p], t.trigger)
        t.attempts.append({"method": results[p].get("mode", mode_of[t.trigger]), "result": "used" if ok else "kept old",
                           "note": note + ((" | " + results[p].get("detect_note")) if results[p].get("detect_note") else "")})
        if ok:
            page_res[p] = results[p]
            log["pages_replaced"].append({"page": p, "trigger": t.trigger, "note": note})


def recover_counts(pdf: str, page_res: Dict[int, Dict[str, Any]], tasks: List[Task], log: Dict[str, Any]) -> None:
    """
    First page / summary page counts that could not be read: new crops and zooms, one Tesseract pass per image,
    so two agreeing reads come from two different images; then the two pages must agree with each other.
    """
    import pymupdf
    from PIL import Image

    from src.engine import ocr as O
    from src.engine.cover import agent_cover_variants, parse_cover_counts
    from src.engine.pages import deskew_gray, load_page_gray
    from src.summary_parser import SummaryPageParser

    if not any(t.trigger == "counts_unreadable" for t in tasks):
        return
    net = ("net_male", "net_female", "net_third", "net_total")
    with pymupdf.open(pdf) as doc:
        n = len(doc)
        cover_p = next((p for p in sorted(page_res) if page_res[p].get("cover")), 1)
        cover = page_res.get(cover_p, {}).get("cover")
        sum_p = next((p for p in sorted(page_res, reverse=True) if page_res[p].get("summary")), None)
        if sum_p is None:
            sum_p = next((p for p in sorted(page_res, reverse=True) if page_res[p].get("page_type") == "SUMMARY"), n)
        summary = page_res.get(sum_p, {}).get("summary")

        # summary page: 3x and gamma variants (extraction used one 2x read)
        if not summary or any(summary.get(k) is None for k in net):
            g, _ = deskew_gray(load_page_gray(doc, sum_p - 1)[0])
            reads = []
            for name, img in (("agent_3x", O.upscale(g, 3.0)), ("agent_gamma2.5x", O.gamma(O.upscale(g, 2.5), 1.6))):
                try:
                    s = SummaryPageParser().parse(Image.fromarray(img).convert("RGB")).model_dump()
                except Exception:
                    continue
                if all(s.get(k) is not None for k in net):
                    reads.append((name, s))
            vals = [tuple(s[k] for k in net) for _, s in reads]
            cover_net = (cover["male"], cover["female"], cover["third"], cover["net_total"]) if cover and cover.get("found") else None
            accept = None
            if len(vals) >= 2 and vals[0] == vals[1]:
                accept = reads[0][1]
                why = "two summary-page variants agree"
            elif cover_net and any(v == cover_net for v in vals):
                accept = reads[vals.index(cover_net)][1]
                why = "summary-page variant equals the first-page counts"
            entry = {"page": sum_p, "what": "summary net counts", "variants": {nm: [s.get(k) for k in net] for nm, s in reads},
                     "result": ("accepted: " + why) if accept else "not confirmed"}
            log["counts"].append(entry)
            if accept:
                page_res.setdefault(sum_p, {"page": sum_p, "cards": []})["summary"] = accept
                summary = accept

        # first page: new crops, one PSM per image so two votes = two images; must equal the summary page if read
        if not (cover and cover.get("found")):
            g, _ = deskew_gray(load_page_gray(doc, cover_p - 1)[0])
            res = parse_cover_counts(g, agent_cover_variants(g), psms=(6,))
            sum_net = tuple(summary.get(k) for k in net) if summary and all(summary.get(k) is not None for k in net) else None
            entry = {"page": cover_p, "what": "first-page counts", "votes": res.get("votes", {})}
            if res.get("found"):
                got = (res["male"], res["female"], res["third"], res["net_total"])
                if sum_net is None or got == sum_net:
                    res["sources"] = list(res.get("sources", [])) + (["summary page agrees"] if sum_net else [])
                    page_res.setdefault(cover_p, {"page": cover_p, "cards": []})["cover"] = res
                    entry["result"] = "accepted: two image variants agree" + (" and the summary page matches" if sum_net else "")
                else:
                    entry["result"] = f"rejected: first page {got} != summary page {sum_net}"
            else:
                entry["result"] = "not confirmed: " + res.get("note", "")
            log["counts"].append(entry)


def save_layout_samples(pdf: str, out_dir: str, max_pages: int = 4) -> List[str]:
    """Unknown layout: save small page images so a person can look before anything is extracted."""
    from pathlib import Path

    import pymupdf

    d = Path(out_dir) / "samples"
    d.mkdir(parents=True, exist_ok=True)
    paths = []
    with pymupdf.open(pdf) as doc:
        for i in range(min(max_pages, len(doc))):
            pix = doc[i].get_pixmap(dpi=60)
            p = d / f"page_{i + 1:02d}.png"
            pix.save(str(p))
            paths.append(str(p))
    return paths


def run_agent(pdf: str, page_res: Dict[int, Dict[str, Any]], cards: List[Dict[str, Any]],
              cover: Optional[Dict[str, Any]], summary: Optional[Dict[str, Any]], rec: Dict[str, Any],
              out_dir: str, workers: int, time_limit: Optional[float] = None,
              approve_layout: bool = False) -> Dict[str, Any]:
    """
    Run the agent over everything the extraction left unresolved. Returns the agent log; page_res and the
    cards inside it are updated in place (the caller re-assembles and re-reconciles).
    """
    import time
    from pathlib import Path

    from src.engine.reconcile import reconcile

    t0 = time.perf_counter()
    limit = time_limit_s(time_limit)
    deadline = time.time() + limit
    tasks = build_work_list(page_res, cards, cover, summary, rec)
    if approve_layout:
        tasks = [t for t in tasks if t.trigger != "unknown_layout"]
    log: Dict[str, Any] = {
        "time_limit_s": limit,
        "work_list_summary": summarize(tasks),
        "work_list": [],
        "counts": [],
        "pages_replaced": [],
        "updates": [],
        "stopped": "",
    }
    crops_dir = str(Path(out_dir) / "crops")
    if tasks and tasks[0].trigger == "unknown_layout":
        log["stopped"] = "unknown_layout"
        log["samples"] = save_layout_samples(pdf, out_dir)
    else:
        recover_counts(pdf, page_res, tasks, log)
        recover_pages(pdf, page_res, cover, tasks, crops_dir, workers, deadline, log)
        if log["pages_replaced"]:
            # cards changed: rebuild the cell-level part of the work list from the new pages
            new_cards = page_cards(page_res)
            cover_now = next((r["cover"] for p, r in sorted(page_res.items()) if r.get("cover", {}).get("found")), cover)
            rec = reconcile(new_cards, cover_now, summary)
            tasks = [t for t in tasks if t.scope != "cell"] + \
                [t for t in build_work_list(page_res, new_cards, cover_now, summary, rec) if t.scope == "cell"]
    if time.time() > deadline:
        log["stopped"] = log["stopped"] or "time_limit"
    log["work_list"] = [t.to_dict() for t in tasks]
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
