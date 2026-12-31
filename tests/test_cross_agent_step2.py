"""Step 2 unit tests for missing/rotated page and missing card recovery."""

import cv2
import fitz
import numpy as np
import openpyxl
from PIL import Image, ImageDraw, ImageFont

from src.cross_verifier_agent.recovery import run_page_and_card_recovery
from src.cross_verifier_agent.tools import CrossVerificationTools
from src.cross_verifier_agent.worklist import build_work_list


def _get_font(size: int = 20):
    for fp in (r"C:\Windows\Fonts\arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_card_on(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, ser: int, epic: str, name: str, father: str, hno: str, age: int, gender: str):
    font = _get_font(18)
    draw.rectangle([x, y, x + w, y + h], outline=(0, 0, 0), width=3)
    draw.rectangle([x, y, x + int(w * 0.34), y + int(h * 0.22)], outline=(0, 0, 0), width=2)
    draw.text((x + 18, y + 10), str(ser), fill=(0, 0, 0), font=font)
    draw.text((x + int(w * 0.56), y + 10), epic, fill=(0, 0, 0), font=font)
    y0 = y + int(h * 0.28)
    draw.text((x + 14, y0), f"Name : {name}", fill=(0, 0, 0), font=font)
    draw.text((x + 14, y0 + 28), f"Fathers Name : {father}", fill=(0, 0, 0), font=font)
    draw.text((x + 14, y0 + 56), f"House Number : {hno}", fill=(0, 0, 0), font=font)
    draw.text((x + 14, y0 + 84), f"Age : {age}   Gender : {gender}", fill=(0, 0, 0), font=font)
    draw.rectangle([x + int(w * 0.74), y + int(h * 0.24), x + int(w * 0.96), y + int(h * 0.88)], outline=(80, 80, 80), width=2)


def test_step2_recovers_missing_and_rotated_page_cards(tmp_path):
    # Create page 1 (already extracted) and page 2 (rotated 90 deg and missed in voters.xlsx!)
    hdr_font = _get_font(22)
    p1_img = Image.new("RGB", (1240, 1754), (255, 255, 255))
    d1 = ImageDraw.Draw(p1_img)
    d1.text((40, 20), "Section No and Name 1-MAIN ROAD", fill=(0, 0, 0), font=hdr_font)
    _draw_card_on(d1, 40, 80, 380, 200, 1, "ABC1111111", "RAVI KUMAR", "SURESH", "1-1", 32, "Male")

    p2_upright = Image.new("RGB", (1240, 1754), (255, 255, 255))
    d2 = ImageDraw.Draw(p2_upright)
    d2.text((40, 20), "Section No and Name 1-MAIN ROAD", fill=(0, 0, 0), font=hdr_font)
    _draw_card_on(d2, 40, 80, 380, 200, 2, "ABC2222222", "ANITA DEVI", "RAMESH", "1-2", 29, "Female")
    p2_rotated = p2_upright.rotate(90, expand=True)

    p1_path = tmp_path / "p1.png"
    p2_path = tmp_path / "p2.png"
    p1_img.save(str(p1_path))
    p2_rotated.save(str(p2_path))

    pdf_path = tmp_path / "roll.pdf"
    doc = fitz.open()
    pg1 = doc.new_page(width=620, height=877)
    pg1.insert_image(pg1.rect, filename=str(p1_path))
    pg2 = doc.new_page(width=877, height=620)
    pg2.insert_image(pg2.rect, filename=str(p2_path))
    doc.save(str(pdf_path))
    doc.close()

    voters_path = tmp_path / "voters.xlsx"
    wb_v = openpyxl.Workbook()
    ws_v = wb_v.active
    ws_v.title = "Voters"
    ws_v.append(["Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"])
    ws_v.append(["1", "ABC1111111", "RAVI KUMAR", "SURESH", "1-1", 32, "Male"])
    wb_v.save(str(voters_path))

    rep_path = tmp_path / "verification_report.xlsx"
    wb_r = openpyxl.Workbook()
    ws_s = wb_r.active
    ws_s.title = "Summary & Checks"
    ws_s.append(["Summary Count Metric", "Roll Summary Page", "Pipeline Extracted", "Match?"])
    ws_s.append(["Mother Roll Total", 2, 1, "FAIL"])
    ws_p = wb_r.create_sheet("Page & Supplement Log")
    ws_p.append(["Page", "Page Type", "Cards Detected", "Skew Angle", "Evidence / Error"])
    ws_p.append([1, "VOTER_GRID", 1, 0.0, "OK"])
    ws_p.append([2, "UNKNOWN", 0, 0.0, "Failed rotated page"])
    wb_r.save(str(rep_path))

    tools = CrossVerificationTools()
    wl, ctx = build_work_list(pdf_path, voters_path, rep_path)
    assert wl.missing_serials == [2]

    rows_after, rec_logs, _ = run_page_and_card_recovery(tools, pdf_path, wl.items, ctx)
    assert len(rec_logs) == 1
    assert rec_logs[0].page_no == 2
    assert rec_logs[0].cards_after >= 1
    assert len(rows_after) == 2
    serials = {str(r["Serial No"]) for r in rows_after}
    assert "2" in serials
