"""Milestone 5 tests: Voter lifecycle (Main->Additions->Deletions->Corrections), strict reconciliation verdicts, 8-sheet report, and reopened Excel verification."""

import openpyxl
from PIL import Image

from src.export.audited_exporter import AuditedExcelExporter
from src.validation.lifecycle import VoterLifecycleEngine
from src.validation.reconciler import LifecycleReconciler


def test_voter_lifecycle_order_section_matching_and_no_name_merging():
    eng = VoterLifecycleEngine()
    main_cards = [
        {"card_id": "P3_C1", "page_no": 3, "card_index": 1, "section_name": "Sec 1", "serial_no": "1", "voter_id": "WWB1111111", "name": "ALICE", "relation_type": "Husband", "relative_name": "BOB", "house_no": "01-2", "age": 32, "gender": "Female"},
        {"card_id": "P3_C2", "page_no": 3, "card_index": 2, "section_name": "Sec 1", "serial_no": "2", "voter_id": "WWB2222222", "name": "ALICE", "relation_type": "Father", "father_name": "RAO", "house_no": "1-3/A", "age": 40, "gender": "Female"},
        {"card_id": "P3_C3", "page_no": 3, "card_index": 3, "section_name": "Sec 1", "serial_no": "3", "voter_id": "WWB3333333", "name": "CHARLIE", "relation_type": "Father", "father_name": "DAVE", "house_no": "2-4", "age": 50, "gender": "Male", "stamp_deleted": True, "deletion_code": "S"},
    ]
    additions = [
        {"card_id": "P10_C1", "page_no": 10, "card_index": 1, "section_name": "Sec 2", "serial_no": "1", "voter_id": "WWB4444444", "name": "EMMA", "relation_type": "Father", "father_name": "FRANK", "house_no": "09/1", "age": 25, "gender": "Female"},
    ]
    # Deletion by Voter ID removes WWB2222222; mismatched Voter ID with same name 'ALICE' never merges on name alone!
    deletions = [
        {"card_id": "P11_C1", "page_no": 11, "card_index": 1, "section_name": "Sec 1", "serial_no": "2", "voter_id": "WWB2222222", "name": "ALICE", "deletion_code": "E"},
    ]
    corrections = [
        {"card_id": "P12_C1", "page_no": 12, "card_index": 1, "section_name": "Sec 1", "serial_no": "1", "voter_id": "WWB1111111", "house_no": "01-99"},
    ]

    res = eng.process(main_cards, additions, deletions, corrections)
    assert len(res["current_voters"]) == 2
    assert len(res["deleted_voters"]) == 2

    v1 = [v for v in res["current_voters"] if v["voter_id"] == "WWB1111111"][0]
    assert v1["house_no"] == "01-99"
    assert v1["lifecycle_state"] == "corrected"
    # Husband card Father Name stays blank with NOT_APPLICABLE (never MISSING!)
    assert v1["father_name"] == ""
    assert v1["field_statuses"]["Father Name"] == "NOT_APPLICABLE"

    v4 = [v for v in res["current_voters"] if v["voter_id"] == "WWB4444444"][0]
    assert v4["lifecycle_state"] == "added"
    assert res["correction_logs"][0]["before"] == "01-2"
    assert res["correction_logs"][0]["after"] == "01-99"


def test_reconciler_unconfirmed_not_verified_and_verified_verdicts(tmp_path):
    rec = LifecycleReconciler()
    current = [
        {"voter_uid": "V1", "page_no": 3, "card_index": 1, "card_id": "P3_C1", "section_name": "Sec 1", "serial_no": "1", "voter_id": "WWB1111111", "name": "ALICE", "relation_type": "Father", "father_name": "BOB", "house_no": "01-2", "age": 32, "gender": "Female", "field_statuses": {"Serial No": "AUTO_ACCEPTED", "Voter ID": "AUTO_ACCEPTED", "Name": "AUTO_ACCEPTED", "Father Name": "AUTO_ACCEPTED", "House No": "AUTO_ACCEPTED", "Age": "AUTO_ACCEPTED", "Gender": "AUTO_ACCEPTED"}, "lifecycle_state": "active", "overall_status": "AUTO_ACCEPTED", "change_history": []},
    ]
    # No summary counts -> UNCONFIRMED
    r_unc = rec.reconcile(current, current, [], cards_detected_total=1, summary_expected=None)
    assert r_unc["verdict"] == "UNCONFIRMED"

    # With summary match and 0 unresolved cells -> VERIFIED
    r_ok = rec.reconcile(current, current, [], cards_detected_total=1, summary_expected={"net_total": 1, "net_male": 0, "net_female": 1, "net_third": 0, "deletions_total": 0})
    assert r_ok["verdict"] == "VERIFIED"

    # Even 1 NEEDS_REVIEW cell -> NEVER VERIFIED!
    current_nr = [dict(current[0], field_statuses={**current[0]["field_statuses"], "House No": "NEEDS_REVIEW"})]
    r_bad = rec.reconcile(current_nr, current_nr, [], cards_detected_total=1, summary_expected={"net_total": 1, "net_male": 0, "net_female": 1, "net_third": 0, "deletions_total": 0})
    assert r_bad["verdict"] == "NOT VERIFIED"

    # Export and round-trip verify with embedded crop image
    crop_p = tmp_path / "c1.png"
    Image.new("RGB", (200, 90), "white").save(crop_p)
    current_nr[0]["crop_image_path"] = str(crop_p)
    exp = AuditedExcelExporter()
    out = exp.export_all(
        pdf_stem="Test Roll 1",
        output_dir=tmp_path,
        current_voters=current_nr,
        deleted_voters=[],
        all_records=current_nr,
        correction_logs=[],
        reconciliation=r_bad,
        pages_audit=[{"page_no": 4, "page_type": "UNKNOWN", "status": "REVIEW", "evidence": "Unrecognized"}],
    )
    assert out["roundtrip_verification"]["verified"] is True
    assert len(out["roundtrip_verification"]["report_sheets"]) == 8
    vwb = openpyxl.load_workbook(out["voters_xlsx"])
    assert vwb["Voters"].cell(2, 5).number_format == "@"
    assert vwb["Voters"].cell(2, 5).value == "01-2"
    vwb.close()
