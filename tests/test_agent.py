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


# ---------------------------------------------------------------------------------------------
# Step 4: decision rules for re-read fields
# ---------------------------------------------------------------------------------------------

def test_decide_needs_both_engines_on_the_new_crop():
    v, _ = A.decide("age", [("rapid_ag_pad", "45"), ("tess_ag_pad", "45")], [("tess", "46"), ("rapid", "48")])
    assert v == "45"
    v, why = A.decide("age", [("rapid_ag_pad", "45"), ("rapid_ag_zoom2", "45")], [])
    assert v is None and "do not agree" in why                       # same engine twice is not enough
    v, _ = A.decide("house", [("rapid_ag_pad", "1-45"), ("tess_ag_pad", "1-4S")], [])
    assert v is None


def test_decide_rejects_conflict_with_earlier_two_engine_read():
    old = [("tess", "55"), ("rapid", "55")]
    v, why = A.decide("age", [("rapid_ag_zoom2", "65"), ("tess_ag_zoom2", "65")], old)
    assert v is None and "conflicts" in why


def test_decide_never_replaces_a_confirmed_value():
    v, why = A.decide("serial", [("rapid_ag_pad", "17"), ("tess_ag_pad", "17")], [], old_value="71", old_resolved=True)
    assert v is None and "confirmed" in why
    v, _ = A.decide("serial", [("rapid_ag_pad", "71"), ("tess_ag_pad", "71")], [], old_value="71", old_resolved=True)
    assert v == "71"


def test_decide_validates_and_classes_gender():
    v, _ = A.decide("gender", [("rapid_ag_light", "Femaie"), ("tess_ag_light", "Female")], [])
    assert v == "Female"
    v, _ = A.decide("epic", [("rapid_ag_pad", "ABC123350"), ("tess_ag_pad", "ABC123350")], [])
    assert v is None                                                   # agreed but invalid (9 chars)


def _name_attempt(reads, img_reads):
    from src.engine.card_reader import CardCell

    c = CardCell("name")
    for m, v in reads:
        c.add(m, v)
    c.img_reads = img_reads
    return c


def test_agent_name_needs_unanimous_letters():
    ok = _name_attempt([("rapid_ag_pad_words", "SITARA E"), ("tess_ag_pad_words", "SITARA E"), ("rapid_ag_pad", "SITARAE")],
                       [("rapid", "SITARA E", []), ("tess", "SITARA E", [])])
    assert A._name_value(ok) == "SITARA E"
    dropped = _name_attempt([("rapid_ag_zoom2", "test thenepall"), ("tess_ag_zoom2", "test thenepall"),
                             ("tess_ag_zoom2_words", "test thenepalll")], [("rapid", "test thenepall", [])])
    assert A._name_value(dropped) is None                              # one read has another letter


def test_agent_name_rejects_a_disputed_space():
    c = _name_attempt([("rapid_ag_pad_words", "XYZ.SAMPLANATESTY"), ("tess_ag_pad_words", "XYZ.SAMPLANATESTY")],
                      [("rapid", "XYZ.SAMPLANATESTY", []), ("tess", "XYZ.SAMPLANATESTY", [])])
    assert A._name_value(c, [("tess", "XYZ.SAMPLAN ATESTY")]) is None  # an earlier line read saw a space


def test_agent_name_never_guesses_stroke_case():
    c = _name_attempt([("rapid_ag_pad_words", "PI. SAMPLEENA"), ("tess_ag_pad_words", "Pl. SAMPLEENA")],
                      [("rapid", "P|. SAMPLEENA", []), ("tess", "Pl. SAMPLEENA", [])])
    assert A._name_value(c) is None


def test_relation_label_without_colon():
    assert A.relation_label_prefix("FathersNameTESTNAME") == "father"
    assert A.relation_label_prefix("HusandsName TEST") == "husband"
    assert A.relation_label_prefix("Name: TEST") == ""


def test_methods_are_new_and_at_most_five_per_cause():
    extraction_tags = {"tess", "rapid", "tess_alt", "tess_wl", "rapid_words", "tess_words", "rapid_words_x1",
                       "tess_words_x4", "rapid_gamma", "tess_gamma", "rapid_clean", "tess_clean",
                       "rapid_words_clean", "tess_words_clean", "rapid_x3", "tess_x4", "rapid_ageline", "tess_ageline"}
    for cause, plan in A.METHOD_PLANS.items():
        assert len(plan) <= A.MAX_ATTEMPTS and len(set(plan)) == len(plan)
        assert all(m.startswith("ag_") and m not in extraction_tags for m in plan)


