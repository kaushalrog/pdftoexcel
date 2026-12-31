"""Milestone 6 tests: Role-based auth, ReviewService Excel/SQLite edits, Reject/Unreadable unresolved states, and CorrectionStore 70/15/15 split."""

import openpyxl
from fastapi.testclient import TestClient
from PIL import Image

from src.db.sqlite_store import SQLiteStore
from src.export.audited_exporter import AuditedExcelExporter
from src.feedback.correction_store import CorrectionStore
from src.review.review_service import ReviewService
from src.review import router as rmod
from src.security.auth import AuthManager
from server import app


def test_role_based_auth_and_review_decisions_update_excel_and_feedback(tmp_path):
    store = SQLiteStore(tmp_path / "m6.db")
    auth = AuthManager(store=store, enforce=True)
    cstore = CorrectionStore(store=store, feedback_dir=tmp_path / "fb")
    rsvc = ReviewService(store=store, correction_store=cstore)

    auth.create_user("alice_viewer", "pw1", role="viewer")
    auth.create_user("bob_reviewer", "pw2", role="reviewer")
    auth.create_user("carol_admin", "pw3", role="admin")

    # Seed job + voter + Excel workbook
    job_dir = tmp_path / "job1"
    crop_p = tmp_path / "card_1.png"
    Image.new("RGB", (220, 100), "white").save(crop_p)

    store.create_job("j1", "roll_test.pdf", "hash_roll_1", 1024, output_dir=str(job_dir))
    voter = {
        "voter_uid": "V1",
        "page_no": 3,
        "card_index": 1,
        "card_id": "P003_C01",
        "section_name": "Sec 1",
        "serial_no": "1",
        "voter_id": "WWB1234567",
        "name": "RAVI",
        "father_name": "SUBBA RAO",
        "relation_type": "Father",
        "relative_name": "SUBBA RAO",
        "house_no": "5-34/8",
        "age": 30,
        "gender": "Male",
        "lifecycle_state": "active",
        "overall_status": "NEEDS_REVIEW",
        "field_statuses": {
            "Serial No": "AUTO_ACCEPTED",
            "Voter ID": "AUTO_ACCEPTED",
            "Name": "AUTO_ACCEPTED",
            "Father Name": "AUTO_ACCEPTED",
            "House No": "NEEDS_REVIEW",
            "Age": "AUTO_ACCEPTED",
            "Gender": "AUTO_ACCEPTED",
        },
        "field_evidence": {"House No": {"alternatives": ["5-34/8", "5-36/B"]}},
        "change_history": [],
        "crop_image_path": str(crop_p),
    }
    store.upsert_voters_bulk("j1", [voter])
    exporter = AuditedExcelExporter()
    xl_info = exporter.export_all("roll_test", job_dir, [voter], [], [voter], [], {"verdict": "NOT VERIFIED", "checks": [], "pages_involved": [3]})
    voters_xl = xl_info["voters_xlsx"]

    # Point router module singletons to isolated test instances temporarily
    orig_store, orig_auth, orig_svc = rmod.store, rmod.auth_manager, rmod.review_service
    rmod.store, rmod.auth_manager, rmod.review_service = store, auth, rsvc
    try:
        client = TestClient(app)

        # Unauthenticated edit fails with 401 when enforce=True
        r401 = client.post("/api/v2/review/j1/decision", json={"voter_uid": "V1", "field_name": "House No", "decision": "EDIT_APPROVE", "new_value": "5-36/B", "voters_xlsx_path": voters_xl})
        assert r401.status_code == 401

        # Viewer gets 403
        tok_v = client.post("/api/auth/login", json={"username": "alice_viewer", "password": "pw1"}).json()["token"]
        r403 = client.post("/api/v2/review/j1/decision", headers={"Authorization": f"Bearer {tok_v}"}, json={"voter_uid": "V1", "field_name": "House No", "decision": "EDIT_APPROVE", "new_value": "5-36/B", "voters_xlsx_path": voters_xl})
        assert r403.status_code == 403

        # Reviewer edits House No -> updates SQLite, Excel, clears yellow fill, captures CorrectionStore crop + split
        tok_r = client.post("/api/auth/login", json={"username": "bob_reviewer", "password": "pw2"}).json()["token"]
        r200 = client.post("/api/v2/review/j1/decision", headers={"Authorization": f"Bearer {tok_r}"}, json={"voter_uid": "V1", "field_name": "House No", "decision": "EDIT_APPROVE", "new_value": "5-36/B", "voters_xlsx_path": voters_xl})
        assert r200.status_code == 200
        body = r200.json()
        assert body["excel_updated"] is True
        assert body["new_status"] == "HUMAN_CORRECTED"
        assert body["split"] in ("train", "val", "test")

        wb = openpyxl.load_workbook(voters_xl)
        c_house = wb["Voters"].cell(2, 5)
        assert c_house.value == "5-36/B"
        assert c_house.number_format == "@"
        assert c_house.fill.fill_type is None
        wb.close()

        # Reviewer marks Name UNREADABLE -> MUST stay blank, yellow, unresolved MISSING
        r_un = client.post("/api/v2/review/j1/decision", headers={"Authorization": f"Bearer {tok_r}"}, json={"voter_uid": "V1", "field_name": "Name", "decision": "UNREADABLE", "voters_xlsx_path": voters_xl})
        assert r_un.status_code == 200
        assert r_un.json()["new_status"] == "MISSING"
        wb2 = openpyxl.load_workbook(voters_xl)
        assert (wb2["Voters"].cell(2, 3).value or "") == ""
        assert wb2["Voters"].cell(2, 3).fill.fill_type == "solid"
        wb2.close()

        # CorrectionStore captured both samples & preserved source PDF hash split cleanly
        samples = cstore.list_samples(approved_only=False)
        assert len(samples) == 2
        assert samples[0]["original_pred"] == "5-34/8"
        assert samples[0]["corrected_value"] == "5-36/B"
        assert samples[0]["reviewer"] == "bob_reviewer"
        assert CorrectionStore.assign_pdf_split("locked_test_sha", locked_test_hashes={"locked_test_sha"}) == "test"
    finally:
        rmod.store, rmod.auth_manager, rmod.review_service = orig_store, orig_auth, orig_svc
