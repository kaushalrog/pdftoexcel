"""Human fix for yellow cells (synthetic data only)."""

import json

import openpyxl
import pytest

from src.engine import human as H
from src.engine.card_reader import derive_row
from tests.test_agent import COVER, SUMMARY, _good_cards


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
    ("Name", "", "blank"), ("Other Relation", "TEST NAME", "Husband: NAME"),
])
def test_validation_messages(column, value, err):
    card = _good_cards()[0]
    with pytest.raises(H.EditError, match=err):
        H.validate(card, column, value)


def test_relation_rules_for_human_edits():
    card = _good_cards()[0]                                   # a Father card
    with pytest.raises(H.EditError, match="Father Name"):
        H.validate(card, "Other Relation", "Husband: TEST NAME")
    card["relation_type"] = "Husband"
    with pytest.raises(H.EditError, match="Other Relation"):
        H.validate(card, "Father Name", "TEST NAME")
    shown, change = H.validate(card, "Other Relation", "husband: TEST NAME")
    assert shown == "Husband: TEST NAME" and change == {"cell": ("rel", "TEST NAME"), "relation_type": "Husband"}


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
