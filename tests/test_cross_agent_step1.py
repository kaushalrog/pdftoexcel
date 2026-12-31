"""Step 1 unit tests for Reverse Cross-Verification Agent Work List generation."""

from pathlib import Path
import fitz
import openpyxl

from src.cross_verifier_agent.models import ProblemCategory
from src.cross_verifier_agent.worklist import build_work_list


def test_step1_work_list_flags_pages_missing_serials_blanks_invalids_and_summary(tmp_path):
    pdf_path = tmp_path / "sample.pdf"
    doc = fitz.open()
    for i in range(4):
        page = doc.new_page(width=595, height=842)
        page.insert_text((40, 60), f"Page {i + 1}")
    doc.save(str(pdf_path))
    doc.close()

    voters_path = tmp_path / "voters.xlsx"
    wb_v = openpyxl.Workbook()
    ws_v = wb_v.active
    ws_v.title = "Voters"
    ws_v.append(["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"])
    ws_v.append(["1", "ABC1234567", "RAJU", "KUMAR", "1-10", 30, "Male"])
    ws_v.append(["3", "BAD_ID", "SITA", "", "1-11", 15, "Maie"])  # Missing serial 2; BAD_ID; Age 15; Gender Maie; Husband non-father blank
    wb_v.save(str(voters_path))

    rep_path = tmp_path / "verification_report.xlsx"
    wb_r = openpyxl.Workbook()
    ws_s = wb_r.active
    ws_s.title = "Summary & Checks"
    ws_s.append(["Summary Count Metric", "Roll Summary Page", "Pipeline Extracted", "Match?"])
    ws_s.append(["Mother Roll Total", 3, 2, "FAIL"])
    ws_s.append(["Net Male", 2, 1, "FAIL"])

    ws_p = wb_r.create_sheet("Page & Supplement Log")
    ws_p.append(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"])
    ws_p.append([1, "COVER", 0, 0.0, "OK"])
    ws_p.append([2, "VOTER_GRID", 2, 0.0, "OK"])
    ws_p.append([3, "UNKNOWN", 0, 0.0, "classification failed"])
    # Page 4 omitted from Page Log -> detected missing

    ws_nf = wb_r.create_sheet("Non-Father Relations")
    ws_nf.append(["Page", "Card", "Serial No", "Voter ID", "Name", "Relation Type", "Relation Name"])
    ws_nf.append([2, 2, 3, "BAD_ID", "SITA", "Husband", "RAMA"])
    wb_r.save(str(rep_path))

    wl, _ = build_work_list(pdf_path, voters_path, rep_path, human_protected_keys={("1", "Name")})
    assert wl.total_pdf_pages == 4
    assert wl.missing_serials == [2]
    assert wl.blank_non_father_cells == 0  # SITA has Husband relation -> Father Name blank is NOT counted blank!
    cats = wl.category_counts
    assert cats.get(ProblemCategory.PAGE_FAILED_OR_SKIPPED.value, 0) == 2  # Pages 3 & 4
    assert cats.get(ProblemCategory.SERIAL_MISSING.value, 0) == 1
    assert cats.get(ProblemCategory.CELL_BLANK_OR_INVALID.value, 0) >= 3  # BAD_ID, Age 15, Gender Maie
    assert cats.get(ProblemCategory.COUNTS_DIFFER_FROM_SUMMARY.value, 0) == 2
