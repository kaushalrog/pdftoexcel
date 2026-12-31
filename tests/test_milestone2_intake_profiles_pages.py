"""Milestone 2 tests: SQLite persistence, SHA-256 deduplication, resume, cancel, retries, unapproved profile gate, and page anomalies."""

from pathlib import Path
from PIL import Image, ImageDraw
import pymupdf

from src.db.sqlite_store import SQLiteStore
from src.ingestion.intake import BatchIntakeManager
from src.ingestion.page_auditor import PageAuditor
from src.profiles.profile_manager import LayoutProfileManager


def _make_synthetic_portrait_pdf(path: Path, pages_count: int = 3, with_blank_last: bool = False):
    vec_doc = pymupdf.open()
    for i in range(pages_count):
        vp = vec_doc.new_page(width=595, height=842)
        if with_blank_last and i == pages_count - 1:
            continue
        if i == 0:
            vp.insert_text((50, 80), "ELECTORAL ROLL 2026", fontsize=16)
            vp.insert_text((50, 120), "DETAILS OF REVISION   POLLING STATION", fontsize=13)
            vp.insert_text((50, 160), "Assembly Constituency No and Name: 99 - TEST CONSTITUENCY", fontsize=12)
            vp.insert_text((50, 190), "Part No: 7   MAIN TOWN OR VILLAGE", fontsize=12)
            vp.insert_text((450, 790), "Page 1 of 3", fontsize=11)
        else:
            vp.insert_text((35, 36), "Assembly Constituency No and Name: 99 - TEST CONSTITUENCY  Part No: 7", fontsize=10)
            vp.insert_text((35, 56), "Section No and Name: 1-Main Road", fontsize=10)
            for c in range(3):
                x0 = 24 + c * 185
                vp.draw_rect(pymupdf.Rect(x0, 90, x0 + 174, 175), width=1.2)
                vp.draw_rect(pymupdf.Rect(x0 + 6, 94, x0 + 58, 112), width=0.8)
                vp.insert_text((x0 + 20, 107), f"{(i-1)*3 + c + 1}", fontsize=10)
                vp.insert_text((x0 + 92, 107), f"WWB000000{c+1}", fontsize=9)
                vp.insert_text((x0 + 10, 126), "Name : VOTER TEST", fontsize=8)
                vp.insert_text((x0 + 10, 138), "Fathers Name : PARENT", fontsize=8)
                vp.insert_text((x0 + 10, 150), "House Number : 1-1", fontsize=8)
                vp.insert_text((x0 + 10, 162), "Age : 30 Gender : Male", fontsize=8)
            vp.insert_text((470, 800), f"Page {i+1}", fontsize=10)

    # Convert to pure scanned image PDF so vector fonts don't skip OCR checks
    doc = pymupdf.open()
    for i in range(pages_count):
        p = doc.new_page(width=595, height=842)
        if with_blank_last and i == pages_count - 1:
            continue
        pix = vec_doc[i].get_pixmap(dpi=200, alpha=False)
        p.insert_image(p.rect, stream=pix.tobytes("png"))
    vec_doc.close()
    doc.save(str(path))
    doc.close()


def _make_unknown_landscape_pdf(path: Path):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=400)  # Landscape weird aspect!
    img = Image.new("RGB", (1684, 800), "white")
    drw = ImageDraw.Draw(img)
    for c in range(2):
        x0 = 60 + c * 760
        drw.rectangle([x0, 80, x0 + 700, 280], outline="black", width=3)
        drw.text((x0 + 30, 120), f"Serial: {c+1} Custom 2-col card", fill="black")
    tmp_png = path.with_suffix(".unk.png")
    img.save(str(tmp_png))
    page.insert_image(page.rect, filename=str(tmp_png))
    tmp_png.unlink(missing_ok=True)
    doc.save(str(path))
    doc.close()


