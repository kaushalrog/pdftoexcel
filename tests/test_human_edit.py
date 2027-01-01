"""Human fix for yellow cells (synthetic data only)."""

import ctypes
import json
import sys
from contextlib import contextmanager

import openpyxl
import pytest

from src.engine import human as H
from src.engine.card_reader import derive_row
from tests.test_agent import COVER, SUMMARY, _good_cards


@contextmanager
def excel_style_lock(path):
    """Hold the file open with read sharing only, as Microsoft Excel does: it cannot be replaced meanwhile."""
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    h = k.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0, None)   # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    try:
        yield
    finally:
        k.CloseHandle(h)


def _job(tmp_path, cards):
    xlsx = tmp_path / "t_voters.xlsx"
    log = {"pdf": "t.pdf", "output_file": str(xlsx), "cover": COVER, "cards": cards,
           "pages": [{"page": 9, "page_type": "SUMMARY", "summary": dict(SUMMARY, mother_total=6, additions_total=0, deletions_total=1)}],
           "agent": {"cleared": 0, "confirmed": 0, "still_yellow": 0}}
    for c in cards:
        derive_row(c)
    (tmp_path / "run_log.json").write_text(json.dumps(log), encoding="utf-8")
    return xlsx


def _yellow_name_cards():
    cards = _good_cards()
    cards[0]["cells"]["name"].update(value="TEST NAMF", resolved=False, reason="Reads disagree")
    cards[0]["unresolved"] = {"Name": "Reads disagree"}
    return cards


def test_edit_clears_yellow_rewrites_workbook_and_verifies(tmp_path):
    xlsx = _job(tmp_path, _yellow_name_cards())
    res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"}])
    assert res["ok"] and res["yellow_cells"] == 0 and res["verdict"] == "VERIFIED" and res["reopen_ok"]
    ws = openpyxl.load_workbook(xlsx)["Voters"]
    assert ws.cell(2, 3).value == "TEST NAME" and ws.cell(2, 3).fill.fill_type is None
    log = json.loads((tmp_path / "run_log.json").read_text(encoding="utf-8"))
    edit = log["cards"][0]["human_edits"]["Name"]
    assert edit["value"] == "TEST NAME" and edit["old_value"] == "TEST NAMF" and edit["at"]
    assert log["human_edit_log"][0]["column"] == "Name"
    ck = openpyxl.load_workbook(xlsx)["Check"]
    assert any("Human-edited cells (1)" == str(c.value) for row in ck.iter_rows() for c in row)


def test_not_verified_while_any_yellow_cell_is_left(tmp_path):
    cards = _yellow_name_cards()
    cards[1]["cells"]["age"].update(resolved=False, reason="Reads disagree")
    cards[1]["unresolved"] = {"Age": "Reads disagree"}
    _job(tmp_path, cards)
    res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"}])
    assert res["ok"] and res["yellow_cells"] == 1 and res["verdict"] == "NOT VERIFIED"


def test_invalid_edit_changes_nothing(tmp_path):
    _job(tmp_path, _yellow_name_cards())
    before = (tmp_path / "run_log.json").read_text(encoding="utf-8")
    res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"},
                                   {"page": 3, "card": 2, "column": "Age", "value": "7"}])
    assert not res["ok"] and "18 to 120" in res["errors"][0]["error"]
    assert (tmp_path / "run_log.json").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("column,value,err", [
    ("Voter ID", "AB12", "3 letters"), ("Gender", "M", "Male, Female"), ("Status", "Gone", "Active or Deleted"),
    ("Name", "", "card prints nothing"), ("Other Relation", "TEST NAME", "Husband: NAME"),
])
def test_validation_messages(column, value, err):
    card = _good_cards()[0]
    with pytest.raises(H.EditError, match=err):
        H.validate(card, column, value)