def test_stamp_variants_remove_oblique_strokes_only():
    import cv2
    import numpy as np

    from src.engine import ocr as O

    O.set_scale(385)
    img = np.full((60, 300), 255, np.uint8)
    cv2.putText(img, "TEST 12", (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 0, 2)
    stamped = img.copy()
    cv2.line(stamped, (20, 58), (120, 0), 90, 2)                      # a long ~30 deg stroke
    for name in A.STAMP_VARIANTS:
        out = A.stamp_variant(stamped, name)
        assert out.shape == img.shape
        # most of the stroke is gone, the text keeps most of its ink
        stroke = (stamped < 200) & (img >= 200)
        assert (out[stroke] >= 200).mean() > 0.5, name
        assert ((out < 200) & (img < 200)).sum() > 0.7 * (img < 200).sum(), name


def test_excel_differs_is_rewritten_and_verified_again(monkeypatch, tmp_path):
    from src.engine import run as R

    cards = _good_cards()
    rec = reconcile(cards, COVER, SUMMARY)
    calls = {"write": 0, "verify": 0}
    real_write = R.write_workbook

    def write(*a, **k):
        calls["write"] += 1
        return real_write(*a, **k)

    def verify(path, cards_, rec_):
        calls["verify"] += 1
        return {"ok": calls["verify"] > 1, "problems": [] if calls["verify"] > 1 else ["row 2 Name differs"]}

    monkeypatch.setattr(R, "write_workbook", write)
    monkeypatch.setattr(R, "verify_written", verify)
    _, reopen, rewrites = R.export_workbook(tmp_path / "t_voters.xlsx", cards, rec, COVER, SUMMARY, {"pdf_name": "t.pdf"})
    assert reopen["ok"] and calls == {"write": 2, "verify": 2}
    assert rewrites == [{"attempt": 1, "problems": ["row 2 Name differs"]}]


def _text_img(txt, w=260):
    import cv2
    import numpy as np

    img = np.full((40, w), 255, np.uint8)
    cv2.putText(img, txt, (6, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)
    return img


def test_glyph_check_rejects_dropped_characters():
    from src.engine import ocr as O

    O.set_scale(385)
    img = _text_img("4-23")
    assert A.glyph_problem("house", "4", [img])            # both engines said "4": the image has 3 glyphs
    assert A.glyph_problem("house", "4-23", [img]) == ""
    O.set_scale(800)            # the synthetic font leaves 3 px between digits: at this scale that is a letter gap
    assert A.glyph_problem("age", "3", [_text_img("39")])
    assert A.glyph_problem("age", "39", [_text_img("39")]) == ""


def test_house_ending_in_a_bare_bar_is_not_accepted():
    import cv2

    from src.engine import ocr as O

    O.set_scale(385)
    img = _text_img("5-78/")
    cv2.line(img, (img.shape[1] - 150, 9), (img.shape[1] - 150, 31), 0, 2)   # a plain vertical bar after the slash
    img = img[:, :img.shape[1] - 140]
    assert "bare bar" in A.glyph_problem("house", "5-78/1", [img])


def test_value_read_twice_before_blocks_a_different_agreement():
    old = [("tess", "5-78/I"), ("tess_gamma", "5-78/I"), ("rapid", "5-78/1")]
    v, why = A.decide("house", [("rapid_ag_pad", "5-78/1"), ("tess_ag_pad", "5-78/1")], old)
    assert v is None and "read twice" in why


def test_serial_outside_printed_range_is_not_a_valid_read():
    old = [("tess", "913"), ("tess_wl", "913"), ("rapid", "513"), ("rapid_gamma", "513")]
    v, _ = A.decide("serial", [("rapid_ag_psm7", "513"), ("tess_ag_psm7", "513")], old, serial_range=(1, 640))
    assert v == "513"
    v, _ = A.decide("serial", [("rapid_ag_psm7", "913"), ("tess_ag_psm7", "913")], [], serial_range=(1, 640))
    assert v is None


def test_house_value_missing_a_visible_hyphen_is_rejected():
    from src.engine import ocr as O

    O.set_scale(385)
    img = _text_img("5-2")
    assert "hyphen" in A.glyph_problem("house", "52", [img])
    assert A.glyph_problem("house", "5-2", [img]) == ""


def test_agent_name_spacing_must_match_tesseract_line_reads():
    c = _name_attempt([("rapid_ag_light_words", "Y . TESTNAME"), ("tess_ag_light_words", "Y . TESTNAME"),
                       ("tess_ag_light", "Y .TESTNAME")],
                      [("rapid", "Y . TESTNAME", []), ("tess", "Y . TESTNAME", [])])
    assert A._name_value(c) is None


def test_serial_confirmed_on_another_card_is_not_a_competitor():
    old = [("tess", "92"), ("tess_wl", "92"), ("rapid", "52")]
    new = [("rapid_ag_psm7", "52"), ("tess_ag_psm7", "52")]
    assert A.decide("serial", new, old, serial_range=(1, 248))[0] is None
    assert A.decide("serial", new, old, serial_range=(1, 248), taken_serials={"92"})[0] == "52"
    assert A.decide("serial", [("rapid_ag_psm7", "92"), ("tess_ag_psm7", "92")], [], taken_serials={"92"})[0] is None


def test_agent_name_rejects_a_case_dispute():
    c = _name_attempt([("rapid_ag_light_words", "Testkannaiah"), ("tess_ag_light_words", "Testkannaiah"),
                       ("tess_ag_light", "Testkannaiah")],
                      [("rapid", "Testkannaiah", []), ("tess", "Testkannaiah", [])])
    assert A._name_value(c, [("tess", "TestKannaiah")]) is None
    assert A._name_value(c, []) == "Testkannaiah"
