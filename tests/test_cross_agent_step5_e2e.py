"""Step 5 end-to-end tests for ReverseCrossVerificationAgent (voters_verified.xlsx + report + reopen reconcile)."""

import fitz
import openpyxl
from PIL import Image, ImageDraw

from src.cross_verifier_agent.agent import ReverseCrossVerificationAgent
from tests.test_cross_agent_step2 import _draw_card_on, _get_font


def test_step5_agent_produces_verified_workbook_when_all_cells_resolved(tmp_path):
    img = Image.new("RGB", (1240, 1754), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((40, 20), "Section No and Name 1-MAIN ROAD", fill=(0, 0, 0), font=_get_font(22))
    _draw_card_on(d, 40, 80, 380, 200, 1, "ABC1234567", "RAJU KUMAR", "SURESH", "1-10", 35, "Male")
    _draw_card_on(d, 430, 80, 380, 200, 2, "XYZ9876543", "SITA DEVI", "MOHAN", "1-11", 28, "Female")

    p_png = tmp_path / "p1.png"
    img.save(str(p_png))
    pdf_path = tmp_path / "roll.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=620, height=877)
    pg.insert_image(pg.rect, filename=str(p_png))
    doc.save(str(pdf_path))
    doc.close()

    voters_path = tmp_path / "voters.xlsx"
    wb_v = openpyxl.Workbook()
    ws = wb_v.active
    ws.title = "Voters"
    ws.append(["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"])
    ws.append(["1", "ABC1234567", "RAJU KUMAR", "SURESH", "1-10", 35, "Maie"])  # Broken Gender
    ws.append(["2", "XYZ9876543", "", "MOHAN", "1-11", 28, "Female"])         # Blank Name
    wb_v.save(str(voters_path))

    rep_path = tmp_path / "orig_report.xlsx"
    wb_r = openpyxl.Workbook()
    ws_s = wb_r.active
    ws_s.title = "Summary & Checks"
    ws_s.append(["Summary Count Metric", "Roll Summary Page", "Pipeline Extracted", "Match?"])
    ws_s.append(["Mother Roll Total", 2, 2, "PASS"])
    ws_s.append(["Deletions Total", 0, 0, "PASS"])
    ws_s.append(["Net Male", 1, 0, "FAIL"])
    ws_s.append(["Net Female", 1, 1, "PASS"])
    ws_s.append(["Net Third Gender", 0, 0, "PASS"])
    ws_s.append(["Net Total Electors", 2, 2, "PASS"])
    ws_p = wb_r.create_sheet("Page & Supplement Log")
    ws_p.append(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"])
    ws_p.append([1, "VOTER_GRID", 2, 0.0, "OK"])
    wb_r.save(str(rep_path))

    out_dir = tmp_path / "verified_out"
    progress_events = []
    agent = ReverseCrossVerificationAgent()
    res = agent.run(
        pdf_path=pdf_path,
        voters_xlsx_path=voters_path,
        output_dir=out_dir,
        report_xlsx_path=rep_path,
        progress_callback=lambda st, pct, msg: progress_events.append((st, pct, msg)),
    )

    step3_pcts = [p for st, p, _ in progress_events if st == "AGENT_STEP3"]
    assert len(step3_pcts) >= 2 and step3_pcts[-1] > step3_pcts[0] >= 55.0

    assert res["verdict"] == "VERIFIED"
    assert res["reconcile"]["blank_cells_before"] == 1
    assert res["reconcile"]["blank_cells_after"] == 0
    assert len(res["human_queue"]) == 0

    wb_ver = openpyxl.load_workbook(out_dir / "voters_verified.xlsx")
    assert wb_ver.sheetnames == ["Voters"]
    ws_ver = wb_ver["Voters"]
    assert ws_ver.cell(2, 2).number_format == "@"
    assert ws_ver.cell(2, 5).number_format == "@"
    assert ws_ver.cell(2, 7).value == "Male"
    assert ws_ver.cell(3, 3).value == "SITA DEVI"
    wb_ver.close()

    wb_rep = openpyxl.load_workbook(out_dir / "verification_report.xlsx")
    for sh in ("Summary & Checks", "Changes Log", "Human Review Queue", "Page & Card Recovery", "Page & Supplement Log"):
        assert sh in wb_rep.sheetnames
    wb_rep.close()

    # Re-running Step 1-5 on the agent's own output must be fast & idempotent (not spuriously flag pages)
    res_rerun = agent.run(
        pdf_path=pdf_path,
        voters_xlsx_path=out_dir / "voters_verified.xlsx",
        output_dir=out_dir,
        report_xlsx_path=out_dir / "verification_report.xlsx",
    )
    assert res_rerun["verdict"] == "VERIFIED"
    assert res_rerun["work_list_before"]["category_counts"].get("Page failed or skipped", 0) == 0


def test_server_reverse_verify_endpoints_return_404_on_missing_and_stream_verified_workbook(tmp_path):
    from fastapi.testclient import TestClient
    import server

    client = TestClient(server.app)
    assert client.post("/api/reverse-verify/no_such_job").status_code == 404

    fake_verified = tmp_path / "voters_verified.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Voters"
    ws.append(["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"])
    wb.save(str(fake_verified))

    server.jobs_db["test_rv"] = {
        "job_id": "test_rv",
        "filename": "sample.pdf",
        "status": "completed",
        "progress": {"stage": "COMPLETED", "percentage": 100.0},
        "result": {
            "output_file": str(tmp_path / "voters.xlsx"),
            "voters_verified_file": str(fake_verified),
            "report_file": str(tmp_path / "verification_report.xlsx"),
        },
        "pdf_path": str(tmp_path / "sample.pdf"),
        "output_dir": str(tmp_path),
    }
    resp = client.get("/api/download/test_rv/voters_verified")
    assert resp.status_code == 200
    assert "spreadsheetml" in resp.headers.get("content-type", "")
    server.jobs_db.pop("test_rv", None)
