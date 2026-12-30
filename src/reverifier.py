"""Step 2 Re-Verifier: Reopens voters.xlsx and verifies EVERY row against a 400 DPI render."""

import concurrent.futures
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import openpyxl
from openpyxl.styles import PatternFill
from PIL import Image

from src.config import RENDER_DPI_RETRY
from src.excel_exporter import VOTERS_HEADERS
from src.field_extractor import FieldExtractor
from src.layout_detector import LayoutDetector
from src.models import (
    CheckpointResult,
    DoubtfulCellLog,
    ElectorStatus,
    GenderEnum,
    PageClassificationLog,
    PageType,
    RelationshipEnum,
    ReverificationLogEntry,
    ReverificationSummary,
    SummaryCounts,
    SupplementLogEntry,
    ValidationReport,
    VoterRecord,
)
from src.ocr_engine import OCREngine
from src.pdf_processor import PDFProcessor
from src.status_detector import StatusDetector
from src.voter_card_detector import CardCropResult, VoterCardDetector
from src.voter_id_validator import VoterIDValidator

YELLOW_FILL = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")


class Step2Reverifier:
    """
    Separate pass run AFTER Step 1 writes voters.xlsx.
    Reopens voters.xlsx, checks EVERY row at 400 DPI with two other preprocessing
    variants (grayscale upscaled, adaptive threshold, plus watermark removed / PaddleOCR
    when applicable), applies strict >=2-agree+check-passing rules, infers missing serials
    from neighbours only when both sides confirm, highlights doubtful cells yellow,
    and compiles verification_report.xlsx data.
    """

    def __init__(
        self,
        ocr_engine: OCREngine,
        field_extractor: FieldExtractor,
        status_detector: StatusDetector,
        layout_detector: LayoutDetector,
        card_detector: VoterCardDetector,
        max_workers: int = 6,
    ):
        self.ocr_engine = ocr_engine
        self.field_extractor = field_extractor
        self.status_detector = status_detector
        self.layout_detector = layout_detector
        self.card_detector = card_detector
        self.epic_validator = VoterIDValidator()
        self.max_workers = max_workers

    @staticmethod
    def _has_digits_or_stray_symbols(value: str) -> bool:
        v = (value or "").strip()
        if not v:
            return True
        if re.search(r"\d", v):
            return True
        return any(not (ch.isalpha() or ch in (" ", ".", "-", "'")) for ch in v)

    def passes_field_check(self, col_name: str, val: str, allow_blank_father: bool = False) -> Tuple[bool, str]:
        """Validate a single column value according to CHECKS rules."""
        v = str(val or "").strip()
        if col_name == "Serial No":
            if not v.isdigit() or int(v) <= 0:
                return False, "Missing or non-numeric Serial No"
            return True, ""
        if col_name == "Voter ID":
            ok, _, reason = self.epic_validator.validate_epic(v)
            return ok, reason
        if col_name == "Name":
            if not v:
                return False, "Missing Name"
            if self._has_digits_or_stray_symbols(v):
                return False, f"Name contains digits or stray symbols: {v!r}"
            return True, ""
        if col_name == "Father Name":
            if allow_blank_father and not v:
                return True, ""
            if not v:
                return False, "Missing Father Name"
            if self._has_digits_or_stray_symbols(v):
                return False, f"Father Name contains digits or stray symbols: {v!r}"
            return True, ""
        if col_name == "House No":
            if not v:
                return False, "Missing House No"
            return True, ""
        if col_name == "Age":
            if not v.isdigit():
                return False, f"Age is not an integer: {v!r}"
            age_i = int(v)
            if not (18 <= age_i <= 120):
                return False, f"Age {age_i} outside 18..120"
            return True, ""
        if col_name == "Gender":
            g_enum, _ = self.field_extractor.parse_gender(v)
            if g_enum is None:
                return False, f"Invalid printed Gender: {v!r}"
            return True, ""
        return True, ""

    def _ocr_card_400_variants(
        self,
        crop400: CardCropResult,
        has_stamp: bool,
        step1_vals: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Run two distinct 400 DPI preprocessing variants (+ neural RapidOCR/PaddleOCR when needed)."""
        # Serial variants (digits only)
        sg_img = self.ocr_engine.preprocess_400_gray(crop400.serial_image, min_height=120)
        sa_img = self.ocr_engine.preprocess_400_adaptive(crop400.serial_image, min_height=120)
        s_gray, _ = self.ocr_engine.ocr_tesseract(sg_img, psm=7, whitelist="0123456789", lang="eng")
        if not s_gray:
            s_gray, _ = self.ocr_engine.ocr_tesseract(sg_img, psm=6, whitelist="0123456789", lang="eng")
        s_adapt, _ = self.ocr_engine.ocr_tesseract(sa_img, psm=7, whitelist="0123456789", lang="eng")
        if not s_adapt:
            s_adapt, _ = self.ocr_engine.ocr_tesseract(sa_img, psm=6, whitelist="0123456789", lang="eng")
        s_gray = "".join(c for c in s_gray if c.isdigit())
        s_adapt = "".join(c for c in s_adapt if c.isdigit())

        # EPIC variants (single-line A-Z0-9/, avoid over-enlargement on 400 DPI crops)
        eg_img = self.ocr_engine.preprocess_400_gray(crop400.epic_image)
        ea_img = self.ocr_engine.preprocess_400_adaptive(crop400.epic_image)
        e_gray, _ = self.ocr_engine.ocr_tesseract(eg_img, psm=7, whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/", lang="eng")
        e_adapt, _ = self.ocr_engine.ocr_tesseract(ea_img, psm=7, whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/", lang="eng")
        e_gray = e_gray.strip().replace(" ", "")
        e_adapt = e_adapt.strip().replace(" ", "")

        # Text block variants
        src_text_img = self.status_detector.remove_stamp_for_ocr(crop400.details_image) if has_stamp else crop400.details_image
        tg_img = self.ocr_engine.preprocess_400_gray(src_text_img)
        ta_img = self.ocr_engine.preprocess_400_adaptive(src_text_img)
        t_gray, _ = self.ocr_engine.ocr_tesseract(tg_img, psm=6, lang=self.ocr_engine.lang)
        t_adapt, _ = self.ocr_engine.ocr_tesseract(ta_img, psm=6, lang=self.ocr_engine.lang)

        fg = self.field_extractor.parse_text_block(t_gray)
        fa = self.field_extractor.parse_text_block(t_adapt)

        def _row_dict(ser_v: str, epic_v: str, fdict: Dict[str, Any]) -> Dict[str, str]:
            rtype = fdict["relationship_type"].value if fdict.get("relationship_type") else ""
            return {
                "Serial No": ser_v,
                "Voter ID": epic_v,
                "Name": fdict.get("name", ""),
                "Father Name": fdict.get("father_name", ""),
                "House No": fdict.get("house_no", ""),
                "Age": str(fdict["age"]) if fdict.get("age") is not None else fdict.get("raw_age_text", ""),
                "Gender": fdict.get("raw_gender_text", ""),
                "_relation_type": rtype,
            }

        g_row = _row_dict(s_gray, e_gray, fg)
        a_row = _row_dict(s_adapt, e_adapt, fa)

        # Invoke neural engine (RapidOCR / PaddleOCR) selectively per zone when reads disagree or fail validation
        needs_serial_neural = False
        needs_epic_neural = False
        needs_text_neural = False
        if self.ocr_engine.has_paddle:
            sv1 = step1_vals.get("Serial No", "") if step1_vals is not None else s_gray
            if s_gray != s_adapt or s_gray != sv1 or not self.passes_field_check("Serial No", s_gray)[0]:
                needs_serial_neural = True

            ev1 = step1_vals.get("Voter ID", "") if step1_vals is not None else e_gray
            if e_gray != e_adapt or e_gray != ev1 or not self.passes_field_check("Voter ID", e_gray)[0]:
                needs_epic_neural = True

            for col in ("Name", "Father Name", "House No", "Age", "Gender"):
                gv, av = g_row.get(col, ""), a_row.get(col, "")
                allow_blank_f = col == "Father Name" and (
                    (g_row.get("_relation_type") and g_row.get("_relation_type") != "Father")
                    or (a_row.get("_relation_type") and a_row.get("_relation_type") != "Father")
                )
                if gv != av:
                    needs_text_neural = True
                    break
                if step1_vals is not None and step1_vals.get(col, "") != gv:
                    needs_text_neural = True
                    break
                ok_g, _ = self.passes_field_check(col, gv, allow_blank_father=allow_blank_f)
                if not ok_g:
                    needs_text_neural = True
                    break

        paddle_row = None
        paddle_used = False
        if (needs_serial_neural or needs_epic_neural or needs_text_neural) and self.ocr_engine.has_paddle:
            p_ser = ""
            if needs_serial_neural:
                p_ser_raw, _ = self.ocr_engine.ocr_neural_line(crop400.serial_image)
                p_ser = "".join(c for c in p_ser_raw if c.isdigit())

            p_epic = ""
            if needs_epic_neural:
                p_epic_raw, _ = self.ocr_engine.ocr_neural_line(crop400.epic_image)
                p_epic = "".join(c for c in p_epic_raw.strip().upper() if c.isalnum() or c == "/")

            pf: Dict[str, Any] = {}
            p_txt = ""
            if needs_text_neural:
                p_txt, _ = self.ocr_engine.ocr_paddle(src_text_img)
                if p_txt:
                    pf = self.field_extractor.parse_text_block(p_txt)

            if p_txt or p_ser or p_epic:
                paddle_used = True
                paddle_row = _row_dict(p_ser, p_epic, pf)

        out = {
            "gray": g_row,
            "adapt": a_row,
            "paddle_used": paddle_used,
        }
        if paddle_row is not None:
            out["paddle"] = paddle_row
        return out

    def reverify_workbook(
        self,
        pdf_path: Union[str, Path],
        voters_xlsx_path: Union[str, Path],
        active_records: List[VoterRecord],
        all_records_incl_deleted: List[VoterRecord],
        card_meta_by_id: Dict[str, Dict[str, Any]],
        page_sizes_300: Dict[int, Tuple[int, int]],
        page_logs: List[PageClassificationLog],
        page_card_counts: Dict[int, int],
        total_cards_detected: int,
        summary_counts: Optional[SummaryCounts],
        supplement_logs: List[SupplementLogEntry],
        detected_language: str,
        language_details: str,
        progress_callback: Optional[Any] = None,
    ) -> Tuple[ValidationReport, Set[Tuple[int, str]]]:
        """
        Reopen voters.xlsx, re-OCR every active row at 400 DPI with two preprocessing
        variants, apply strict >=2 consensus updates, infer missing serials if both neighbours
        confirm, highlight doubtful cells yellow, save voters.xlsx, and return ValidationReport.
        """
        xlsx_path = Path(voters_xlsx_path)
        wb = openpyxl.load_workbook(str(xlsx_path))
        ws = wb["Voters"]

        # Map Excel rows (2..max_row) 1:1 to active_records in export order
        ordered_active = [
            r for r in sorted(active_records, key=lambda rec: (rec.page_no, rec.card_index))
            if r.status != ElectorStatus.DELETED
        ]
        if ws.max_row - 1 != len(ordered_active):
            raise RuntimeError(f"voters.xlsx row count ({ws.max_row - 1}) does not match active records ({len(ordered_active)})")

        # Re-render pages at 400 DPI lazily & thread-safely and OCR every row
        page_400_cache: Dict[int, Image.Image] = {}
        cache_lock = threading.Lock()
        variants_by_card_id: Dict[str, Dict[str, Any]] = {}
        paddle_any = False

        with PDFProcessor(pdf_path) as proc:
            def _eval_row(item_pair: Tuple[int, VoterRecord]) -> Tuple[str, Dict[str, Any]]:
                xl_r, rec = item_pair
                pno = rec.page_no
                with cache_lock:
                    if pno not in page_400_cache:
                        i400, _ = proc.render_page(pno - 1, dpi=RENDER_DPI_RETRY)
                        d400, _ = self.layout_detector.deskew_image(i400)
                        page_400_cache[pno] = d400
                    img400 = page_400_cache[pno]

                step1_vals = {
                    col_n: str(ws.cell(xl_r, col_i).value if ws.cell(xl_r, col_i).value is not None else "").strip()
                    for col_i, col_n in enumerate(VOTERS_HEADERS, start=1)
                }
                w300, h300 = page_sizes_300[pno]
                cmeta = card_meta_by_id[rec.card_id]
                sx = img400.width / float(w300)
                sy = img400.height / float(h300)
                bx, by, bw, bh = cmeta["bbox"]
                m400 = dict(cmeta)
                m400["bbox"] = (int(bx * sx), int(by * sy), int(bw * sx), int(bh * sy))
                crop400 = self.card_detector.crop_card(img400, m400)
                try:
                    return rec.card_id, self._ocr_card_400_variants(crop400, rec.stamp_detected, step1_vals=step1_vals)
                except TypeError:
                    return rec.card_id, self._ocr_card_400_variants(crop400, rec.stamp_detected)

            total_active = len(ordered_active)
            indexed_active = [(idx + 2, rec) for idx, rec in enumerate(ordered_active)]
            done_rv = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                for cid, res_dict in executor.map(_eval_row, indexed_active):
                    variants_by_card_id[cid] = res_dict
                    if res_dict.get("paddle_used"):
                        paddle_any = True
                    done_rv += 1
                    if progress_callback and (done_rv % 40 == 0 or done_rv == total_active):
                        from src.models import ProgressUpdate
                        pct = round(60.0 + (done_rv / max(1, total_active)) * 32.0, 1)
                        progress_callback(ProgressUpdate(stage="STEP2_REVERIFY", current=int(pct), total=100, percentage=pct, message=f"Step 2: Verified {done_rv}/{total_active} rows at 400 DPI..."))

            # Targeted 2nd-engine check for any card whose provisional serial duplicates another card or jumps backwards
            if self.ocr_engine.has_paddle:
                prov_serials: Dict[str, str] = {}
                prov_counts: Counter = Counter()
                for xl_r, rec in indexed_active:
                    vd = variants_by_card_id[rec.card_id]
                    s300 = str(ws.cell(xl_r, 1).value or "").strip()
                    sg = vd["gray"].get("Serial No", "")
                    sa = vd["adapt"].get("Serial No", "")
                    cands = [x for x in (s300, sg, sa) if x.isdigit()]
                    top_s = Counter(cands).most_common(1)[0][0] if cands else ""
                    prov_serials[rec.card_id] = top_s
                    if top_s:
                        prov_counts[top_s] += 1
                for idx_pos, (xl_r, rec) in enumerate(indexed_active):
                    s_cur = prov_serials.get(rec.card_id, "")
                    vd = variants_by_card_id[rec.card_id]
                    p_existing = (vd.get("paddle") or {}).get("Serial No", "")
                    if p_existing:
                        continue
                    is_dup = bool(s_cur and prov_counts[s_cur] > 1)
                    is_jump = False
                    if s_cur and 0 < idx_pos < len(indexed_active) - 1:
                        sp = prov_serials.get(indexed_active[idx_pos - 1][1].card_id, "")
                        sn = prov_serials.get(indexed_active[idx_pos + 1][1].card_id, "")
                        if sp.isdigit() and sn.isdigit() and int(sn) > int(sp) and not (int(sp) < int(s_cur) < int(sn)):
                            is_jump = True
                    if is_dup or is_jump:
                        img400 = page_400_cache.get(rec.page_no)
                        if img400 is not None:
                            w300, h300 = page_sizes_300[rec.page_no]
                            cmeta = card_meta_by_id[rec.card_id]
                            sx = img400.width / float(w300)
                            sy = img400.height / float(h300)
                            bx, by, bw, bh = cmeta["bbox"]
                            m400 = dict(cmeta)
                            m400["bbox"] = (int(bx * sx), int(by * sy), int(bw * sx), int(bh * sy))
                            crop400 = self.card_detector.crop_card(img400, m400)
                            p_ser_raw, _ = self.ocr_engine.ocr_neural_line(crop400.serial_image)
                            p_ser = "".join(c for c in p_ser_raw if c.isdigit())
                            if p_ser:
                                paddle_any = True
                                vd["paddle_used"] = True
                                if vd.get("paddle") is None:
                                    vd["paddle"] = {"Serial No": p_ser, "Voter ID": "", "Name": "", "Father Name": "", "House No": "", "Age": "", "Gender": "", "_relation_type": ""}
                                else:
                                    vd["paddle"]["Serial No"] = p_ser

        # Inspect every row and every column in reopened voters.xlsx
        yellow_cells: Set[Tuple[int, str]] = set()
        doubtful_cells: List[DoubtfulCellLog] = []
        reverification_logs: List[ReverificationLogEntry] = []
        filled_cnt = 0
        replaced_cnt = 0
        inferred_cnt = 0

        col_indices = {name: idx for idx, name in enumerate(VOTERS_HEADERS, start=1)}

        for offset, rec in enumerate(ordered_active):
            xl_row = offset + 2
            var_data = variants_by_card_id[rec.card_id]
            g_read = var_data["gray"]
            a_read = var_data["adapt"]
            p_read = var_data.get("paddle")

            # Determine relation type across passes to know if Father Name should be blank
            rel_votes = [
                rec.relationship_type.value if rec.relationship_type else "",
                g_read.get("_relation_type", ""),
                a_read.get("_relation_type", ""),
            ]
            rel_non_empty = [rv for rv in rel_votes if rv]
            rel_is_non_father = bool(rel_non_empty) and all(rv != "Father" for rv in rel_non_empty)

            for col_name in VOTERS_HEADERS:
                c_idx = col_indices[col_name]
                cell = ws.cell(xl_row, c_idx)
                cur_val = str(cell.value if cell.value is not None else "").strip()

                readings = [
                    ("300_dpi", cur_val),
                    ("400_gray", g_read.get(col_name, "")),
                    ("400_adapt", a_read.get(col_name, "")),
                ]
                if p_read is not None and p_read.get(col_name, ""):
                    readings.append(("paddle", p_read[col_name]))

                non_empty = [val for _, val in readings if val != ""]
                readings_str = " | ".join(f"{tag}={val!r}" for tag, val in readings)

                # Father Name intentionally blank when label is Husband/Mother/Other across passes
                if col_name == "Father Name" and rel_is_non_father:
                    if cur_val != "":
                        cell.value = ""
                        rec.father_name = ""
                    continue

                if not non_empty:
                    # Leave blank, highlight yellow, log doubt
                    yellow_cells.add((xl_row, col_name))
                    doubtful_cells.append(
                        DoubtfulCellLog(
                            page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                            serial_no=rec.serial_number, column_name=col_name,
                            excel_value=cur_val, all_readings=readings_str,
                            reason="All OCR passes returned blank", crop_image_path=rec.crop_image_path,
                        )
                    )
                    continue

                counts = Counter(non_empty)
                top_val, top_cnt = counts.most_common(1)[0]
                top_ok, top_err = self.passes_field_check(col_name, top_val, allow_blank_father=False)
                cur_ok, cur_err = self.passes_field_check(col_name, cur_val, allow_blank_father=False)

                valid_cons_val, valid_cons_cnt = "", 0
                for cand_v, cand_c in counts.most_common():
                    if cand_c >= 2 and self.passes_field_check(col_name, cand_v, allow_blank_father=False)[0]:
                        valid_cons_val, valid_cons_cnt = cand_v, cand_c
                        break

                if cur_val == "":
                    # Fill blank ONLY if >= 2 reads agree and value passes its check
                    if valid_cons_cnt >= 2:
                        new_cell_val: Any = int(valid_cons_val) if col_name in ("Serial No", "Age") else valid_cons_val
                        cell.value = new_cell_val
                        if col_name in ("Voter ID", "House No"):
                            cell.number_format = "@"
                        self._sync_record_attr(rec, col_name, valid_cons_val)
                        filled_cnt += 1
                        reverification_logs.append(
                            ReverificationLogEntry(
                                page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                                column_name=col_name, action="FILLED", before_value="", after_value=valid_cons_val,
                                readings=readings_str, note=f"{valid_cons_cnt} passes agreed and passed check",
                            )
                        )
                    else:
                        yellow_cells.add((xl_row, col_name))
                        doubtful_cells.append(
                            DoubtfulCellLog(
                                page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                                serial_no=rec.serial_number, column_name=col_name,
                                excel_value="", all_readings=readings_str,
                                reason=f"Doubtful blank ({top_cnt} reads agreed; {top_err or 'disagreed'})",
                                crop_image_path=rec.crop_image_path,
                            )
                        )
                else:
                    # Existing non-blank value: replace ONLY if >=2 reads agree on a valid replacement
                    # (never let an invalid reading with count=2 block a valid reading with count>=2;
                    # if cur_val is already valid, require valid_cons_cnt > counts.get(cur_val, 0) to break valid ties safely)
                    should_replace = (
                        valid_cons_cnt >= 2
                        and valid_cons_val != cur_val
                        and (not cur_ok or valid_cons_cnt > counts.get(cur_val, 0))
                    )
                    if should_replace:
                        new_cell_val = int(valid_cons_val) if col_name in ("Serial No", "Age") else valid_cons_val
                        cell.value = new_cell_val
                        if col_name in ("Voter ID", "House No"):
                            cell.number_format = "@"
                        self._sync_record_attr(rec, col_name, valid_cons_val)
                        replaced_cnt += 1
                        reverification_logs.append(
                            ReverificationLogEntry(
                                page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                                column_name=col_name, action="REPLACED", before_value=cur_val, after_value=valid_cons_val,
                                readings=readings_str, note=f"{valid_cons_cnt} passes agreed on valid value",
                            )
                        )
                    elif not cur_ok:
                        # Existing value fails check and no >=2 consensus replaced it -> highlight yellow
                        yellow_cells.add((xl_row, col_name))
                        doubtful_cells.append(
                            DoubtfulCellLog(
                                page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                                serial_no=rec.serial_number, column_name=col_name,
                                excel_value=cur_val, all_readings=readings_str,
                                reason=cur_err, crop_image_path=rec.crop_image_path,
                            )
                        )
                    elif len(set(non_empty)) > 1 and top_cnt < 2:
                        # Total disagreement across all reads -> do not guess, highlight yellow
                        yellow_cells.add((xl_row, col_name))
                        doubtful_cells.append(
                            DoubtfulCellLog(
                                page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                                serial_no=rec.serial_number, column_name=col_name,
                                excel_value=cur_val, all_readings=readings_str,
                                reason="OCR readings disagreed with no 2-read consensus",
                                crop_image_path=rec.crop_image_path,
                            )
                        )

        # Missing Serial Neighbour Inference:
        # "A missing serial may be filled from its neighbours only if both sides confirm the sequence. Log it as inferred."
        # Build sequence across ALL cards (active + deleted) in card order so deleted neighbors don't break confirmation.
        ordered_all = sorted(all_records_incl_deleted, key=lambda r: (r.page_no, r.card_index))
        active_to_xl_row = {rec.card_id: idx + 2 for idx, rec in enumerate(ordered_active)}
        for pos, rec in enumerate(ordered_all):
            if rec.status == ElectorStatus.DELETED:
                continue
            if rec.serial_number is None and 0 < pos < len(ordered_all) - 1:
                prev_s = ordered_all[pos - 1].serial_number
                next_s = ordered_all[pos + 1].serial_number
                if prev_s is not None and next_s is not None and (next_s - prev_s) == 2:
                    inferred_val = prev_s + 1
                    rec.serial_number = inferred_val
                    rec.raw_serial_text = str(inferred_val)
                    xl_r = active_to_xl_row[rec.card_id]
                    ws.cell(xl_r, col_indices["Serial No"]).value = inferred_val
                    yellow_cells.discard((xl_r, "Serial No"))
                    # Remove blank serial doubt entry if superseded by valid neighbour inference
                    doubtful_cells = [
                        d for d in doubtful_cells if not (d.card_id == rec.card_id and d.column_name == "Serial No")
                    ]
                    inferred_cnt += 1
                    reverification_logs.append(
                        ReverificationLogEntry(
                            page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                            column_name="Serial No", action="INFERRED_SERIAL", before_value="",
                            after_value=str(inferred_val),
                            readings=f"prev={prev_s}, next={next_s}",
                            note="Inferred from immediate neighbouring serials confirming sequence",
                        )
                    )

        # Document-level checks on final active rows (duplicate EPICs, serial gaps/repeats)
        epic_counts = Counter(r.voter_id for r in ordered_active if r.voter_id)
        dup_epics = {e for e, c in epic_counts.items() if c > 1}
        for offset, rec in enumerate(ordered_active):
            xl_row = offset + 2
            if rec.voter_id in dup_epics:
                yellow_cells.add((xl_row, "Voter ID"))
                if not any(d.card_id == rec.card_id and d.column_name == "Voter ID" and "Duplicate" in d.reason for d in doubtful_cells):
                    doubtful_cells.append(
                        DoubtfulCellLog(
                            page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                            serial_no=rec.serial_number, column_name="Voter ID",
                            excel_value=rec.voter_id, all_readings=f"count={epic_counts[rec.voter_id]}",
                            reason=f"Duplicate Voter ID ({epic_counts[rec.voter_id]}x)",
                            crop_image_path=rec.crop_image_path,
                        )
                    )

        all_serials = [r.serial_number for r in ordered_all if r.serial_number is not None]
        serial_counts = Counter(all_serials)
        expected_max = len(ordered_all)
        for offset, rec in enumerate(ordered_active):
            xl_row = offset + 2
            s = rec.serial_number
            bad_serial_reason = ""
            if s is not None and serial_counts.get(s, 0) > 1:
                bad_serial_reason = f"Duplicate Serial No {s} ({serial_counts[s]}x)"
            elif s is not None and (s < 1 or s > expected_max):
                bad_serial_reason = f"Serial No {s} outside 1..{expected_max}"
            if bad_serial_reason:
                yellow_cells.add((xl_row, "Serial No"))
                if not any(d.card_id == rec.card_id and d.column_name == "Serial No" for d in doubtful_cells):
                    var_data = variants_by_card_id[rec.card_id]
                    rstr = f"300_dpi={str(s)!r} | 400_gray={var_data['gray']['Serial No']!r} | 400_adapt={var_data['adapt']['Serial No']!r}"
                    doubtful_cells.append(
                        DoubtfulCellLog(
                            page_no=rec.page_no, card_index=rec.card_index, card_id=rec.card_id,
                            serial_no=s, column_name="Serial No",
                            excel_value=str(s), all_readings=rstr,
                            reason=bad_serial_reason, crop_image_path=rec.crop_image_path,
                        )
                    )

        # Sync VoterRecord status & review_reasons with Step 2 doubtful_cells so Web UI matches Excel 1:1
        doubts_by_card: Dict[str, List[str]] = {}
        for d in doubtful_cells:
            doubts_by_card.setdefault(d.card_id, []).append(f"{d.column_name}: {d.reason}")
        for rec in ordered_active:
            reasons = doubts_by_card.get(rec.card_id, [])
            rec.review_reasons = reasons
            if reasons:
                rec.status = ElectorStatus.REVIEW
            elif rec.status == ElectorStatus.REVIEW:
                rec.status = ElectorStatus.OK

        # Apply yellow highlight to all doubtful cells in reopened voters.xlsx and save
        for xl_row, col_name in yellow_cells:
            ws.cell(xl_row, col_indices[col_name]).fill = YELLOW_FILL
        wb.save(str(xlsx_path))

        # Count remaining blank cells across all 7 columns in voters.xlsx (excluding intentional non-Father blanks)
        blanks_remaining = 0
        non_father_ids = {r.card_id for r in ordered_active if r.relationship_type and r.relationship_type != RelationshipEnum.FATHER}
        for offset, rec in enumerate(ordered_active):
            xl_row = offset + 2
            for col_name in VOTERS_HEADERS:
                if col_name == "Father Name" and rec.card_id in non_father_ids:
                    continue
                val = ws.cell(xl_row, col_indices[col_name]).value
                if val is None or str(val).strip() == "":
                    blanks_remaining += 1

        # Build Checkpoints & Reconciliation
        report = self._build_validation_report(
            ordered_all=ordered_all,
            ordered_active=ordered_active,
            page_logs=page_logs,
            page_card_counts=page_card_counts,
            total_cards_detected=total_cards_detected,
            summary_counts=summary_counts,
            supplement_logs=supplement_logs,
            doubtful_cells=doubtful_cells,
            reverification_logs=reverification_logs,
            blanks_remaining=blanks_remaining,
            filled_cnt=filled_cnt,
            replaced_cnt=replaced_cnt,
            inferred_cnt=inferred_cnt,
            yellow_count=len(yellow_cells),
            paddle_used=paddle_any,
            detected_language=detected_language,
            language_details=language_details,
        )
        return report, yellow_cells

    @staticmethod
    def _sync_record_attr(rec: VoterRecord, col_name: str, val: str):
        if col_name == "Serial No":
            rec.raw_serial_text = val
            rec.serial_number = int(val) if val.isdigit() else None
        elif col_name == "Voter ID":
            rec.voter_id = val
        elif col_name == "Name":
            rec.name = val
        elif col_name == "Father Name":
            rec.father_name = val
            if rec.relationship_type == RelationshipEnum.FATHER:
                rec.relative_name = val
        elif col_name == "House No":
            rec.house_no = val
        elif col_name == "Age":
            rec.raw_age_text = val
            rec.age = int(val) if val.isdigit() else None
        elif col_name == "Gender":
            rec.raw_gender_text = val
            low = val.strip().lower()
            if low == "male":
                rec.gender = GenderEnum.MALE
            elif low == "female":
                rec.gender = GenderEnum.FEMALE
            elif low == "third gender":
                rec.gender = GenderEnum.THIRD_GENDER

    def _build_validation_report(
        self,
        ordered_all: List[VoterRecord],
        ordered_active: List[VoterRecord],
        page_logs: List[PageClassificationLog],
        page_card_counts: Dict[int, int],
        total_cards_detected: int,
        summary_counts: Optional[SummaryCounts],
        supplement_logs: List[SupplementLogEntry],
        doubtful_cells: List[DoubtfulCellLog],
        reverification_logs: List[ReverificationLogEntry],
        blanks_remaining: int,
        filled_cnt: int,
        replaced_cnt: int,
        inferred_cnt: int,
        yellow_count: int,
        paddle_used: bool,
        detected_language: str,
        language_details: str,
    ) -> ValidationReport:
        from src.models import DeletedEntryLog, NonFatherRelationLog, RecordType

        deleted_recs = [r for r in ordered_all if r.status == ElectorStatus.DELETED]
        deleted_entries = [
            DeletedEntryLog(
                page_no=r.page_no, card_index=r.card_index, card_id=r.card_id,
                serial_no=r.serial_number, voter_id=r.voter_id, name=r.name,
                father_name=r.father_name,
                relation_type=r.relationship_type.value if r.relationship_type else "",
                relation_name=r.relative_name, house_no=r.house_no,
                age=r.age, gender=r.raw_gender_text or (r.gender.value if r.gender else ""),
                deletion_marker=r.deletion_reason_code or ("DELETED STAMP" if r.stamp_detected else "DELETED"),
                crop_image_path=r.crop_image_path,
            )
            for r in deleted_recs
        ]
        non_father_relations = [
            NonFatherRelationLog(
                page_no=r.page_no, card_index=r.card_index, serial_no=r.serial_number,
                voter_id=r.voter_id, name=r.name,
                relation_type=r.relationship_type.value, relation_name=r.relative_name,
            )
            for r in ordered_active
            if r.relationship_type is not None and r.relationship_type != RelationshipEnum.FATHER
        ]

        checkpoints: List[CheckpointResult] = []
        involved_pages: Set[int] = set()

        # 1. Page classification
        unknown_p = [p.page_no for p in page_logs if p.page_type == PageType.UNKNOWN]
        involved_pages.update(unknown_p)
        checkpoints.append(CheckpointResult(
            checkpoint_name="Page Classification",
            passed=len(unknown_p) == 0,
            details="All pages classified cleanly." if not unknown_p else f"Unclassified pages: {unknown_p}",
            pages_involved=unknown_p,
        ))

        # 2. Cards detected = rows written + deleted entries (page by page & total)
        active_by_page = Counter(r.page_no for r in ordered_active)
        del_by_page = Counter(r.page_no for r in deleted_recs)
        bad_pages = []
        for pno, det in sorted(page_card_counts.items()):
            tot_p = active_by_page.get(pno, 0) + del_by_page.get(pno, 0)
            if tot_p != det:
                bad_pages.append(pno)
        closure_ok = len(bad_pages) == 0 and (len(ordered_active) + len(deleted_recs) == total_cards_detected)
        involved_pages.update(bad_pages)
        checkpoints.append(CheckpointResult(
            checkpoint_name="Cards Detected = Rows Written + Deleted Entries",
            passed=closure_ok,
            details=f"{len(ordered_active)} + {len(deleted_recs)} == {total_cards_detected}" if closure_ok else f"Mismatch on pages {bad_pages}",
            pages_involved=bad_pages,
        ))

        # 3. Serial continuity 1..N (no unexplained gaps or repeats)
        all_serials = [r.serial_number for r in ordered_all if r.serial_number is not None]
        scounts = Counter(all_serials)
        dups = sorted(s for s, c in scounts.items() if c > 1)
        expected_n = len(ordered_all)
        aset = set(all_serials)
        gaps = sorted(set(range(1, expected_n + 1)) - aset)
        oor = sorted(s for s in aset if s < 1 or s > expected_n)
        ser_bad_pages = {r.page_no for r in ordered_all if r.serial_number is None or r.serial_number in dups or r.serial_number in oor}
        for g in gaps:
            for r in ordered_all:
                if r.serial_number in (g - 1, g + 1) and (r.serial_number or 0) <= expected_n:
                    ser_bad_pages.add(r.page_no)
        serial_ok = not dups and not gaps and not oor and len(all_serials) == len(ordered_all)
        involved_pages.update(ser_bad_pages)
        checkpoints.append(CheckpointResult(
            checkpoint_name="Serial Sequence (No Unexplained Gaps or Repeats)",
            passed=serial_ok,
            details=f"Serials 1..{expected_n} continuous" if serial_ok else f"missing={gaps[:10]}, out_of_range={oor[:10]}, duplicates={dups[:10]}",
            pages_involved=sorted(ser_bad_pages),
        ))

        # 4. No duplicate EPICs & EPIC format check
        epics = [r.voter_id for r in ordered_active if r.voter_id]
        ecounts = Counter(epics)
        dup_epics = sorted(e for e, c in ecounts.items() if c > 1)
        non_std_epics = [r for r in ordered_active if r.voter_id and not self.epic_validator.validate_epic(r.voter_id)[0]]
        dup_pages = sorted({r.page_no for r in ordered_active if r.voter_id in dup_epics})
        if dup_epics:
            involved_pages.update(dup_pages)
        checkpoints.append(CheckpointResult(
            checkpoint_name="EPIC Format & Uniqueness",
            passed=(len(dup_epics) == 0 and len(non_std_epics) == 0),
            details=f"Duplicate EPICs={len(dup_epics)}, Non-standard/flagged EPICs={len(non_std_epics)}",
            pages_involved=sorted({r.page_no for r in non_std_epics} | set(dup_pages)),
        ))

        # 5. Age 18-120 & Valid Gender
        bad_age_pages = sorted({r.page_no for r in ordered_active if r.age is None or not (18 <= r.age <= 120)})
        bad_gen_pages = sorted({r.page_no for r in ordered_active if r.gender is None})
        checkpoints.append(CheckpointResult(
            checkpoint_name="Age (18-120) & Printed Gender Validity",
            passed=(not bad_age_pages and not bad_gen_pages),
            details="All active rows have valid Age (18-120) and Gender." if (not bad_age_pages and not bad_gen_pages) else f"Age issues pages={bad_age_pages}, Gender issues pages={bad_gen_pages}",
            pages_involved=sorted(set(bad_age_pages) | set(bad_gen_pages)),
        ))

        # 6. Summary Page Totals Reconciliation
        net_male = sum(1 for r in ordered_active if r.gender == GenderEnum.MALE)
        net_female = sum(1 for r in ordered_active if r.gender == GenderEnum.FEMALE)
        net_third = sum(1 for r in ordered_active if r.gender == GenderEnum.THIRD_GENDER)
        net_total = len(ordered_active)
        mother_cnt = sum(1 for r in ordered_all if r.record_type == RecordType.MOTHER_ROLL)
        add_cnt = sum(1 for r in ordered_all if r.record_type == RecordType.SUPPLEMENT_ADDITION)
        del_cnt = len(deleted_recs)

        extracted_totals = {
            "total_cards": len(ordered_all),
            "mother_total": mother_cnt,
            "additions": add_cnt,
            "deletions": del_cnt,
            "net_male": net_male,
            "net_female": net_female,
            "net_third_gender": net_third,
            "net_total": net_total,
        }
        match_results: Dict[str, bool] = {}
        summary_ok = False
        sum_pages = [p.page_no for p in page_logs if p.page_type == PageType.SUMMARY]
        sum_details = "Summary page missing or unparsed"
        if summary_counts is not None and not summary_counts.parse_warnings:
            match_results = {
                "net_male": net_male == (summary_counts.net_male or 0),
                "net_female": net_female == (summary_counts.net_female or 0),
                "net_third_gender": net_third == (summary_counts.net_third or 0),
                "net_total": net_total == (summary_counts.net_total or 0),
                "mother_total": mother_cnt == (summary_counts.mother_total or 0),
                "additions": add_cnt == (summary_counts.additions_total or 0),
                "deletions": del_cnt == (summary_counts.deletions_total or 0),
            }
            summary_ok = all(match_results.values())
            if summary_ok:
                sum_details = f"Matched Summary page: Net={net_total} (M={net_male}, F={net_female}, TG={net_third}), Deleted={del_cnt}"
            else:
                bad_keys = [k for k, ok in match_results.items() if not ok]
                sum_details = f"Summary mismatch on {bad_keys}"
                involved_pages.update(sum_pages)
                involved_pages.update(bad_gen_pages)
        else:
            involved_pages.update(sum_pages)

        checkpoints.append(CheckpointResult(
            checkpoint_name="Summary Page Totals Match",
            passed=summary_ok,
            details=sum_details,
            pages_involved=sorted(involved_pages) if not summary_ok else [],
        ))

        all_ok = closure_ok and serial_ok and summary_ok and (len(unknown_p) == 0) and (len(dup_epics) == 0)
        return ValidationReport(
            is_valid=all_ok,
            verification_status="VERIFIED" if all_ok else "NOT VERIFIED",
            detected_language=detected_language,
            language_details=language_details,
            summary_counts=summary_counts,
            extracted_totals=extracted_totals,
            match_results=match_results,
            closure_assertion_passed=closure_ok,
            total_cards_detected=total_cards_detected,
            valid_records_count=len(ordered_active),
            flagged_count=yellow_count,
            deleted_count=del_cnt,
            pages_involved=sorted(involved_pages),
            checkpoints=checkpoints,
            page_logs=page_logs,
            supplement_logs=supplement_logs,
            doubtful_cells=doubtful_cells,
            deleted_entries=deleted_entries,
            non_father_relations=non_father_relations,
            reverification_logs=reverification_logs,
            reverification_summary=ReverificationSummary(
                total_rows_checked=len(ordered_active),
                blank_cells_remaining=blanks_remaining,
                filled_on_reverification=filled_cnt,
                replaced_on_reverification=replaced_cnt,
                inferred_serials=inferred_cnt,
                flagged_cells_count=yellow_count,
                deleted_excluded_count=del_cnt,
                paddle_used=paddle_used,
            ),
        )