def test_sqlite_batch_dedupe_resume_cancel_retry_and_isolation(tmp_path):
    store = SQLiteStore(tmp_path / "state.db")
    pm = LayoutProfileManager(store=store)
    mgr = BatchIntakeManager(store=store, profile_manager=pm, workspace_dir=tmp_path / "samples")

    good_pdf = tmp_path / "good_roll.pdf"
    _make_synthetic_portrait_pdf(good_pdf, pages_count=3)
    bad_pdf = tmp_path / "missing_roll.pdf"

    # Batch with one missing PDF and one valid PDF: failure is isolated, valid PDF completes
    res = mgr.run_batch_audit([bad_pdf, good_pdf], deduplicate=True, dpi=150)
    assert len(res["jobs"]) == 2
    assert res["jobs"][0]["status"] == "FAILED"
    assert res["jobs"][1]["status"] == "AUDITED"
    assert res["jobs"][1]["profile_id"] == "eci_ap_eng_3col"
    assert res["jobs"][1]["profile_version"] == "1.0.0"
    assert len(res["jobs"][1]["pages"]) == 3

    # Duplicate upload detection by SHA-256
    reg_dup = mgr.register_pdfs([good_pdf], deduplicate=True)
    assert reg_dup["jobs"][0]["status"] == "DUPLICATE"
    assert reg_dup["jobs"][0]["duplicate_of"] == res["jobs"][1]["job_id"]

    # Bounded retries & cancel check
    job_id = res["jobs"][1]["job_id"]
    assert store.increment_retry(job_id) is True
    assert store.increment_retry(job_id) is True
    assert store.increment_retry(job_id) is False  # max_retries=2 enforced!

    store.request_cancel(job_id)
    assert store.is_cancel_requested(job_id) is True

    # Resume skips DONE pages
    reg2 = mgr.register_pdfs([good_pdf], deduplicate=False)
    jid2 = reg2["jobs"][0]["job_id"]
    store.upsert_page(jid2, 1, page_type="COVER", status="DONE")
    store.upsert_page(jid2, 2, page_type="VOTER_GRID", status="PENDING")
    store.upsert_page(jid2, 3, page_type="VOTER_GRID", status="PENDING")
    assert store.get_pending_pages(jid2) == [2, 3]


def test_unapproved_layout_profile_blocks_and_requests_approval(tmp_path):
    store = SQLiteStore(tmp_path / "state.db")
    pm = LayoutProfileManager(store=store)
    mgr = BatchIntakeManager(store=store, profile_manager=pm, workspace_dir=tmp_path / "samples")

    unk_pdf = tmp_path / "custom_2col.pdf"
    _make_unknown_landscape_pdf(unk_pdf)

    reg = mgr.register_pdfs([unk_pdf], deduplicate=False)
    jid = reg["jobs"][0]["job_id"]
    out = mgr.audit_job(jid, unk_pdf, dpi=150)
    assert out["status"] == "AWAITING_PROFILE_APPROVAL"
    prof_id = out["profile_match"]["profile"]["profile_id"]
    prof_ver = out["profile_match"]["profile"]["version"]
    assert out["profile_match"]["profile"]["approved"] is False
    assert len(out["profile_match"]["sample_crop_paths"]) >= 1

    # Explicitly approve proposed profile -> re-running job now proceeds cleanly!
    pm.approve_profile(prof_id, prof_ver, reviewer="admin_tester")
    out2 = mgr.audit_job(jid, unk_pdf, dpi=150)
    assert out2["status"] in ("AUDITED", "AUDITED_WITH_WARNINGS")
    assert out2["profile_id"] == prof_id


def test_page_anomaly_detection_duplicate_missing_out_of_order_rotated_blank():
    pages = [
        {"page_no": 1, "page_type": "COVER", "image_sha256": "h1", "printed_page_no": 1, "rotation_deg": 0, "skew_angle": 0.0, "is_blank": False, "is_damaged": False},
        {"page_no": 2, "page_type": "VOTER_GRID", "image_sha256": "h2", "printed_page_no": 3, "rotation_deg": 0, "skew_angle": 0.0, "is_blank": False, "is_damaged": False},
        {"page_no": 3, "page_type": "VOTER_GRID", "image_sha256": "h2", "printed_page_no": 2, "rotation_deg": 90, "skew_angle": 5.2, "is_blank": False, "is_damaged": False},
        {"page_no": 4, "page_type": "UNKNOWN", "image_sha256": "h4", "printed_page_no": None, "rotation_deg": 0, "skew_angle": 0.0, "is_blank": True, "is_damaged": False},
    ]
    anom = PageAuditor.analyze_document_anomalies(pages)
    assert anom["total_pages_accounted"] == 4
    assert anom["duplicate_pages"] == [(3, 2)]
    assert anom["out_of_order_pages"] == [3]
    assert anom["rotated_pages"] == [3]
    assert anom["blank_pages"] == [4]
    assert anom["unknown_pages"] == [4]
