"""Electoral Roll Pipeline: Local deterministic conversion from PDF to verified Excel."""

import concurrent.futures
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from PIL import Image

from src.config import OCR_MIN_CONFIDENCE, RENDER_DPI_PRIMARY, RENDER_DPI_RETRY, load_labels_config
from src.cross_verifier import CrossVerifier
from src.excel_exporter import ExcelExporter
from src.field_extractor import FieldExtractor
from src.layout_detector import LayoutDetector
from src.models import (
    ElectorStatus,
    ExtractionError,
    PageClassificationLog,
    PageType,
    ProgressUpdate,
    RecordType,
    SummaryCounts,
    VoterRecord,
)
from src.ocr_engine import OCREngine
from src.page_classifier import PageClassificationError, PageClassifier
from src.pdf_processor import PDFProcessor
from src.status_detector import StatusDetector
from src.summary_parser import SummaryPageParser
from src.validator import PipelineValidator
from src.voter_card_detector import CardCropResult, VoterCardDetector
from src.voter_id_validator import VoterIDValidator

logger = logging.getLogger(__name__)


class ElectoralRollPipeline:
    """
    End-to-end local Electoral Roll PDF-to-Excel pipeline:
    - 300 DPI rendering (400 DPI retry for weak cards)
    - Page classification logging (unclassifiable pages raise errors, never skipped)
    - OpenCV deskew & border-based card detection (left-to-right, top-to-bottom)
    - Zone OCR (digits-only Serial, A-Z0-9/ EPIC, language-configured text block excluding Photo)
    - Enlarged-crop verification (no look-alike auto-correction)
    - DELETED stamp detection & suppression + Supplements handling
    - Validation, Reconciliation, and 3-sheet Excel workbook export
    """

    def __init__(self, labels_config_path: Optional[Path] = None, max_workers: int = 6):
        self.cfg = load_labels_config(labels_config_path)
        self.max_workers = max_workers
        self.layout_detector = LayoutDetector()
        self.page_classifier = PageClassifier(layout_detector=self.layout_detector)
        self.card_detector = VoterCardDetector()
        self.ocr_engine = OCREngine(lang=self.cfg.get("ocr_languages", "eng"))
        self.field_extractor = FieldExtractor(labels_config_path)
        self.status_detector = StatusDetector(deletion_legend=self.cfg.get("deletion_codes"))
        self.epic_validator = VoterIDValidator()
        self.summary_parser = SummaryPageParser()
        self.validator = PipelineValidator()
        self.excel_exporter = ExcelExporter()

    @staticmethod
    def _notify(
        callback: Optional[Callable[[ProgressUpdate], None]],
        stage: str,
        current: int,
        total: int,
        message: str,
    ):
        if callback:
            pct = round((current / max(1, total)) * 100.0, 1)
            callback(
                ProgressUpdate(
                    stage=stage,
                    current=current,
                    total=total,
                    percentage=pct,
                    message=message,
                )
            )

    @staticmethod
    def _completeness_score(fields: Dict[str, Any], conf: float) -> Tuple[int, float]:
        score = 0
        if fields.get("name"):
            score += 2
        if fields.get("relative_name"):
            score += 2
        if fields.get("house_no"):
            score += 1
        if fields.get("age") is not None:
            score += 1
        if fields.get("gender") is not None:
            score += 1
        return score, conf

    def _process_card(
        self,
        page_num: int,
        page_type: PageType,
        card_meta: Dict[str, Any],
        crop_300: CardCropResult,
        crop_400_getter: Callable[[], CardCropResult],
    ) -> Tuple[VoterRecord, Image.Image]:
        """OCR zones, run 400 DPI / enlarged-crop verification, detect marks, and construct VoterRecord."""
        # 1. Serial & badge
        ser_res = self.ocr_engine.ocr_serial_digits(crop_300.serial_image)
        badge = self.ocr_engine.ocr_badge_symbol(crop_300.badge_image) if crop_300.has_left_badge else ""

        # 2. EPIC
        epic_res = self.ocr_engine.ocr_epic(crop_300.epic_image)

        # 3. Mark / Stamp detection on text block
        stamp_detected, stamp_note = self.status_detector.detect_deleted_stamp(crop_300.details_image)

        # 4. Text block OCR (run cleaned version too if DELETED stamp detected)
        raw_text, raw_conf = self.ocr_engine.ocr_text_block(crop_300.details_image, enlarged=False)
        fields = self.field_extractor.parse_text_block(raw_text)
        best_conf = raw_conf

        if stamp_detected:
            cleaned_img = self.status_detector.remove_stamp_for_ocr(crop_300.details_image)
            clean_text, clean_conf = self.ocr_engine.ocr_text_block(cleaned_img, enlarged=False)
            clean_fields = self.field_extractor.parse_text_block(clean_text)
            if self._completeness_score(clean_fields, clean_conf) >= self._completeness_score(fields, raw_conf):
                fields = clean_fields
                best_conf = clean_conf

        # 5. Check if weak card -> retry at 400 DPI
        missing_any = (
            not ser_res["text"]
            or not epic_res["text"]
            or not fields["name"]
            or not fields["relative_name"]
            or not fields["house_no"]
            or fields["age"] is None
            or fields["gender"] is None
        )
        enlarged_text_diff = False
        is_weak = missing_any or best_conf < OCR_MIN_CONFIDENCE or ser_res["mismatch"] or epic_res["mismatch"]

        if is_weak:
            crop_400 = crop_400_getter()
            # Re-check serial & EPIC with genuine 400 DPI crop
            ser_res = self.ocr_engine.ocr_serial_digits(crop_300.serial_image, crop_400.serial_image)
            epic_res = self.ocr_engine.ocr_epic(crop_300.epic_image, crop_400.epic_image)
            if not badge and crop_400.has_left_badge:
                badge = self.ocr_engine.ocr_badge_symbol(crop_400.badge_image)

            target_400_details = (
                self.status_detector.remove_stamp_for_ocr(crop_400.details_image)
                if stamp_detected
                else crop_400.details_image
            )
            text_400, conf_400 = self.ocr_engine.ocr_text_block(target_400_details, enlarged=False)
            fields_400 = self.field_extractor.parse_text_block(text_400)

            # Compare core parsed fields between 300 DPI and 400 DPI when both produced values
            if (
                (fields["name"] and fields_400["name"] and fields["name"] != fields_400["name"])
                or (fields["relative_name"] and fields_400["relative_name"] and fields["relative_name"] != fields_400["relative_name"])
            ):
                enlarged_text_diff = True

            if self._completeness_score(fields_400, conf_400) > self._completeness_score(fields, best_conf):
                fields = fields_400
                best_conf = conf_400

        # Optional PaddleOCR on still-weak/flagged cards (never invents fields, adds diagnostic note)
        extra_notes: List[str] = []
        if stamp_detected and stamp_note:
            extra_notes.append(stamp_note)
        if self.ocr_engine.has_paddle and (best_conf < OCR_MIN_CONFIDENCE or missing_any):
            p_txt, p_conf = self.ocr_engine.ocr_paddle(crop_300.details_image)
            if p_txt:
                extra_notes.append(f"PaddleOCR conf={p_conf:.1f}%")

        # Determine deletion / modification / record type
        del_code, del_desc = self.status_detector.parse_deletion_code(badge) if badge in ("E", "S", "R", "M", "Q") else (None, None)
        has_hash = badge == "#"

        if page_type == PageType.ADDITIONS:
            rec_type = RecordType.SUPPLEMENT_ADDITION
        elif page_type == PageType.DELETIONS:
            rec_type = RecordType.SUPPLEMENT_DELETION
        elif page_type == PageType.CORRECTIONS:
            rec_type = RecordType.SUPPLEMENT_CORRECTION
        else:
            rec_type = RecordType.MOTHER_ROLL

        is_deleted = bool(del_code or stamp_detected or page_type == PageType.DELETIONS)
        status = ElectorStatus.DELETED if is_deleted else ElectorStatus.OK

        serial_str = ser_res["text"]
        serial_num = int(serial_str) if serial_str.isdigit() else None
        _, preserved_epic, _ = self.epic_validator.validate_epic(epic_res["text"])

        rec = VoterRecord(
            serial_number=serial_num,
            raw_serial_text=serial_str,
            has_hash_marker=has_hash,
            voter_id=preserved_epic,
            name=fields["name"],
            father_name=fields["father_name"],
            house_no=fields["house_no"],
            age=fields["age"],
            raw_age_text=fields["raw_age_text"],
            gender=fields["gender"],
            raw_gender_text=fields["raw_gender_text"],
            relationship_type=fields["relationship_type"],
            relative_name=fields["relative_name"],
            status=status,
            page_no=page_num,
            card_index=card_meta["card_index"],
            card_id=crop_300.card_id,
            record_type=rec_type,
            deletion_reason_code=del_code,
            deletion_reason_desc=del_desc,
            ocr_confidence=best_conf,
            labels_found=fields["labels_found"],
            serial_mismatch=ser_res["mismatch"],
            epic_mismatch=epic_res["mismatch"],
            enlarged_crop_diff=enlarged_text_diff,
            stamp_detected=stamp_detected,
            extraction_notes="; ".join(extra_notes),
        )
        return rec, crop_300.full_image

    def run(
        self,
        pdf_path: Union[str, Path],
        output_dir: Union[str, Path],
        output_xlsx_path: Optional[Union[str, Path]] = None,
        debug_dir: Optional[Union[str, Path]] = None,
        save_debug_images: bool = False,
        save_review_crops_dir: Optional[Union[str, Path]] = None,
        strict_classification: bool = True,
        progress_callback: Optional[Callable[[ProgressUpdate], None]] = None,
    ) -> Dict[str, Any]:
        """Run the full PDF-to-Excel pipeline on a single electoral roll PDF."""
        pdf_file = Path(pdf_path)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        xlsx_path = Path(output_xlsx_path) if output_xlsx_path else out_dir / f"{pdf_file.stem}.xlsx"

        self._notify(progress_callback, "INITIALIZING", 0, 100, f"Opening {pdf_file.name}")

        page_logs: List[PageClassificationLog] = []
        page_card_counts: Dict[int, int] = {}
        total_cards_detected = 0
        summary_counts: Optional[SummaryCounts] = None

        mother_records: List[VoterRecord] = []
        addition_records: List[VoterRecord] = []
        deletion_records: List[VoterRecord] = []
        correction_records: List[VoterRecord] = []
        card_images: Dict[str, Image.Image] = {}

        # Stage 1: Classify pages & detect cards at 300 DPI
        page_jobs: List[Tuple[int, PageType, Image.Image, List[Dict[str, Any]], List[CardCropResult]]] = []

        with PDFProcessor(pdf_file) as proc:
            total_pages = len(proc)
            for p_idx in range(total_pages):
                pno = p_idx + 1
                img300, _ = proc.render_page(p_idx, dpi=RENDER_DPI_PRIMARY)
                deskewed300, skew_angle = self.layout_detector.deskew_image(img300)
                cards = self.layout_detector.detect_active_cards(deskewed300, pno, deskew=False)
                ptype, evidence = self.page_classifier.classify_with_evidence(
                    pno, deskewed300, detected_cards_count=len(cards)
                )

                is_voter_page = self.page_classifier.should_extract_voters(ptype)
                reported_count = len(cards) if is_voter_page else 0

                plog = PageClassificationLog(
                    page_no=pno,
                    page_type=ptype,
                    evidence=evidence,
                    card_count=reported_count,
                    skew_angle=skew_angle,
                    render_dpi=RENDER_DPI_PRIMARY,
                    image_size=f"{deskewed300.width}x{deskewed300.height}",
                    error="" if ptype != PageType.UNKNOWN else f"Unclassifiable page: {evidence}",
                )
                page_logs.append(plog)

                if ptype == PageType.UNKNOWN and strict_classification:
                    raise PageClassificationError(f"{pdf_file.name} Page {pno} cannot be classified: {evidence}")

                if ptype == PageType.SUMMARY and summary_counts is None:
                    summary_counts = self.summary_parser.parse(deskewed300)

                if is_voter_page:
                    page_card_counts[pno] = len(cards)
                    total_cards_detected += len(cards)
                    crops_300 = [self.card_detector.crop_card(deskewed300, cm) for cm in cards]
                    page_jobs.append((pno, ptype, deskewed300, cards, crops_300))

                    if save_debug_images and debug_dir is not None:
                        dbg_path = Path(debug_dir) / f"{pdf_file.stem}_p{pno:03d}_boxes.png"
                        self.layout_detector.draw_debug_boxes(
                            deskewed300,
                            cards,
                            output_path=dbg_path,
                            page_label=f"{pdf_file.name} | p{pno} ({ptype.value}) | {len(cards)} cards",
                        )

                self._notify(
                    progress_callback,
                    "CLASSIFYING_PAGES",
                    int(5 + (pno / max(1, total_pages)) * 15),
                    100,
                    f"Classified page {pno}/{total_pages}: {ptype.value}",
                )

            # Prepare lazy thread-safe 400 DPI page renderer for weak-card retries
            page_400_cache: Dict[int, Image.Image] = {}
            import threading
            cache_lock = threading.Lock()

            def make_400_getter(pno_target: int, d300_w: int, d300_h: int, card_meta_target: Dict[str, Any]):
                def _get() -> CardCropResult:
                    with cache_lock:
                        if pno_target not in page_400_cache:
                            i400, _ = proc.render_page(pno_target - 1, dpi=RENDER_DPI_RETRY)
                            d400, _ = self.layout_detector.deskew_image(i400)
                            page_400_cache[pno_target] = d400
                        img400 = page_400_cache[pno_target]
                    sx = img400.width / float(d300_w)
                    sy = img400.height / float(d300_h)
                    bx, by, bw, bh = card_meta_target["bbox"]
                    meta400 = dict(card_meta_target)
                    meta400["bbox"] = (int(bx * sx), int(by * sy), int(bw * sx), int(bh * sy))
                    return self.card_detector.crop_card(img400, meta400)
                return _get

            # Stage 2 & 3: Zone OCR, Mark Detection & Retry across cards in parallel
            work_items = []
            for pno, ptype, d300, cards, crops_300 in page_jobs:
                for cm, crop_300 in zip(cards, crops_300):
                    getter_400 = make_400_getter(pno, d300.width, d300.height, cm)
                    work_items.append((pno, ptype, cm, crop_300, getter_400))

            total_items = len(work_items)
            self._notify(progress_callback, "OCR_CARDS", 22, 100, f"Extracting {total_items} cards...")

            extracted_pairs: List[Tuple[PageType, VoterRecord, Image.Image]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                future_map = {
                    executor.submit(self._process_card, pno, ptype, cm, crop_300, getter_400): (pno, ptype, cm)
                    for (pno, ptype, cm, crop_300, getter_400) in work_items
                }
                done_cnt = 0
                for fut in concurrent.futures.as_completed(future_map):
                    pno, ptype, cm = future_map[fut]
                    rec, card_img = fut.result()
                    extracted_pairs.append((ptype, rec, card_img))
                    done_cnt += 1
                    if done_cnt % 60 == 0 or done_cnt == total_items:
                        pct = 22 + int((done_cnt / max(1, total_items)) * 65)
                        self._notify(
                            progress_callback,
                            "OCR_CARDS",
                            pct,
                            100,
                            f"Processed {done_cnt}/{total_items} voter cards...",
                        )

        # Sort deterministically by page, then card index
        extracted_pairs.sort(key=lambda item: (item[1].page_no, item[1].card_index))

        for ptype, rec, card_img in extracted_pairs:
            card_images[rec.card_id] = card_img
            if ptype == PageType.ADDITIONS:
                addition_records.append(rec)
            elif ptype == PageType.DELETIONS:
                deletion_records.append(rec)
            elif ptype == PageType.CORRECTIONS:
                correction_records.append(rec)
            else:
                mother_records.append(rec)

        # Apply supplements (additions, deletions, corrections) while never deleting rows
        all_records, supplement_logs = self.status_detector.apply_supplements(
            mother_records=mother_records,
            addition_records=addition_records,
            deletion_records=deletion_records,
            correction_records=correction_records,
        )

        # Stage 4: Validate & Reconcile
        self._notify(progress_callback, "VALIDATING", 90, 100, "Validating rows and reconciling against Summary...")
        report = self.validator.validate_dataset(
            records=all_records,
            errors=[],
            page_card_counts=page_card_counts,
            total_cards_detected=total_cards_detected,
            page_logs=page_logs,
            summary_counts=summary_counts,
            supplement_logs=supplement_logs,
        )

        # Save review crop PNGs ONLY for flagged records if a directory was requested (e.g. Web Review UI)
        if save_review_crops_dir is not None:
            crops_dir = Path(save_review_crops_dir)
            crops_dir.mkdir(parents=True, exist_ok=True)
            for rec in all_records:
                if rec.is_flagged and rec.card_id in card_images:
                    cpath = crops_dir / f"{rec.card_id}.png"
                    card_images[rec.card_id].save(str(cpath))
                    rec.crop_image_path = str(cpath)

        # Export unified workbook (Voters, Review with embedded card images, Summary)
        self._notify(progress_callback, "EXPORTING", 95, 100, f"Writing workbook {xlsx_path.name}...")
        saved_xlsx = self.excel_exporter.export_workbook(
            records=all_records,
            report=report,
            output_path=xlsx_path,
            card_images=card_images,
        )

        self._notify(progress_callback, "COMPLETED", 100, 100, f"Done ({report.verification_status})")

        return {
            "verification_status": report.verification_status,
            "is_valid": report.is_valid,
            "total_cards_detected": total_cards_detected,
            "valid_records_count": len(all_records),
            "flagged_count": report.flagged_count,
            "deleted_count": report.deleted_count,
            "errors_count": 0,
            "records": all_records,
            "validation_report": report,
            "output_file": saved_xlsx,
            "output_files": {"workbook": saved_xlsx, "voters": saved_xlsx},
            "card_images": card_images,
        }