def test_relation_rules_for_human_edits():
    """The person reading the card decides the relation; the two relation columns never both hold a value."""
    cards = _good_cards()
    card = cards[0]                                           # a Father card
    shown, change = H.validate(card, "Other Relation", "husband: TEST NAME")
    assert shown == "Husband: TEST NAME" and change == {"cell": ("rel", "TEST NAME"), "relation_type": "Husband"}
    H.apply_edit_to_card(card, "Other Relation", "Husband: TEST NAME")
    assert card["values"]["Father Name"] == "" and card["values"]["Other Relation"] == "Husband: TEST NAME"
    H.apply_edit_to_card(card, "Father Name", "TEST FATHER")  # back to a Father card: Other Relation edit dropped
    assert card["relation_type"] == "Father" and card["values"]["Father Name"] == "TEST FATHER"
    assert card["values"]["Other Relation"] == "" and set(card["human_edits"]) == {"Father Name"}
    with pytest.raises(H.EditError, match="Husband: NAME"):
        H.validate(card, "Other Relation", "Husband:")


def test_blank_mark_saves_empty_value_and_clears_yellow():
    card = _good_cards()[0]
    card["cells"]["house"].update(value="1-I", resolved=False, reason="Reads disagree")
    derive_row(card)
    assert "House No" in card["unresolved"]
    H.apply_edit_to_card(card, "House No", "", mark="blank")
    assert card["values"]["House No"] == "" and "House No" not in card["unresolved"]
    assert card["human_edits"]["House No"]["mark"] == "blank" and card["human_edits"]["House No"]["old_value"] == "1-I"
    with pytest.raises(H.EditError, match="Active or Deleted"):
        H.validate(card, "Status", "", mark="blank")


def test_unreadable_mark_stays_yellow_and_is_human_owned(tmp_path):
    from src.engine.agent import is_human

    _job(tmp_path, _yellow_name_cards())
    res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "", "mark": "unreadable"}])
    assert res["ok"] and res["workbook_written"] and res["yellow_cells"] == 1 and res["verdict"] == "NOT VERIFIED"
    card = res["log"]["cards"][0]
    assert card["unresolved"]["Name"] == H.UNREADABLE_REASON and card["values"]["Name"] == "TEST NAMF"
    assert is_human(card, "Name")                             # the agent never re-reads it


def test_edits_are_saved_to_the_job_folder_before_the_workbook(tmp_path):
    _job(tmp_path, _yellow_name_cards())
    H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"}])
    saved = json.loads((tmp_path / H.EDITS_FILE).read_text(encoding="utf-8"))["edits"]
    assert [(e["page"], e["card"], e["column"], e["value"], e["old_value"]) for e in saved] == [(3, 1, "Name", "TEST NAME", "TEST NAMF")]
    assert saved[0]["at"] and saved[0]["by"] == "web"
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob("~saving_*"))


def test_several_edits_in_a_row_all_reach_the_workbook(tmp_path):
    xlsx = _job(tmp_path, _yellow_name_cards())
    seq = [(3, 1, "Name", "TEST NAME"), (3, 2, "Age", "41"), (3, 3, "House No", "2-7/B"), (3, 4, "Father Name", "SAMPLE FATHER"),
           (3, 5, "Voter ID", "xyz7654321"), (3, 2, "Age", "42")]          # the last edit of a cell wins
    for page, card, col, val in seq:
        assert H.apply_edits(tmp_path, [{"page": page, "card": card, "column": col, "value": val}])["workbook_written"]
    ws = openpyxl.load_workbook(xlsx)["Voters"]
    rows = {ws.cell(r, 1).value: [ws.cell(r, c).value for c in range(1, 10)] for r in range(2, ws.max_row + 1)}
    assert rows[1][2] == "TEST NAME" and rows[2][5] == 42 and rows[3][4] == "2-7/B"
    assert rows[4][3] == "SAMPLE FATHER" and rows[5][1] == "XYZ7654321"
    assert len(H.load_saved_edits(tmp_path)) == 6


def test_voter_id_and_house_no_stay_text(tmp_path):
    xlsx = _job(tmp_path, _yellow_name_cards())
    H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "House No", "value": "0012"},
                             {"page": 3, "card": 1, "column": "Voter ID", "value": "ABC0000042"}])
    ws = openpyxl.load_workbook(xlsx)["Voters"]
    for col, want in ((2, "ABC0000042"), (5, "0012")):
        c = ws.cell(2, col)
        assert c.value == want and c.data_type == "s" and c.number_format == "@"


