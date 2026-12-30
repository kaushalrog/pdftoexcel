"""Electoral Roll Pipeline: Step 1 (300 DPI Extract -> voters.xlsx) + Step 2 (400 DPI Re-Verify)."""

import concurrent.futures
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from PIL import Image

from src.config import RENDER_DPI_PRIMARY, load_labels_config
from src.excel_exporter import ExcelExporter
from src.field_extractor import FieldExtractor
from src.layout_detector import LayoutDetector
from src.models import (
    ElectorStatus,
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
from src.reverifier import Step2Reverifier
from src.status_detector import StatusDetector
from src.summary_parser import SummaryPageParser
from src.voter_card_detector import CardCropResult, VoterCardDetector
from src.voter_id_validator import VoterIDValidator

logger = logging.getLogger(__name__)


class ElectoralRollPipeline:
    """
    Two-pass Electoral Roll PDF-to-Excel pipeline:
    - Step 1: 300 DPI render, deskew, OpenCV border detection (with neighbour grid rebuild),
      zone OCR, config-driven label parsing, deleted/correction supplement handling, save all
      card crops, and write initial 7-column voters.xlsx (excluding DELETED rows).
    - Step 2: Reopen voters.xlsx, re-render cards at 400 DPI with two other preprocessing
      variants (+ watermark removal / PaddleOCR where applicable), apply consensus fill/replace,
      infer missing serials from neighbours, highlight doubtful cells yellow, and write
      verification_report.xlsx.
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
        self.excel_exporter = ExcelExporter()
        self.reverifier = Step2Reverifier(
            ocr_engine=self.ocr_engine,
            field_extractor=self.field_extractor,
            status_detector=self.status_detector,
            layout_detector=self.layout_detector,
            card_detector=self.card_detector,
            max_workers=max_workers,
        )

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
            callback(ProgressUpdate(stage=stage, current=current, total=total, percentage=pct, message=message))

    def _ocr_card_step1(
        self,
        page_num: int,
        page_type: PageType,
        card_meta: Dict[str, Any],
        crop_300: CardCropResult,
        crop_path: Path,
    ) -> Tuple[VoterRecord, Image.Image]:
        """Step 1 OCR on 300 DPI zone crops (serial digits, 2x single-line EPIC, text block)."""
        # Save every card crop with page and card number
        crop_path.parent.mkdir(parents=True, exist_ok=True)
        crop_300.full_image.save(str(crop_path))

        # Serial (digits only) + badge ('#' or E/S/R/M/Q)
        ser_img = self.ocr_engine._clean_bg(self.ocr_engine.enlarge_image(crop_300.serial_image, 1.5))
        ser_txt, ser_conf = self.ocr_engine.ocr_tesseract(ser_img, psm=7, whitelist="0123456789", lang="eng")
        serial_str = "".join(ch for ch in ser_txt if ch.isdigit())
        badge = self.ocr_engine.ocr_badge_symbol(crop_300.badge_image) if crop_300.has_left_badge else ""

        # EPIC (2x upscale, single line, A-Z 0-9 /)
        epic_img_2x = self.ocr_engine._clean_bg(self.ocr_engine.enlarge_image(crop_300.epic_image, 2.0))
        epic_txt, _ = self.ocr_engine.ocr_tesseract(
            epic_img_2x, psm=7, whitelist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/", lang="eng"
        )
        preserved_epic = epic_txt.strip().replace(" ", "")

        # Watermark / DELETED stamp detection
        stamp_detected, stamp_note = self.status_detector.detect_deleted_stamp(crop_300.details_image)

        # Text block (excluding photo)
        raw_text, raw_conf = self.ocr_engine.ocr_text_block(crop_300.details_image, enlarged=False)
        fields = self.field_extractor.parse_text_block(raw_text)
        best_conf = raw_conf

        if stamp_detected:
            cleaned_img = self.status_detector.remove_stamp_for_ocr(crop_300.details_image)
            clean_text, clean_conf = self.ocr_engine.ocr_text_block(cleaned_img, enlarged=False)
            clean_fields = self.field_extractor.parse_text_block(clean_text)
            best_score = sum(bool(clean_fields.get(k)) for k in ("name", "relative_name", "house_no", "age", "gender"))
            if best_score >= sum(bool(fields.get(k)) for k in ("name", "relative_name", "house_no", "age", "gender")):
                fields = clean_fields
                best_conf = clean_conf
            # For stamp-occluded cards still missing fields, try 400_gray + neural OCR cleanly
            if best_score < 5:
                g400_txt, g400_conf = self.ocr_engine.ocr_tesseract(
                    self.ocr_engine.preprocess_400_gray(cleaned_img), psm=6, lang=self.ocr_engine.lang
                )
                g400_fields = self.field_extractor.parse_text_block(g400_txt)
                g_score = sum(bool(g400_fields.get(k)) for k in ("name", "relative_name", "house_no", "age", "gender"))
                if g_score > best_score:
                    fields = g400_fields
                    best_conf = g400_conf
                    best_score = g_score
                if best_score < 5 and self.ocr_engine.has_paddle:
                    n_txt, n_conf = self.ocr_engine.ocr_paddle(crop_300.details_image)
                    if n_txt:
                        n_fields = self.field_extractor.parse_text_block(n_txt)
                        if sum(bool(n_fields.get(k)) for k in ("name", "relative_name", "house_no", "age", "gender")) > best_score:
                            fields = n_fields
                            best_conf = n_conf

        del_code, del_desc = (
            self.status_detector.parse_deletion_code(badge)
            if badge in ("E", "S", "R", "M", "Q")
            else (None, None)
        )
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
        serial_num = int(serial_str) if serial_str.isdigit() else None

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
            stamp_detected=stamp_detected,
            crop_image_path=str(crop_path),
            extraction_notes=stamp_note,
        )
        return rec, crop_300.full_image

    def run(
        self,
        pdf_path: Union[str, Path],
        output_dir: Union[str, Path],
        debug_dir: Optional[Union[str, Path]] = None,
        save_debug_images: bool = False,
        strict_classification: bool = True,
        progress_callback: Optional[Callable[[ProgressUpdate], None]] = None,
    ) -> Dict[str, Any]:
        """Run Step 1 (Extract -> voters.xlsx) followed by Step 2 (Re-Verify -> verification_report.xlsx)."""
        pdf_file = Path(pdf_path)
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        crops_dir = out_dir / "crops"
        crops_dir.mkdir(parents=True, exist_ok=True)

        voters_xlsx_path = out_dir / "voters.xlsx"
        report_xlsx_path = out_dir / "verification_report.xlsx"

        self._notify(progress_callback, "STEP1_CLASSIFY", 0, 100, f"Classifying pages in {pdf_file.name}...")

        page_logs: List[PageClassificationLog] = []
        page_card_counts: Dict[int, int] = {}
        page_sizes_300: Dict[int, Tuple[int, int]] = {}
        total_cards_detected = 0
        summary_counts: Optional[SummaryCounts] = None

        card_meta_by_id: Dict[str, Dict[str, Any]] = {}
        work_items: List[Tuple[int, PageType, Dict[str, Any], CardCropResult, Path]] = []
        sample_text_crops: List[Image.Image] = []

        with PDFProcessor(pdf_file) as proc:
            total_pages = len(proc)
            for p_idx in range(total_pages):
                pno = p_idx + 1
                img300, _ = proc.render_page(p_idx, dpi=RENDER_DPI_PRIMARY)
                deskewed300, skew_angle = self.layout_detector.deskew_image(img300)
                page_sizes_300[pno] = (deskewed300.width, deskewed300.height)

                cards = self.layout_detector.detect_active_cards(deskewed300, pno, deskew=False)
                ptype, evidence = self.page_classifier.classify_with_evidence(
                    pno, deskewed300, detected_cards_count=len(cards)
                )

                is_voter_page = self.page_classifier.should_extract_voters(ptype)
                reported_count = len(cards) if is_voter_page else 0
                rebuilt_cnt = sum(1 for cm in cards if cm.get("rebuilt_from_neighbors"))
                ev_full = evidence + (f" (rebuilt {rebuilt_cnt} card(s) from neighbours)" if rebuilt_cnt else "")

                page_logs.append(
                    PageClassificationLog(
                        page_no=pno,
                        page_type=ptype,
                        evidence=ev_full,
                        card_count=reported_count,
                        skew_angle=skew_angle,
                        render_dpi=RENDER_DPI_PRIMARY,
                        image_size=f"{deskewed300.width}x{deskewed300.height}",
                        error="" if ptype != PageType.UNKNOWN else f"Unclassifiable page: {evidence}",
                    )
                )

                if ptype == PageType.UNKNOWN and strict_classification:
                    raise PageClassificationError(f"{pdf_file.name} Page {pno} cannot be classified: {evidence}")

                if ptype == PageType.SUMMARY and summary_counts is None:
                    summary_counts = self.summary_parser.parse(deskewed300)

                if is_voter_page:
                    page_card_counts[pno] = len(cards)
                    total_cards_detected += len(cards)
                    for cm in cards:
                        crop_res = self.card_detector.crop_card(deskewed300, cm)
                        card_meta_by_id[crop_res.card_id] = cm
                        cpath = crops_dir / f"p{pno:03d}_c{cm['card_index']:02d}.png"
                        work_items.append((pno, ptype, cm, crop_res, cpath))
                        if len(sample_text_crops) < 5:
                            sample_text_crops.append(crop_res.details_image)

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
                    "STEP1_CLASSIFY",
                    int(5 + (pno / max(1, total_pages)) * 15),
                    100,
                    f"Page {pno}/{total_pages}: {ptype.value} ({reported_count} cards)",
                )

        # Detect language on sampled card crops
        detected_lang, lang_ok, lang_details = self.ocr_engine.detect_roll_language(sample_text_crops)
        if not lang_ok:
            logger.warning(f"Language check uncertain: {lang_details}")

        # Step 1 parallel card OCR
        self._notify(progress_callback, "STEP1_EXTRACT", 22, 100, f"Step 1 extracting {len(work_items)} cards at 300 DPI...")
        extracted_pairs: List[Tuple[PageType, VoterRecord, Image.Image]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            fmap = {
                executor.submit(self._ocr_card_step1, pno, ptype, cm, crop_res, cpath): (pno, ptype)
                for (pno, ptype, cm, crop_res, cpath) in work_items
            }
            done_cnt = 0
            for fut in concurrent.futures.as_completed(fmap):
                ptype = fmap[fut][1]
                rec, cimg = fut.result()
                extracted_pairs.append((ptype, rec, cimg))
                done_cnt += 1
                if done_cnt % 60 == 0 or done_cnt == len(work_items):
                    pct = 22 + int((done_cnt / max(1, len(work_items))) * 33)
                    self._notify(progress_callback, "STEP1_EXTRACT", pct, 100, f"Step 1: {done_cnt}/{len(work_items)} cards...")

        extracted_pairs.sort(key=lambda item: (item[1].page_no, item[1].card_index))

        mother_records: List[VoterRecord] = []
        addition_records: List[VoterRecord] = []
        deletion_records: List[VoterRecord] = []
        correction_records: List[VoterRecord] = []
        card_images: Dict[str, Image.Image] = {}

        for ptype, rec, cimg in extracted_pairs:
            card_images[rec.card_id] = cimg
            if ptype == PageType.ADDITIONS:
                addition_records.append(rec)
            elif ptype == PageType.DELETIONS:
                deletion_records.append(rec)
            elif ptype == PageType.CORRECTIONS:
                correction_records.append(rec)
            else:
                mother_records.append(rec)

        all_records, supplement_logs = self.status_detector.apply_supplements(
            mother_records=mother_records,
            addition_records=addition_records,
            deletion_records=deletion_records,
            correction_records=correction_records,
        )

        # Write Step 1 voters.xlsx (1 sheet, 7 columns, DELETED excluded)
        self._notify(progress_callback, "STEP1_WRITE", 58, 100, "Writing initial voters.xlsx...")
        self.excel_exporter.export_voters_xlsx(all_records, voters_xlsx_path)

        # Step 2: Reopen voters.xlsx and check EVERY row at 400 DPI with two other preprocessing variants
        self._notify(progress_callback, "STEP2_REVERIFY", 60, 100, "Step 2 re-verifying every row at 400 DPI...")
        active_records = [r for r in all_records if r.status != ElectorStatus.DELETED]
        report, yellow_cells = self.reverifier.reverify_workbook(
            pdf_path=pdf_file,
            voters_xlsx_path=voters_xlsx_path,
            active_records=active_records,
            all_records_incl_deleted=all_records,
            card_meta_by_id=card_meta_by_id,
            page_sizes_300=page_sizes_300,
            page_logs=page_logs,
            page_card_counts=page_card_counts,
            total_cards_detected=total_cards_detected,
            summary_counts=summary_counts,
            supplement_logs=supplement_logs,
            detected_language=detected_lang,
            language_details=lang_details,
            progress_callback=progress_callback,
        )

        # Export separate verification_report.xlsx
        self._notify(progress_callback, "EXPORT_REPORT", 94, 100, "Writing verification_report.xlsx...")
        self.excel_exporter.export_verification_report_xlsx(
            report=report,
            output_path=report_xlsx_path,
            card_images=card_images,
        )

        self._notify(progress_callback, "COMPLETED", 100, 100, f"Done ({report.verification_status})")

        return {
            "verification_status": report.verification_status,
            "is_valid": report.is_valid,
            "total_cards_detected": total_cards_detected,
            "valid_records_count": report.valid_records_count,
            "flagged_count": report.flagged_count,
            "deleted_count": report.deleted_count,
            "yellow_cells": yellow_cells,
            "records": all_records,
            "active_records": [r for r in all_records if r.status != ElectorStatus.DELETED],
            "validation_report": report,
            "output_file": voters_xlsx_path,
            "output_files": {
                "voters": voters_xlsx_path,
                "verification_report": report_xlsx_path,
                "crops_dir": crops_dir,
            },
            "card_images": card_images,
        }
