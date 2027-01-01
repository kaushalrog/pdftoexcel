"""Re-verification agent rules (synthetic data only)."""

from src.engine import agent as A
from src.engine.reconcile import reconcile

COVER = {"found": True, "start_serial": 1, "end_serial": 6, "male": 3, "female": 2, "third": 0, "net_total": 5}
SUMMARY = {"net_male": 3, "net_female": 2, "net_third": 0, "net_total": 5}


def _cell(value, resolved=True, reason=""):
    return {"value": value, "resolved": resolved, "reason": reason, "how": "", "reads": []}


def _card(serial, page=3, idx=None, status="Active", gender="Male", epic=None, bbox=None, stamp=0, unresolved=None):
    idx = idx if idx is not None else serial
    epic = epic or f"ABC{serial:07d}"
    vals = {"Serial No": str(serial), "Voter ID": epic, "Name": "TEST NAME", "Father Name": "TEST FATHER",
            "House No": "1-1", "Age": "30", "Gender": gender, "Other Relation": "", "Status": status}
    cells = {"serial": _cell(str(serial)), "epic": _cell(epic), "name": _cell("TEST NAME"), "rel": _cell("TEST FATHER"),
             "house": _cell("1-1"), "age": _cell("30"), "gender": _cell(gender)}
    for col, why in (unresolved or {}).items():
        cells[A.COL_TO_CELL[col]].update(resolved=False, reason=why)
    r, c = divmod(idx - 1, 3)
    return {"page": page, "card_index": idx, "card_id": f"P{page:03d}_C{idx:02d}_R{r:02d}_C{c:02d}",
            "bbox": bbox or [40 + c * 400, 80 + r * 170, 385, 157], "values": vals, "cells": cells,
            "relation_type": "Father", "unresolved": dict(unresolved or {}), "stamp_score": stamp}


def _doc(cards, page_types=None):
    page_res = {}
    for c in cards:
        page_res.setdefault(c["page"], {"page": c["page"], "page_type": "VOTER_GRID", "cards": []})["cards"].append(c)
    for p, t in (page_types or {}).items():
        page_res.setdefault(p, {"page": p, "page_type": t, "cards": []})["page_type"] = t
    return page_res


def _good_cards():
    return [_card(1), _card(2, gender="Female"), _card(3), _card(4, gender="Female"), _card(5), _card(6, status="Deleted")]


def test_clean_run_has_no_work():
    cards = _good_cards()
    rec = reconcile(cards, COVER, SUMMARY)
    assert A.build_work_list(_doc(cards), cards, COVER, SUMMARY, rec) == []


def test_counts_unreadable_on_cover_and_summary():
    cards = _good_cards()
    rec = reconcile(cards, None, None)
    tasks = A.build_work_list(_doc(cards), cards, {"found": False, "note": "not found"}, None, rec)
    assert [t.trigger for t in tasks] == ["counts_unreadable", "counts_unreadable"]
    assert "first-page" in tasks[0].detail and "summary" in tasks[1].detail


def test_unknown_page_and_crashed_worker():
    cards = _good_cards()
    page_res = _doc(cards, {5: "UNKNOWN"})
    page_res[6] = {"page": 6, "page_type": "ERROR", "cards": [], "error": "RuntimeError: boom"}
    tasks = A.build_work_list(page_res, cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY))
    got = {(t.trigger, t.page) for t in tasks}
    assert ("unknown_page", 5) in got and ("worker_crashed", 6) in got


def test_fewer_cards_from_grid_hole():
    cards = _good_cards()
    del cards[1]                           # slot (row 0, col 1) empty, later slots filled
    assert A.grid_holes(cards) == 1
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY))
    assert any(t.trigger == "fewer_cards" and t.page == 3 for t in tasks)


def test_partial_last_row_is_not_a_hole():
    cards = _good_cards()[:4]              # 3 + 1: a section that ends mid-row
    assert A.grid_holes(cards) == 0


def test_missing_serial_reads_page_and_neighbours():
    cards = [_card(1, page=3, idx=1), _card(2, page=3, idx=2), _card(4, page=4, idx=1), _card(5, page=4, idx=2),
             _card(6, page=5, idx=1), _card(7, page=6, idx=1)]
    cover = dict(COVER, end_serial=7)
    rec = reconcile(cards, cover, None)
    assert rec["missing_serials"] == [3]
    pages = A.serial_pages(cards, rec, [3, 4, 5, 6])
    assert set(pages) == {3, 4, 5}          # the gap lies between pages 3 and 4; neighbours 3..5
    assert "missing serial 3" in pages[3]


