"""Step 3: 5-Attempt Multi-Method Cell Re-Reading Loop on Original PDF Pages."""

from collections import Counter
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image

from src.cross_verifier_agent.models import (
    AgentWorkItem,
    CellChangeRecord,
    HumanQueueEntry,
    ProblemCategory,
)
from src.cross_verifier_agent.tools import CrossVerificationTools
from src.field_extractor import FieldExtractor
from src.models import RelationshipEnum


_RELATION_MAP = {
    "Father Name": "father_name",
    "Name": "name",
    "House No": "house_no",
    "Age": "age",
    "Gender": "gender",
}


def _parse_crop_page_card(crop_path: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    if not crop_path:
        return None, None
    m = re.search(r"p(\d+)_c(\d+)", Path(crop_path).name, re.IGNORECASE)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


def _normalize_candidate(col_name: str, val: str, valid_genders: Dict[str, str]) -> str:
    v = re.sub(r"\s+", " ", (val or "").strip())
    if col_name == "Serial No":
        # Extract contiguous digit tokens only if unambiguous; do not auto-correct letters
        v = v.replace(" ", "")
        return v if v.isdigit() else ""
    if col_name == "Voter ID":
        toks = [t.upper() for t in re.split(r"\s+", v) if t]
        for tok in toks:
            if re.fullmatch(r"[A-Z]{3}\d{7}", tok):
                return tok
        return v.replace(" ", "").upper()
    if col_name == "Age":
        m = re.search(r"\b(\d{2,3})\b", v)
        return m.group(1) if m else (v if v.isdigit() else "")
    if col_name == "Gender":
        norm = v.lower().strip(" :.-")
        if norm in valid_genders:
            return valid_genders[norm]
        # Clean strict prefix match ONLY if exact valid word starts cleanly without corrupt core letters
        for g_low, canon in valid_genders.items():
            if re.search(rf"\b{re.escape(g_low)}\b", norm):
                return canon
        return ""
    if col_name in ("Name", "Father Name"):
        # Strip trailing edge dust punctuation only (never alter letters or insert guessed letters)
        # ('|' and '!' are NOT stripped: they are usually an OCR'd initial "I" and must be re-read, not dropped)
        v = v.strip(" :;,")
        return re.sub(r"\s+", " ", v).strip()
    if col_name == "House No":
        v = v.strip(" :;,")
        return re.sub(r"\s+", " ", v).strip()
    return v


def run_cell_reverification_loop(
    tools: CrossVerificationTools,
    pdf_path: Path,
    work_items: List[AgentWorkItem],
    excel_rows: List[Dict[str, Any]],
    context: Dict[str, Any],
    crops_dir: Optional[Path] = None,
    checkpoint_path: Optional[Path] = None,
    enable_vision_model: bool = False,
    human_protected_keys: Optional[Set[Tuple[str, str]]] = None,
    max_attempts: int = 5,
    max_items: Optional[int] = None,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[CellChangeRecord], List[HumanQueueEntry], Dict[str, Any]]:
    """
    Execute Step 3 (+ optional Step 4 VLM in attempt 5):
    Re-open original PDF pages (not only saved crops), run up to `max_attempts=5` distinct methods,
    write new value strictly when >= 2 reads agree AND pass validation (VLM must also match an OCR read),
    never overwrite human-confirmed fields or Father Name on non-Father cards,
    and send remaining unresolved items to Human Review Queue.
    """
    extractor = FieldExtractor(tools.labels_config_path)
    protected = human_protected_keys or set()
    non_father_serials: Set[str] = set(context.get("non_father_serials", set()))
    non_father_epics: Set[str] = set(context.get("non_father_epics", set()))
    expected_max: int = int(context.get("expected_max_serial") or max(len(excel_rows), 1))

    # Map excel rows quickly by excel_row and serial/voter_id
    row_by_xl: Dict[int, Dict[str, Any]] = {r["excel_row"]: r for r in excel_rows if "excel_row" in r}
    row_by_epic: Dict[str, Dict[str, Any]] = {r["Voter ID"]: r for r in excel_rows if r.get("Voter ID")}

    # Compute normalized DPIs (~2600px crisp OCR width; detect once per page at ~1500px width)
    base_probe = tools.render_page(pdf_path, 1, dpi=72)
    pt_w = max(400.0, float(base_probe.width))
    detect_dpi = max(140, min(200, int(round(1500.0 * 72.0 / pt_w))))
    primary_dpi = max(160, min(340, int(round(2600.0 * 72.0 / pt_w))))

    page_renders: Dict[int, Image.Image] = {}
    # Store fractional boxes forever per page (<50KB RAM total) so detect_cards runs AT MOST ONCE per page!
    page_frac_bboxes: Dict[int, Dict[int, Tuple[float, float, float, float]]] = {}

    def get_page_and_bbox(page_no: int, card_idx: int, dpi: int) -> Tuple[Optional[Image.Image], Optional[Tuple[int, int, int, int]]]:
        if page_no not in page_frac_bboxes:
            d_img = tools.render_page(pdf_path, page_no, dpi=detect_dpi)
            cards, det_deskewed = tools.detect_cards(d_img, page_no, try_alternate_params=False)
            if not cards:
                cards, det_deskewed = tools.detect_cards(d_img, page_no, try_alternate_params=True)
            dw, dh = max(1, det_deskewed.width), max(1, det_deskewed.height)
            page_frac_bboxes[page_no] = {
                c["card_index"]: (c["bbox"][0] / dw, c["bbox"][1] / dh, c["bbox"][2] / dw, c["bbox"][3] / dh)
                for c in cards
            }
        if page_no not in page_renders:
            raw_img = tools.render_page(pdf_path, page_no, dpi=primary_dpi)
            deskewed, _ = tools.layout_detector.deskew_image(raw_img)
            if len(page_renders) > 6:
                oldest = next(iter(page_renders))
                del page_renders[oldest]
            page_renders[page_no] = deskewed
        p_img = page_renders[page_no]
        fb = page_frac_bboxes[page_no].get(card_idx)
        if not fb:
            return p_img, None
        pw, ph = p_img.width, p_img.height
        bbox = (int(round(fb[0] * pw)), int(round(fb[1] * ph)), int(round(fb[2] * pw)), int(round(fb[3] * ph)))
        return p_img, bbox

    # Memoize identical (page, card, dpi, zone, engine, variant, psm) OCR reads across fields on the same card
    ocr_memo: Dict[Tuple[int, int, int, str, str, str, Optional[int]], Tuple[str, float]] = {}

    def run_card_ocr(
        page_img: Image.Image,
        bbox: Tuple[int, int, int, int],
        pno: int,
        cidx: int,
        use_dpi: int,
        zone_name: str,
        zone_type: str,
        engine: str,
        variant: str,
        psm: Optional[int] = None,
        pad_px: int = 8,
    ) -> Tuple[str, float]:
        mk = (pno, cidx, use_dpi, zone_name, engine, variant, psm)
        if mk in ocr_memo:
            return ocr_memo[mk]
        z_img = tools.crop_zone(page_img, bbox, zone_name, pad_px=pad_px)
        res_ocr = tools.run_ocr(z_img, zone_type, engine, variant, psm=psm)
        if len(ocr_memo) > 1024:
            ocr_memo.clear()
        ocr_memo[mk] = res_ocr
        return res_ocr

    # Load resumable checkpoint if present
    done_state: Dict[str, Any] = {}
    if checkpoint_path and checkpoint_path.exists():
        try:
            done_state = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except Exception:
            done_state = {}

    changes: List[CellChangeRecord] = []
    human_queue: List[HumanQueueEntry] = []
    stats = {"processed_items": 0, "resolved_by_ocr": 0, "resolved_by_vlm": 0, "sent_to_human": 0, "skipped_human_protected": 0}

    cell_items = [
        it for it in work_items
        if it.category in (ProblemCategory.CELL_BLANK_OR_INVALID, ProblemCategory.EXCEL_ROW_SUSPECT)
    ]
    if max_items is not None:
        cell_items = cell_items[:max_items]

    total_cell_items = len(cell_items)

    # Map duplicate/out-of-range serials + missing serials for validation awareness
    # Keep already-updated target row objects current during loop
    for idx_it, item in enumerate(cell_items):
        col_name = item.column_name or ""
        if progress_callback:
            progress_callback(
                idx_it + 1,
                total_cell_items,
                f"Page {item.page_no or '-'} · Card {item.card_index or '-'} · {col_name or 'Cell'} "
                f"(Resolved {stats['resolved_by_ocr'] + stats['resolved_by_vlm']} · Queue {stats['sent_to_human']})",
            )
        if not col_name:
            continue

        row_d = row_by_xl.get(item.excel_row) if item.excel_row else None
        if row_d is None and item.serial_no:
            matches = [r for r in excel_rows if r.get("Serial No") == item.serial_no]
            row_d = matches[0] if matches else None

        ser_key = str((row_d.get("Serial No") if row_d else item.serial_no) or "")
        epic_key = str((row_d.get("Voter ID") if row_d else "") or "")
        if (ser_key, col_name) in protected or (epic_key, col_name) in protected:
            stats["skipped_human_protected"] += 1
            changes.append(CellChangeRecord(
                item_id=item.item_id,
                page_no=item.page_no,
                card_index=item.card_index,
                excel_row=item.excel_row,
                serial_no=ser_key,
                column_name=col_name,
                old_value=item.current_value,
                new_value=item.current_value,
                method="human_protected_skip",
                attempt_no=0,
                status="KEPT_HUMAN",
                card_crop_path=item.crop_image_path,
            ))
            continue

        pno = item.page_no
        cidx = item.card_index
        if pno is None or cidx is None:
            pno_c, cidx_c = _parse_crop_page_card(item.crop_image_path)
            pno = pno or pno_c
            cidx = cidx or cidx_c

        is_non_father = (ser_key in non_father_serials) or (epic_key in non_father_epics)
        if col_name == "Father Name" and is_non_father:
            item.resolved = True
            item.action_taken = "Not applicable (Husband/Mother/Other relation)"
            continue

        # Resume check
        if item.item_id in done_state:
            st_entry = done_state[item.item_id]
            stats["processed_items"] += 1
            if st_entry.get("resolved") and row_d is not None and st_entry.get("new_value") is not None:
                row_d[col_name] = st_entry["new_value"]
                item.resolved = True
                changes.append(CellChangeRecord(**st_entry["change"]))
                stats["resolved_by_ocr"] += 1
            elif st_entry.get("human_entry"):
                human_queue.append(HumanQueueEntry(**st_entry["human_entry"]))
                stats["sent_to_human"] += 1
            continue

        stats["processed_items"] += 1
        crop_out_path = item.crop_image_path
        if (not crop_out_path or not Path(crop_out_path).exists()) and pno and cidx and crops_dir:
            cand_p = Path(crops_dir) / f"p{pno:03d}_c{cidx:02d}.png"
            if cand_p.exists():
                crop_out_path = str(cand_p)

        if pno is None or cidx is None:
            # Cannot localize page/card yet -> queue safely for human rather than guessing
            hq = HumanQueueEntry(
                item_id=item.item_id,
                page_no=pno,
                card_index=cidx,
                excel_row=item.excel_row,
                serial_no=ser_key,
                column_name=col_name,
                excel_value=item.current_value,
                attempts_made=0,
                all_readings=item.existing_readings,
                reason=f"Cannot locate card bbox on PDF ({item.cause})",
                card_crop_path=crop_out_path,
            )
            human_queue.append(hq)
            stats["sent_to_human"] += 1
            continue

        # Run up to `max_attempts` distinct methods on fresh original PDF page crops
        valid_candidates: List[Tuple[str, str, int]] = []  # (normalized_val, method_tag, attempt_no)
        all_raw_reads: List[str] = []
        vlm_matched_winner: Optional[Tuple[str, str, int, List[str]]] = None

        for attempt_no in range(1, max_attempts + 1):
            use_dpi = primary_dpi
            page_img, bbox = get_page_and_bbox(pno, cidx, use_dpi)
            if page_img is None or bbox is None:
                continue

            # Save crop image if absent so every report/queue entry always shows its card image
            if (not crop_out_path or not Path(crop_out_path).exists()) and crops_dir:
                Path(crops_dir).mkdir(parents=True, exist_ok=True)
                saved_c = Path(crops_dir) / f"p{pno:03d}_c{cidx:02d}.png"
                tools.crop_zone(page_img, bbox, "full", pad_px=2).save(str(saved_c))
                crop_out_path = str(saved_c)

            method_reads: List[Tuple[str, str]] = []
            if col_name == "Serial No":
                if attempt_no == 1:
                    method_reads.append(("tess_wide_clean", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial_wide", "serial", "tesseract", "enlarge_3x_clean", psm=7, pad_px=8)[0]))
                    method_reads.append(("rapid_wide_clean", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial_wide", "serial", "rapidocr", "enlarge_3x_clean", pad_px=8)[0]))
                    method_reads.append(("rapid_tight_clean", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial", "serial", "rapidocr", "enlarge_3x_clean", pad_px=4)[0]))
                elif attempt_no == 2:
                    method_reads.append(("tess_wide_otsu", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial_wide", "serial", "tesseract", "otsu_binary", psm=8, pad_px=10)[0]))
                    method_reads.append(("tess_tight_otsu", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial", "serial", "tesseract", "otsu_binary", psm=8, pad_px=4)[0]))
                elif attempt_no == 3:
                    method_reads.append(("tess_tight_clahe", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial", "serial", "tesseract", "clahe_sharp_3x", psm=7, pad_px=4)[0]))
                    method_reads.append(("rapid_tight_clahe", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial", "serial", "rapidocr", "clahe_sharp_3x", pad_px=4)[0]))
                elif attempt_no == 4:
                    method_reads.append(("tess_stamp_clean", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial_wide", "serial", "tesseract", "stamp_clean_3x", psm=6, pad_px=12)[0]))
                elif attempt_no == 5:
                    method_reads.append(("tess_zoom_psm6", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "serial_wide", "serial", "tesseract", "clahe_sharp_3x", psm=6, pad_px=12)[0]))

            elif col_name == "Voter ID":
                if attempt_no == 1:
                    method_reads.append(("tess_epic_wide", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic_wide", "epic", "tesseract", "enlarge_3x_clean", psm=7, pad_px=8)[0]))
                    method_reads.append(("rapid_epic_wide", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic_wide", "epic", "rapidocr", "enlarge_3x_clean", pad_px=8)[0]))
                    method_reads.append(("rapid_epic_tight", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic", "epic", "rapidocr", "enlarge_3x_clean", pad_px=4)[0]))
                elif attempt_no == 2:
                    method_reads.append(("tess_epic_otsu", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic_wide", "epic", "tesseract", "otsu_binary", psm=8, pad_px=10)[0]))
                    method_reads.append(("tess_epic_tight_otsu", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic", "epic", "tesseract", "otsu_binary", psm=7, pad_px=4)[0]))
                elif attempt_no == 3:
                    method_reads.append(("tess_epic_clahe", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic", "epic", "tesseract", "clahe_sharp_3x", psm=7, pad_px=4)[0]))
                    method_reads.append(("rapid_epic_clahe", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic", "epic", "rapidocr", "clahe_sharp_3x", pad_px=4)[0]))
                elif attempt_no == 4:
                    method_reads.append(("tess_epic_stamp", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic_wide", "epic", "tesseract", "stamp_clean_3x", psm=6, pad_px=10)[0]))
                elif attempt_no == 5:
                    method_reads.append(("tess_epic_zoom", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "epic_wide", "epic", "tesseract", "adaptive_mean", psm=7, pad_px=12)[0]))

            elif col_name in ("Gender", "Age"):
                strip_name = "gender_strip" if col_name == "Gender" else "age_strip"
                extract_key = "raw_gender_text" if col_name == "Gender" else "age"
                if attempt_no == 1:
                    td, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "enlarge_3x_clean", psm=6)
                    ext = extractor.parse_text_block(td)
                    method_reads.append(("tess_details_clean", str(ext.get(extract_key) or "")))
                    method_reads.append((f"tess_{strip_name}_clean", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_name, "line", "tesseract", "enlarge_3x_clean", psm=7)[0]))
                elif attempt_no == 2:
                    td, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "otsu_binary", psm=6)
                    ext = extractor.parse_text_block(td)
                    method_reads.append(("tess_details_otsu", str(ext.get(extract_key) or "")))
                    method_reads.append((f"tess_{strip_name}_otsu", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_name, "line", "tesseract", "otsu_binary", psm=6)[0]))
                elif attempt_no == 3:
                    td, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "clahe_sharp_3x", psm=6)
                    ext = extractor.parse_text_block(td)
                    rd, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "rapidocr", "enlarge_3x_clean")
                    ext_r = extractor.parse_text_block(rd)
                    method_reads.append(("tess_details_clahe", str(ext.get(extract_key) or "")))
                    method_reads.append(("rapid_details_clean", str(ext_r.get(extract_key) or "")))
                elif attempt_no == 4:
                    txt, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "stamp_clean_3x", psm=6)
                    ext = extractor.parse_text_block(txt)
                    val_d = ext.get("raw_gender_text") or "" if col_name == "Gender" else (str(ext.get("age")) if ext.get("age") else ext.get("raw_age_text") or "")
                    method_reads.append(("tess_details_stamp", val_d))
                    txt_ad, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "adaptive_mean", psm=6)
                    ext_ad = extractor.parse_text_block(txt_ad)
                    val_ad = ext_ad.get("raw_gender_text") or "" if col_name == "Gender" else (str(ext_ad.get("age")) if ext_ad.get("age") else ext_ad.get("raw_age_text") or "")
                    method_reads.append(("tess_details_adaptive", val_ad))
                elif attempt_no == 5:
                    method_reads.append((f"tess_{strip_name}_clahe", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_name, "line", "tesseract", "clahe_sharp_3x", psm=7)[0]))
                    method_reads.append((f"tess_{strip_name}_adaptive", run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_name, "line", "tesseract", "adaptive_mean", psm=7)[0]))

            else:
                # Name, Father Name, House No: fast independent Tesseract variants first, escalating to RapidOCR in Attempt 3+
                key_name = _RELATION_MAP.get(col_name, "name")
                strip_map = {"Name": "name_strip", "Father Name": "father_strip", "House No": "house_strip"}
                if attempt_no == 1:
                    t1, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "enlarge_3x_clean", psm=6)
                    ext = extractor.parse_text_block(t1)
                    if col_name == "Father Name" and ext.get("relationship_type") and ext["relationship_type"] != RelationshipEnum.FATHER:
                        item.resolved = True
                        item.action_taken = "Confirmed non-Father card; Father Name stays blank"
                        non_father_serials.add(ser_key)
                        break
                    method_reads.append(("tess_details_clean", str(ext.get(key_name) or "")))
                elif attempt_no == 2:
                    t2, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "otsu_binary", psm=6)
                    ext2 = extractor.parse_text_block(t2)
                    method_reads.append(("tess_details_otsu", str(ext2.get(key_name) or "")))
                elif attempt_no == 3:
                    t3, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "clahe_sharp_3x", psm=6)
                    ext3 = extractor.parse_text_block(t3)
                    r1, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "rapidocr", "enlarge_3x_clean")
                    ext_r1 = extractor.parse_text_block(r1)
                    method_reads.append(("tess_details_clahe", str(ext3.get(key_name) or "")))
                    method_reads.append(("rapid_details_clean", str(ext_r1.get(key_name) or "")))
                elif attempt_no == 4:
                    t4, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, "details", "details", "tesseract", "stamp_clean_3x", psm=6)
                    ext4 = extractor.parse_text_block(t4)
                    method_reads.append(("tess_details_stamp", str(ext4.get(key_name) or "")))
                elif attempt_no == 5:
                    strip_k = strip_map.get(col_name, "details")
                    ts, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_k, "line", "tesseract", "clahe_sharp_3x", psm=6)
                    if ":" in ts:
                        ts = ts.split(":", 1)[1]
                    ta, _ = run_card_ocr(page_img, bbox, pno, cidx, use_dpi, strip_k, "line", "tesseract", "adaptive_mean", psm=6)
                    if ":" in ta:
                        ta = ta.split(":", 1)[1]
                    method_reads.append(("tess_strip_zoom", ts))
                    method_reads.append(("tess_strip_adaptive", ta))

            page_cum_start = context.get("page_cum_start") or {}
            page_plausible_min = max(1, int(page_cum_start.get(pno, 0)) - 20) if page_cum_start else None
            page_plausible_max = (int(page_cum_start.get(pno, 0)) + 80) if page_cum_start and pno in page_cum_start else None

            for mtag, raw_v in method_reads:
                norm_v = _normalize_candidate(col_name, raw_v, tools.valid_genders)
                all_raw_reads.append(f"{mtag}={raw_v.strip()!r}")
                ok_val, _ = tools.validate(col_name, norm_v, allow_blank_father=False, expected_max_serial=expected_max)
                if ok_val and col_name == "Serial No" and page_plausible_min is not None and page_plausible_max is not None:
                    iv = int(norm_v)
                    if not (page_plausible_min <= iv <= page_plausible_max):
                        ok_val = False
                if ok_val and norm_v:
                    valid_candidates.append((norm_v, mtag, attempt_no))

            # Optional Step 4 VLM only on final attempt when OCR attempts found candidate(s) without 2-read agreement
            if enable_vision_model and attempt_no == max_attempts and valid_candidates:
                counts_now = Counter(c[0] for c in valid_candidates)
                if counts_now.most_common(1)[0][1] < 2:
                    full_card = tools.crop_zone(page_img, bbox, "full")
                    ocr_cands = [c[0] for c in valid_candidates]
                    vlm_raw = tools.ask_vision_model(full_card, col_name, ocr_cands)
                    if vlm_raw:
                        vlm_norm = _normalize_candidate(col_name, vlm_raw, tools.valid_genders)
                        all_raw_reads.append(f"vlm={vlm_norm!r}")
                        ok_vlm, _ = tools.validate(col_name, vlm_norm, allow_blank_father=False, expected_max_serial=expected_max)
                        if ok_vlm and vlm_norm in ocr_cands:
                            matching_tags = [c[1] for c in valid_candidates if c[0] == vlm_norm] + ["local_vlm"]
                            vlm_matched_winner = (vlm_norm, "+".join(matching_tags[:2]), attempt_no, matching_tags)

            # Check strict >= 2 agreeing valid reads right now
            counts = Counter(c[0] for c in valid_candidates)
            if counts:
                best_val, best_cnt = counts.most_common(1)[0]
                if best_cnt >= 2:
                    tags = [c[1] for c in valid_candidates if c[0] == best_val]
                    old_val = item.current_value
                    if row_d is not None:
                        row_d[col_name] = best_val
                    item.resolved = True
                    item.attempts_used = attempt_no
                    item.action_taken = f"Resolved at attempt {attempt_no} ({'+'.join(tags[:2])})"
                    chg = CellChangeRecord(
                        item_id=item.item_id,
                        page_no=pno,
                        card_index=cidx,
                        excel_row=item.excel_row,
                        serial_no=ser_key or (best_val if col_name == "Serial No" else ""),
                        column_name=col_name,
                        old_value=old_val,
                        new_value=best_val,
                        method="+".join(tags[:2]),
                        attempt_no=attempt_no,
                        agreement_reads=" | ".join(all_raw_reads[-4:]),
                        card_crop_path=crop_out_path,
                        status="UPDATED",
                    )
                    changes.append(chg)
                    stats["resolved_by_ocr"] += 1
                    done_state[item.item_id] = {"resolved": True, "new_value": best_val, "change": chg.model_dump()}
                    break

            if vlm_matched_winner is not None:
                best_val, meth_str, att_n, _ = vlm_matched_winner
                old_val = item.current_value
                if row_d is not None:
                    row_d[col_name] = best_val
                item.resolved = True
                item.attempts_used = att_n
                item.action_taken = f"Resolved via OCR+VLM agreement at attempt {att_n}"
                chg = CellChangeRecord(
                    item_id=item.item_id,
                    page_no=pno,
                    card_index=cidx,
                    excel_row=item.excel_row,
                    serial_no=ser_key,
                    column_name=col_name,
                    old_value=old_val,
                    new_value=best_val,
                    method=meth_str,
                    attempt_no=att_n,
                    agreement_reads=" | ".join(all_raw_reads[-4:]),
                    card_crop_path=crop_out_path,
                    status="UPDATED",
                )
                changes.append(chg)
                stats["resolved_by_vlm"] += 1
                done_state[item.item_id] = {"resolved": True, "new_value": best_val, "change": chg.model_dump()}
                break

        if not item.resolved:
            item.attempts_used = max_attempts
            item.action_taken = f"Stopped after {max_attempts} attempts; routed to human review"
            hq = HumanQueueEntry(
                item_id=item.item_id,
                page_no=pno,
                card_index=cidx,
                excel_row=item.excel_row,
                serial_no=ser_key,
                column_name=col_name,
                excel_value=item.current_value,
                attempts_made=max_attempts,
                all_readings=" | ".join(all_raw_reads[:8]),
                reason=f"No 2-read validated consensus after {max_attempts} attempts ({item.cause})",
                card_crop_path=crop_out_path,
            )
            human_queue.append(hq)
            stats["sent_to_human"] += 1
            done_state[item.item_id] = {"resolved": False, "human_entry": hq.model_dump()}

        if checkpoint_path and (idx_it + 1) % 5 == 0:
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            checkpoint_path.write_text(json.dumps(done_state, indent=2), encoding="utf-8")

    if checkpoint_path:
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        checkpoint_path.write_text(json.dumps(done_state, indent=2), encoding="utf-8")

    return excel_rows, changes, human_queue, stats
