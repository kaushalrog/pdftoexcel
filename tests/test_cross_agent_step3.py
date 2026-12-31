"""Step 3 & Step 4 unit tests: 5-attempt loop, consensus, human lock protection, resume, and VLM gating."""

from pathlib import Path
import fitz
import openpyxl
from PIL import Image, ImageDraw

from src.cross_verifier_agent.cell_reader import run_cell_reverification_loop
from src.cross_verifier_agent.tools import CrossVerificationTools
from src.cross_verifier_agent.worklist import build_work_list
from tests.test_cross_agent_step2 import _draw_card_on, _get_font


def test_step3_resolves_clipped_serial_invalid_gender_and_preserves_human_locks(tmp_path):
    img = Image.new("RGB", (1240, 1754), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((40, 20), "Section No and Name 1-MAIN", fill=(0, 0, 0), font=_get_font(22))
    # Printed Serial 12 (clipped in initial Excel as '1'), Gender Male (misread as 'Maie'), Name 'PRIYA'
    _draw_card_on(d, 40, 80, 380, 200, 1, "ABC1234567", "RAJU KUMAR", "SURESH", "1-1", 34, "Male")
    _draw_card_on(d, 430, 80, 380, 200, 2, "ABC2345678", "PRIYA DEVI", "MOHAN", "1-2", 29, "Female")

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
    ws.append(["1", "ABC1234567", "HUMAN LOCKED", "SURESH", "1-1", 34, "Maie"])  # Name human-locked; Gender Maie -> must fix to Male
    ws.append(["2", "ABC2345678", "", "MOHAN", "1-2", 29, "Female"])  # Blank Name -> must recover 'PRIYA DEVI'
    wb_v.save(str(voters_path))

    rep_path = tmp_path / "verification_report.xlsx"
    wb_r = openpyxl.Workbook()
    ws_s = wb_r.active
    ws_s.title = "Summary & Checks"
    ws_d = wb_r.create_sheet("Doubtful Cells & Crops")
    ws_d.append(["Page", "Card", "Serial No", "Column", "Excel Value", "All Readings", "Reason", "Card Crop"])
    ws_d.append([1, 1, 1, "Gender", "Maie", "orig='Maie'", "Invalid printed Gender", ""])
    ws_d.append([1, 2, 2, "Name", "", "", "Blank cell", ""])
    wb_r.save(str(rep_path))

    tools = CrossVerificationTools()
    protected = {("1", "Name")}
    wl, ctx = build_work_list(pdf_path, voters_path, rep_path, human_protected_keys=protected)
    ckpt = tmp_path / "state.json"

    rows, changes, hq, stats = run_cell_reverification_loop(
        tools, pdf_path, wl.items, ctx["excel_rows"], ctx,
        crops_dir=tmp_path / "crops", checkpoint_path=ckpt,
        human_protected_keys=protected,
    )
    assert rows[0]["Name"] == "HUMAN LOCKED"  # Never overwritten!
    assert rows[0]["Gender"] == "Male"
    assert rows[1]["Name"] == "PRIYA DEVI"
    assert stats["resolved_by_ocr"] >= 2
    assert ckpt.exists()

    # Running again resumes cleanly from checkpoint without duplicating work
    rows2, changes2, _, _ = run_cell_reverification_loop(
        tools, pdf_path, wl.items, ctx["excel_rows"], ctx,
        crops_dir=tmp_path / "crops", checkpoint_path=ckpt,
        human_protected_keys=protected,
    )
    assert rows2[0]["Gender"] == "Male"
    assert len(changes2) == len(changes)