def test_repeated_serial_tasks_both_cards():
    cards = _good_cards()
    cards[2]["values"]["Serial No"] = "2"
    cards[2]["cells"]["serial"]["value"] = "2"
    rec = reconcile(cards, COVER, SUMMARY)
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, rec)
    cell_tasks = [t for t in tasks if t.trigger == "serial_missing_or_repeated" and t.scope == "cell"]
    assert sorted(t.card_index for t in cell_tasks) == [2, 3]


def test_cell_triggers_by_cause():
    cards = _good_cards()
    cards[0]["unresolved"] = {"Name": "Reads disagree"}
    cards[1]["unresolved"] = {"Age": "No valid read"}
    cards[5]["unresolved"] = {"House No": "Reads disagree"}      # Deleted (stamped) card
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY))
    got = {(t.card_index, t.column): t.trigger for t in tasks if t.scope == "cell"}
    assert got == {(1, "Name"): "engines_disagree", (2, "Age"): "blank_or_invalid", (6, "House No"): "stamp_covers_text"}


def test_duplicate_active_voter_id_rereads_both_cards_only_among_active():
    cards = _good_cards()
    cards[1]["values"]["Voter ID"] = cards[0]["values"]["Voter ID"]
    cards[5]["values"]["Voter ID"] = cards[0]["values"]["Voter ID"]   # Deleted row: not a duplicate
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY))
    dup = [t for t in tasks if t.trigger == "duplicate_active_voter_id"]
    assert sorted(t.card_index for t in dup) == [1, 2]


def test_excel_differs_after_reopen():
    cards = _good_cards()
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY),
                              reopen={"ok": False, "mismatches": [{"row": 2}]})
    assert [t.trigger for t in tasks] == ["excel_differs"]


def test_unknown_layout_stops_everything_else():
    page_res = {1: {"page": 1, "page_type": "UNKNOWN", "cards": []}, 2: {"page": 2, "page_type": "UNKNOWN", "cards": []}}
    tasks = A.build_work_list(page_res, [], {"found": False}, None, reconcile([], None, None))
    assert [t.trigger for t in tasks] == ["unknown_layout"]


def test_human_edited_cells_are_never_tasks():
    cards = _good_cards()
    cards[0]["unresolved"] = {"Name": "Reads disagree", "Age": "Reads disagree"}
    cards[0]["human_edits"] = {"Name": {"value": "TEST NAME"}}
    tasks = A.build_work_list(_doc(cards), cards, COVER, SUMMARY, reconcile(cards, COVER, SUMMARY))
    assert [(t.card_index, t.column) for t in tasks] == [(1, "Age")]


def test_every_trigger_has_an_action():
    assert set(A.TRIGGERS) == {"counts_unreadable", "unknown_page", "worker_crashed", "fewer_cards",
                               "serial_missing_or_repeated", "engines_disagree", "blank_or_invalid",
                               "stamp_covers_text", "duplicate_active_voter_id", "excel_differs", "unknown_layout"}


def test_deleted_then_readded_is_only_a_suggestion():
    cards = _good_cards()
    cards[5]["values"]["Voter ID"] = cards[4]["values"]["Voter ID"]
    cards[5]["cells"]["epic"]["value"] = cards[4]["values"]["Voter ID"]
    before = [dict(c["values"]) for c in cards]
    sug = A.deleted_readded_suggestions(cards)
    assert len(sug) == 1 and sug[0]["deleted_serial"] == "6" and sug[0]["active_serial"] == "5"
    assert [c["values"] for c in cards] == before      # nothing copied


# ---------------------------------------------------------------------------------------------
# Step 3: page, card, serial and count recovery
# ---------------------------------------------------------------------------------------------

def test_crashed_page_is_recorded_not_fatal(monkeypatch):
    from src.engine import run as R

    def boom(pdf, idx, crops, mode):
        if idx == 1:
            raise RuntimeError("worker died")
        return {"page": idx + 1, "page_type": "VOTER_GRID", "cards": [], "card_count": 0}

    monkeypatch.setattr(R, "process_page", boom)
    monkeypatch.setattr(R, "init_worker", lambda: None)
    res = R._run_pages("x.pdf", [1, 2, 3], None, "normal", 1, lambda r: None)
    assert res[2]["page_type"] == "ERROR" and "worker died" in res[2]["error"]
    assert res[1]["page_type"] == res[3]["page_type"] == "VOTER_GRID"


