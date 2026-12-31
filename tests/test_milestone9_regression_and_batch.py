"""Milestone 9 regression test: Booth 23 expected invariant checks (not hardcoded design) & batch profile verification."""

from pathlib import Path
import openpyxl
import pytest


BOOTH23_V4_DIR = Path(__file__).resolve().parent.parent / "output" / "booth23_v4"


@pytest.mark.skipif(not (BOOTH23_V4_DIR / "voters.xlsx").exists(), reason="Local Booth 23 fixture output not present")
def test_booth_23_regression_invariants():
    """
    Keep Booth 23 as a regression fixture without relying on hardcoded design rules:
    expected 786 total cards, 750 active exported voters, 36 deleted excluded, exact 7 columns.
    """
    vwb = openpyxl.load_workbook(BOOTH23_V4_DIR / "voters.xlsx", read_only=True)
    vws = vwb["Voters"]
    rows = list(vws.iter_rows(values_only=True))
    assert tuple(rows[0]) == ("Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender")
    assert len(rows) - 1 == 750
    vwb.close()

    rwb = openpyxl.load_workbook(BOOTH23_V4_DIR / "verification_report.xlsx", read_only=True)
    drows = list(rwb["Deleted Entries"].iter_rows(values_only=True))
    assert len(drows) - 1 == 36
    sum_rows = list(rwb["Summary & Checks"].iter_rows(values_only=True))
    verdict_row = [r for r in sum_rows if r and r[0] == "Verification Status"][0]
    # Because unresolved cells remain on Booth 23 degraded 150 DPI scan, must remain NOT VERIFIED (never falsely claim VERIFIED!)
    assert verdict_row[1] == "NOT VERIFIED"
    rwb.close()


def test_milestone9_evaluation_metrics_per_column_row_and_quality():
    """Verify multi-split evaluation computes per-column, full-row, and auto-accept error metrics accurately."""
    from src.evaluation.metrics import evaluate_against_ground_truth

    gt = [
        {
            "pdf": "sample_a.pdf",
            "page_no": 3,
            "card_index": 1,
            "Serial No": "1",
            "Voter ID": "ABC1234567",
            "Name": "A KUMAR",
            "Father Name": "B KUMAR",
            "House No": "1-2/A",
            "Age": "30",
            "Gender": "Male",
            "relation_type": "Father",
            "status": "OK",
        },
        {
            "pdf": "sample_a.pdf",
            "page_no": 3,
            "card_index": 2,
            "Serial No": "2",
            "Voter ID": "XYZ7654321",
            "Name": "S DEVI",
            "Father Name": "",
            "House No": "1-3",
            "Age": "28",
            "Gender": "Female",
            "relation_type": "Husband",
            "status": "OK",
        },
    ]
    active = [
        {
            "_page_no": 3,
            "_card_index": 1,
            "Serial No": "1",
            "Voter ID": "ABC1234567",
            "Name": "A KUMAR",
            "Father Name": "B KUMAR",
            "House No": "1-2/B",  # Auto-accepted House No error
            "Age": "30",
            "Gender": "Male",
        },
        {
            "_page_no": 3,
            "_card_index": 2,
            "Serial No": "2",
            "Voter ID": "XYZ7654321",
            "Name": "S DEVI",
            "Father Name": "",  # Husband relation -> Father Name blank expected, NOT missing/error
            "House No": "1-3",
            "Age": "28",
            "Gender": "Female",
        },
    ]
    res = evaluate_against_ground_truth(gt, active, deleted_rows=[], doubtful_cells=[])
    assert res["card_detection_matched"] == 2
    assert res["full_row_exact"] == 1
    assert res["columns"]["Father Name"]["exact"] == 2
    assert res["columns"]["House No"]["auto_accepted_errors"] == 1
    assert res["columns"]["House No"]["auto_accept_error_rate_pct"] == 50.0
