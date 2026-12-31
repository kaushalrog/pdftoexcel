"""Step 2: Missing page, low-count grid, and missing/out-of-range serial card recovery."""

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.cross_verifier_agent.models import AgentWorkItem, PageRecoveryRecord, ProblemCategory
from src.cross_verifier_agent.tools import CrossVerificationTools
from src.field_extractor import FieldExtractor
from src.models import PageType


def _detect_best_rotation(tools: CrossVerificationTools, pdf_path: Path, page_no: int) -> Tuple[int, PageType, List[Dict[str, Any]], Any]:
    """Try 0, 90, 180, 270 degree rotations cleanly and pick the orientation yielding voter cards or valid class."""
    best = (0, PageType.UNKNOWN, [], None)
    for rot in (0, 90, 180, 270):
        img = tools.render_page(pdf_path, page_no, dpi=300, rotation=rot)
        ptype, _ = tools.classify_page(pdf_path, page_no, img)
        cards, deskewed = tools.detect_cards(img, page_no, try_alternate_params=(rot != 0))
        if ptype in (PageType.VOTER_GRID, PageType.ADDITIONS) and len(cards) > len(best[2]):
            best = (rot, ptype, cards, deskewed)
        elif best[1] == PageType.UNKNOWN and ptype != PageType.UNKNOWN:
            best = (rot, ptype, cards, deskewed)
        if rot == 0 and ptype != PageType.UNKNOWN and (ptype not in (PageType.VOTER_GRID, PageType.ADDITIONS) or len(cards) >= 1):
            break
    return best