def test_crashed_page_retried_alone_and_used(monkeypatch):
    cards = _good_cards()
    page_res = _doc(cards)
    page_res[4] = {"page": 4, "page_type": "ERROR", "cards": [], "error": "RuntimeError: boom"}
    retried = []

    def alone(pdf, page, crops, mode, timeout):
        retried.append((page, mode))
        return {"page": page, "page_type": "VOTER_GRID", "cards": [], "mode": mode}

    monkeypatch.setattr(A, "_process_alone", alone)
    tasks = [A.Task("worker_crashed", "page", page=4)]
    log = {"pages_replaced": []}
    A.recover_pages("x.pdf", page_res, COVER, tasks, None, 2, 1e18, log)
    assert retried == [(4, "normal")]
    assert page_res[4]["page_type"] == "VOTER_GRID" and log["pages_replaced"][0]["page"] == 4


def test_page_reread_kept_only_when_better():
    cards = [_card(1, idx=1), _card(2, idx=2), _card(4, idx=3)]     # serial 3 missing on page 3
    cover = dict(COVER, end_serial=4, net_total=3, male=2, female=1)
    page_res = _doc(cards)
    better = {"page": 3, "page_type": "VOTER_GRID", "cards": [_card(1, idx=1), _card(2, idx=2), _card(3, idx=3), _card(4, idx=4)]}
    ok, note = A._try_page(page_res, cover, 3, better, "fewer_cards")
    assert ok and "serial problems 1 -> 0" in note
    worse = {"page": 3, "page_type": "VOTER_GRID", "cards": [_card(1, idx=1), _card(1, idx=2), _card(4, idx=3), _card(5, idx=4)]}
    ok, _ = A._try_page(page_res, cover, 3, worse, "fewer_cards")
    assert not ok


def test_unknown_page_kept_when_reclassified():
    page_res = _doc(_good_cards(), {7: "UNKNOWN"})
    ok, note = A._try_page(page_res, COVER, 7, {"page": 7, "page_type": "SUMMARY", "cards": []}, "unknown_page")
    assert ok and "UNKNOWN -> SUMMARY" in note
    ok, _ = A._try_page(page_res, COVER, 7, {"page": 7, "page_type": "UNKNOWN", "cards": []}, "unknown_page")
    assert not ok


def test_unknown_layout_stops_with_samples(monkeypatch, tmp_path):
    monkeypatch.setattr(A, "save_layout_samples", lambda pdf, out: [str(tmp_path / "page_01.png")])
    page_res = {1: {"page": 1, "page_type": "UNKNOWN", "cards": []}}
    log = A.run_agent("x.pdf", page_res, [], {"found": False}, None, reconcile([], None, None), str(tmp_path), 1, 5)
    assert log["stopped"] == "unknown_layout" and log["samples"]
    log = A.run_agent("x.pdf", page_res, [], {"found": False}, None, reconcile([], None, None), str(tmp_path), 1, 5,
                      approve_layout=True)
    assert log["stopped"] != "unknown_layout"


def test_time_limit_is_configurable(monkeypatch):
    assert A.time_limit_s() == 120.0
    monkeypatch.setenv("PDF2XL_AGENT_SECONDS", "45")
    assert A.time_limit_s() == 45.0
    assert A.time_limit_s(10) == 10.0


def test_cover_counts_recovered_from_new_crops():
    import pytest
    from pathlib import Path

    pdf = Path(__file__).resolve().parent.parent / "data" / "fixtures" / "Booth 23 KAVURUVARIPALLE.pdf"
    if not pdf.exists():
        pytest.skip("local fixture not present")
    import pymupdf
    from src.engine.cover import parse_cover_counts
    from src.engine.pages import deskew_gray, load_page_gray

    with pymupdf.open(str(pdf)) as doc:
        g, _ = deskew_gray(load_page_gray(doc, 0)[0])
    printed = parse_cover_counts(g)                     # what extraction reads; never hardcoded here
    page_res = {1: {"page": 1, "page_type": "COVER", "cards": [], "cover": {"found": False, "note": "simulated"}}}
    log = {"counts": []}
    A.recover_counts(str(pdf), page_res, [A.Task("counts_unreadable", "doc")], log)
    got = page_res[1]["cover"]
    assert got["found"] and (got["start_serial"], got["end_serial"], got["net_total"]) == \
        (printed["start_serial"], printed["end_serial"], printed["net_total"])
    assert all(s.startswith("agent_") or s == "summary page agrees" for s in got["sources"])