def test_card_not_found_and_bad_mark(tmp_path):
    _job(tmp_path, _yellow_name_cards())
    res = H.apply_edits(tmp_path, [{"page": 99, "card": 1, "column": "Name", "value": "TEST NAME"}])
    assert not res["ok"] and "card not found" in res["errors"][0]["error"]
    res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "X", "mark": "maybe"}])
    assert not res["ok"] and "Unknown mark" in res["errors"][0]["error"]
    assert not (tmp_path / H.EDITS_FILE).exists()
    with pytest.raises(H.JobNotFound):
        H.apply_edits(tmp_path / "nope", [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"}])


@pytest.mark.skipif(sys.platform != "win32", reason="Excel-style file locks are a Windows behaviour")
def test_locked_workbook_keeps_the_edit_and_retry_writes_it(tmp_path):
    xlsx = _job(tmp_path, _yellow_name_cards())
    H.rewrite_workbook(tmp_path)                              # the workbook exists, as after a run
    with excel_style_lock(xlsx):
        res = H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"}])
        assert res["ok"] and res["workbook_written"] is False and "open in another program" in res["message"]
        assert res["verdict"] == "NOT VERIFIED"
        assert H.load_saved_edits(tmp_path)[0]["value"] == "TEST NAME"          # kept on disk
        assert json.loads((tmp_path / "run_log.json").read_text(encoding="utf-8"))["workbook_stale"] is True
    assert openpyxl.load_workbook(xlsx)["Voters"].cell(2, 3).value == "TEST NAMF"  # old file untouched, not corrupt
    res = H.rewrite_workbook(tmp_path)
    assert res["workbook_written"] and res["verdict"] == "VERIFIED"
    assert openpyxl.load_workbook(xlsx)["Voters"].cell(2, 3).value == "TEST NAME"
    assert not list(tmp_path.glob("~saving_*"))


def test_a_new_run_in_the_same_folder_gets_the_human_edits_back(tmp_path):
    """Extraction / agent re-runs never overwrite a human edit (run.py calls reapply_saved_edits)."""
    _job(tmp_path, _yellow_name_cards())
    H.apply_edits(tmp_path, [{"page": 3, "card": 1, "column": "Name", "value": "TEST NAME"},
                             {"page": 3, "card": 2, "column": "Other Relation", "value": "Mother: SAMPLE MOTHER"},
                             {"page": 3, "card": 3, "column": "House No", "value": "", "mark": "blank"}])
    fresh = _yellow_name_cards()                              # what a new extraction reads again
    for c in fresh:
        derive_row(c)
    got = H.reapply_saved_edits(fresh, tmp_path)
    assert got["applied"] == 3 and not got["skipped"]
    assert fresh[0]["values"]["Name"] == "TEST NAME" and "Name" not in fresh[0]["unresolved"]
    assert fresh[1]["values"]["Other Relation"] == "Mother: SAMPLE MOTHER" and fresh[1]["values"]["Father Name"] == ""
    assert fresh[2]["values"]["House No"] == ""
    assert fresh[0]["human_edits"]["Name"]["old_value"] == "TEST NAMF"       # the original old value is kept
    import inspect

    from src.engine import run
    assert inspect.getsource(run.run_single_pdf).count("reapply_saved_edits") == 2


def test_human_edit_wins_over_reads_and_is_never_yellow():
    card = _yellow_name_cards()[0]
    H.apply_edit_to_card(card, "Name", "TEST NAME")
    card["cells"]["name"].update(value="OCR VALUE", resolved=False, reason="Reads disagree")   # a later read
    derive_row(card)
    assert card["values"]["Name"] == "TEST NAME" and "Name" not in card["unresolved"]


def test_gender_edit_is_normalised():
    card = _good_cards()[1]
    shown, _ = H.validate(card, "Gender", "female")
    assert shown == "Female"