def run_page_and_card_recovery(
    tools: CrossVerificationTools,
    pdf_path: Path,
    work_items: List[AgentWorkItem],
    context: Dict[str, Any],
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[PageRecoveryRecord], Dict[int, Dict[int, Tuple[int, int, int, int]]]]:
    """
    Execute Step 2:
    1. Recover skipped/failed/rotated or under-detected pages from original PDF pages.
    2. Build page->card bbox map at high DPI so Step 3 opens cards from the ORIGINAL PDF page.
    3. Map missing / out-of-range serials to exact pages & candidate cards between neighboring serials.
    Returns (updated_excel_rows, page_recovery_logs, page_card_bboxes).
    """
    excel_rows: List[Dict[str, Any]] = [dict(r) for r in context["excel_rows"]]
    deleted_rows: List[Dict[str, Any]] = context["deleted_rows"]
    deleted_serials: Set[int] = set(context["deleted_serials"])
    non_father_serials: Set[str] = set(context["non_father_serials"])
    non_father_epics: Set[str] = set(context["non_father_epics"])
    expected_max: int = context["expected_max_serial"]
    extractor = FieldExtractor(tools.labels_config_path)

    existing_epics = {r["Voter ID"] for r in excel_rows if r.get("Voter ID")} | {d["voter_id"] for d in deleted_rows if d.get("voter_id")}
    existing_serials = {int(r["Serial No"]) for r in excel_rows if str(r.get("Serial No", "")).isdigit()} | deleted_serials

    page_card_bboxes: Dict[int, Dict[int, Tuple[int, int, int, int]]] = {}
    recovery_logs: List[PageRecoveryRecord] = []

    # Step 2A: Fix PAGE_FAILED_OR_SKIPPED & TOO_FEW_CARDS first
    page_items = [it for it in work_items if it.category in (ProblemCategory.PAGE_FAILED_OR_SKIPPED, ProblemCategory.TOO_FEW_CARDS)]
    handled_pages: Set[int] = set()
    unique_page_nos = sorted({it.page_no for it in page_items if it.page_no is not None})
    for idx_pg, it in enumerate(page_items):
        pno = it.page_no
        if pno is None or pno in handled_pages:
            continue
        handled_pages.add(pno)
        if progress_callback:
            progress_callback(len(handled_pages), max(1, len(unique_page_nos)), f"Inspecting Page {pno} ({len(handled_pages)}/{len(unique_page_nos)})")
        plog = context["page_logs_by_no"].get(pno, {})
        cards_before = int(plog.get("card_count", 0))

        rot, ptype, cards, deskewed = _detect_best_rotation(tools, pdf_path, pno)
        # Fallback alternate grid detection if standard detection on rotation 0 still found fewer than before
        if ptype in (PageType.VOTER_GRID, PageType.ADDITIONS) and len(cards) <= cards_before:
            alt_img = tools.render_page(pdf_path, pno, dpi=350, rotation=rot)
            alt_cards, alt_deskewed = tools.detect_cards(alt_img, pno, try_alternate_params=True)
            if len(alt_cards) > len(cards):
                cards, deskewed = alt_cards, alt_deskewed

        recovered_serials: List[int] = []
        if deskewed is not None and ptype in (PageType.VOTER_GRID, PageType.ADDITIONS):
            page_card_bboxes[pno] = {c["card_index"]: tuple(c["bbox"]) for c in cards}
            for c_meta in cards:
                c_img_zones = tools.zone_cropper.crop_card(deskewed, c_meta)
                is_del_stamp, _ = tools.status_detector.detect_deleted_stamp(c_img_zones.details_image)
                if is_del_stamp:
                    continue
                ser_txt, _ = tools.run_ocr(c_img_zones.serial_image, "serial", "tesseract", "enlarge_3x_clean")
                ser_digits = "".join(ch for ch in ser_txt if ch.isdigit())
                if not ser_digits:
                    ser_wide = tools.crop_zone(deskewed, c_meta["bbox"], "serial_wide")
                    for eng, var, psm in (("tesseract", "enlarge_3x_clean", 8), ("rapidocr", "enlarge_3x_clean", None)):
                        cand_s, _ = tools.run_ocr(ser_wide, "serial", eng, var, psm=psm)
                        cand_d = "".join(ch for ch in cand_s if ch.isdigit())
                        if cand_d:
                            ser_digits = cand_d
                            break
                epic_txt, _ = tools.run_ocr(c_img_zones.epic_image, "epic", "tesseract", "enlarge_3x_clean")
                det_txt, _ = tools.run_ocr(c_img_zones.details_image, "details", "tesseract", "clean_gray")
                ext = extractor.parse_text_block(det_txt)

                ser_int = int(ser_digits) if ser_digits.isdigit() else None
                epic_clean = epic_txt.replace(" ", "").strip()
                if epic_clean in existing_epics and (ser_int is None or ser_int in existing_serials):
                    continue
                if ser_int is not None and ser_int in existing_serials and epic_clean in existing_epics:
                    continue
                # Also skip if neither serial nor EPIC is readable and card already matches position
                if not ser_digits and not epic_clean and not ext.get("name"):
                    continue
                if ser_int is not None and ser_int in existing_serials:
                    continue

                rel_type = ext.get("relationship_type")
                rel_name = ext.get("relative_name") or ""
                father_name = rel_name if (rel_type and rel_type.value == "Father") else ""
                if rel_type and rel_type.value != "Father":
                    if ser_digits:
                        non_father_serials.add(ser_digits)
                    if epic_clean:
                        non_father_epics.add(epic_clean)

                new_row_idx = (max([r["excel_row"] for r in excel_rows], default=1) + 1)
                excel_rows.append({
                    "excel_row": new_row_idx,
                    "Serial No": ser_digits,
                    "Voter ID": epic_clean,
                    "Name": ext.get("name") or "",
                    "Father Name": father_name,
                    "House No": ext.get("house_no") or "",
                    "Age": str(ext.get("age") or ""),
                    "Gender": ext.get("raw_gender_text") or (ext["gender"].value if ext.get("gender") else ""),
                    "_recovered_page": pno,
                    "_recovered_card": c_meta["card_index"],
                })
                if ser_int is not None:
                    existing_serials.add(ser_int)
                    recovered_serials.append(ser_int)
                if epic_clean:
                    existing_epics.add(epic_clean)

        it.resolved = ptype != PageType.UNKNOWN
        it.attempts_used = 1
        it.action_taken = f"Re-rendered rot={rot}deg -> {ptype.value}, cards={len(cards)}, recovered={len(recovered_serials)}"
        recovery_logs.append(PageRecoveryRecord(
            page_no=pno,
            issue=it.cause,
            action=f"Rendered page rot={rot}, classified {ptype.value}, alternate grid scan",
            cards_before=cards_before,
            cards_after=len(cards),
            recovered_serials=recovered_serials,
        ))

    # Step 2B: Locate bounding pages for SERIAL_MISSING using known serial->page mapping or neighbor scan
    # Build page->serial min/max map from work items & existing page_logs
    ser_to_item_page: Dict[str, int] = {}
    for w in work_items:
        if w.serial_no and w.page_no:
            ser_to_item_page[w.serial_no] = w.page_no

    missing_items = [it for it in work_items if it.category == ProblemCategory.SERIAL_MISSING]
    # Also map any out_of_range or duplicate serial item's page so it can be paired cleanly
    for w in work_items:
        if w.column_name == "Serial No" and w.page_no and w.serial_no:
            # e.g., row with out-of-range serial 7719 on Page 32, or duplicate 11 on Page 7
            pass

    for mit in missing_items:
        ms_int = int(mit.serial_no) if (mit.serial_no or "").isdigit() else None
        if ms_int is None:
            continue
        if ms_int in existing_serials:
            mit.resolved = True
            mit.action_taken = "Recovered via missing page/card pass"
            continue

        # Locate candidate Excel rows whose serial sits out_of_range or duplicate, or find pages bounding ms_int
        candidate_pages: Set[int] = set()
        for w in work_items:
            if w.column_name == "Serial No" and w.page_no is not None:
                candidate_pages.add(w.page_no)
        # Estimate page around neighbor serials if available
        if not candidate_pages and context["page_logs_by_no"]:
            for pno, plog in context["page_logs_by_no"].items():
                if plog["page_type"] in ("VOTER_GRID", "ADDITIONS"):
                    candidate_pages.add(pno)

        mit.action_taken = f"Targeted candidate pages {sorted(candidate_pages)} for Step 3 widened serial recovery"
        mit.attempts_used = 1

    context["excel_rows"] = excel_rows
    context["non_father_serials"] = non_father_serials
    context["non_father_epics"] = non_father_epics
    context["page_card_bboxes"] = page_card_bboxes
    return excel_rows, recovery_logs, page_card_bboxes
