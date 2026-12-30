"""Cross-Verification & Validation Engine: Per-row validation and full-roll reconciliation."""

from collections import Counter
import re
from typing import Dict, List, Optional, Set, Tuple

from src.config import OCR_MIN_CONFIDENCE
from src.models import (
    CheckpointResult,
    ElectorStatus,
    ExtractionError,
    GenderEnum,
    GroundTruthSummary,
    PageClassificationLog,
    PageType,
    RecordType,
    SummaryCounts,
    SupplementLogEntry,
    ValidationReport,
    VoterRecord,
)
from src.voter_id_validator import VoterIDValidator


class CrossVerifier:
    """
    Validates individual rows (setting REVIEW + Review Reason) and runs full-roll
    reconciliation against page card counts, serial continuity (1..N), and Summary page totals.
    """

    # Allows Unicode/ASCII letters, spaces, dot, hyphen, apostrophe in names (rejects digits & stray symbols)
    ALLOWED_NAME_RE = re.compile(r"^[^\W\d_]+(?:[.\-'\s]+[^\W\d_]+)*\.?$", re.UNICODE)

    def __init__(self, min_ocr_confidence: float = OCR_MIN_CONFIDENCE):
        self.min_ocr_confidence = min_ocr_confidence
        self.epic_validator = VoterIDValidator()

    @classmethod
    def _has_digits_or_stray_symbols(cls, value: str) -> Optional[str]:
        v = (value or "").strip()
        if not v:
            return None
        if re.search(r"\d", v):
            return "contains digits"
        bad = [ch for ch in v if not (ch.isalpha() or ch in (" ", ".", "-", "'"))]
        if bad:
            uniq = "".join(sorted(set(bad)))
            return f"contains stray symbol(s) {uniq!r}"
        return None

    def validate_and_flag_records(self, records: List[VoterRecord]) -> List[VoterRecord]:
        """
        Run every row-level validation check and populate review_reasons & Status.
        Keeps Status=DELETED on deleted entries while still populating review_reasons if unclear.
        """
        epic_counts = Counter(r.voter_id for r in records if r.voter_id)
        serial_counts = Counter(r.serial_number for r in records if r.serial_number is not None)

        prev_serial: Optional[int] = None
        for r in records:
            reasons: List[str] = list(r.review_reasons)

            # 1. Required fields & labels found
            if r.serial_number is None or r.serial_number <= 0:
                reasons.append("Missing or invalid Serial No")
            if not r.voter_id:
                reasons.append("Missing Voter ID")
            if not r.name:
                reasons.append("Missing Name")
            if r.relationship_type is None:
                reasons.append("Missing Relation Type")
            if not r.relative_name:
                reasons.append("Missing Relation Name")
            if not r.house_no:
                reasons.append("Missing House No")
            if r.age is None:
                reasons.append(f"Missing or non-numeric Age ({r.raw_age_text!r})" if r.raw_age_text else "Missing Age")
            if r.gender is None:
                reasons.append(f"Unknown Gender ({r.raw_gender_text!r})" if r.raw_gender_text else "Missing Gender")

            if r.labels_found:
                missing_lbls = [k for k, found in r.labels_found.items() if not found]
                if missing_lbls:
                    reasons.append(f"Label(s) not found: {', '.join(missing_lbls)}")

            # 2. EPIC format (flag non-standard formats without modifying)
            if r.voter_id:
                epic_ok, _, epic_reason = self.epic_validator.validate_epic(r.voter_id)
                if not epic_ok and epic_reason:
                    reasons.append(epic_reason)

            # 3. Duplicate EPIC across roll
            if r.voter_id and epic_counts.get(r.voter_id, 0) > 1:
                reasons.append(f"Duplicate Voter ID ({epic_counts[r.voter_id]}x)")

            # 4. Age bounds 18..120
            if r.age is not None and not (18 <= r.age <= 120):
                reasons.append(f"Age out of range 18..120 ({r.age})")

            # 5. Serial sequence continuity / uniqueness
            if r.serial_number is not None:
                if serial_counts.get(r.serial_number, 0) > 1:
                    reasons.append(f"Duplicate Serial No ({serial_counts[r.serial_number]}x)")
                if prev_serial is not None and r.serial_number != prev_serial + 1:
                    reasons.append(f"Serial sequence break (prev={prev_serial}, got={r.serial_number})")
                elif prev_serial is None and r.serial_number != 1:
                    reasons.append(f"First serial is {r.serial_number}, expected 1")
                prev_serial = r.serial_number

            # 6. Digits / stray symbols in Name or Relation Name
            name_bad = self._has_digits_or_stray_symbols(r.name)
            if name_bad:
                reasons.append(f"Name {name_bad}")
            rel_bad = self._has_digits_or_stray_symbols(r.relative_name)
            if rel_bad:
                reasons.append(f"Relation Name {rel_bad}")

            # 7. Low OCR confidence
            conf_thresh = 72.0 if r.stamp_detected else self.min_ocr_confidence
            if r.ocr_confidence < conf_thresh:
                reasons.append(f"Low OCR confidence ({r.ocr_confidence:.1f}%)")

            # 8. Enlarged-crop OCR mismatch
            if r.serial_mismatch:
                reasons.append("Enlarged crop OCR mismatch on Serial No")
            if r.epic_mismatch:
                reasons.append("Enlarged crop OCR mismatch on Voter ID")
            if r.enlarged_crop_diff:
                reasons.append("Enlarged crop OCR text mismatch")

            # Deduplicate reasons preserving order
            dedup_reasons: List[str] = []
            for item in reasons:
                if item not in dedup_reasons:
                    dedup_reasons.append(item)
            r.review_reasons = dedup_reasons

            # Keep Status=DELETED on deleted rows even if flagged; otherwise REVIEW when flagged, OK when clean
            if r.status != ElectorStatus.DELETED:
                r.status = ElectorStatus.REVIEW if dedup_reasons else ElectorStatus.OK

        return records

    def run_checkpoint_a_card(self, record: VoterRecord) -> Tuple[bool, List[str]]:
        """Legacy helper: check mandatory fields on a single record."""
        missing = []
        if record.serial_number is None or record.serial_number <= 0:
            missing.append("serial_number")
        if not record.voter_id or len(record.voter_id) < 8:
            missing.append("voter_id")
        if not record.name or len(record.name) < 2:
            missing.append("name")
        if record.gender is None:
            missing.append("gender")
        return len(missing) == 0, missing

    def reconcile(
        self,
        records: List[VoterRecord],
        page_card_counts: Dict[int, int],
        total_cards_detected: int,
        page_logs: List[PageClassificationLog],
        summary_counts: Optional[SummaryCounts] = None,
        supplement_logs: Optional[List[SupplementLogEntry]] = None,
        errors: Optional[List[ExtractionError]] = None,
    ) -> ValidationReport:
        """
        Execute all reconciliation invariants:
        1. Unclassified pages == 0
        2. Cards detected == rows written, page by page
        3. Serial numbers run from 1..N with no gaps or repeats
        4. Male, Female, Third Gender, and Total counts match Summary page (after additions & deletions)
        """
        errors = errors or []
        supplement_logs = supplement_logs or []
        checkpoints: List[CheckpointResult] = []
        involved_pages: Set[int] = set()

        # Check 0: Page classification
        unknown_pages = [p.page_no for p in page_logs if p.page_type == PageType.UNKNOWN]
        if unknown_pages:
            involved_pages.update(unknown_pages)
        checkpoints.append(
            CheckpointResult(
                checkpoint_name="Page Classification",
                passed=len(unknown_pages) == 0,
                details="All pages classified cleanly." if not unknown_pages else f"Unclassified pages: {unknown_pages}",
                pages_involved=unknown_pages,
            )
        )

        # Check 1: Page-by-page card count == rows written
        rows_per_page = Counter(r.page_no for r in records)
        page_mismatches: List[str] = []
        mismatch_pages: List[int] = []
        for pno, detected in sorted(page_card_counts.items()):
            written = rows_per_page.get(pno, 0)
            if written != detected:
                page_mismatches.append(f"p{pno}: detected={detected} vs written={written}")
                mismatch_pages.append(pno)
        closure_ok = (len(records) == total_cards_detected) and len(page_mismatches) == 0
        involved_pages.update(mismatch_pages)
        checkpoints.append(
            CheckpointResult(
                checkpoint_name="Page-by-Page Card Closure",
                passed=closure_ok,
                details=(
                    f"Matched on all {len(page_card_counts)} voter pages ({len(records)} rows == {total_cards_detected} cards)."
                    if closure_ok
                    else f"Card/row mismatch: {'; '.join(page_mismatches)}"
                ),
                pages_involved=mismatch_pages,
            )
        )

        # Check 2: Serial continuity 1..N with no gaps or repeats
        serials = [r.serial_number for r in records if r.serial_number is not None]
        missing_serial_pages: Set[int] = {r.page_no for r in records if r.serial_number is None}
        serial_counts = Counter(serials)
        dup_serials = sorted([s for s, c in serial_counts.items() if c > 1])
        for r in records:
            if r.serial_number in dup_serials:
                missing_serial_pages.add(r.page_no)

        gaps: List[int] = []
        out_of_range: List[int] = []
        if serials:
            expected_end = len(records)
            actual_set = set(serials)
            gaps = sorted(set(range(1, expected_end + 1)) - actual_set)
            out_of_range = sorted([s for s in actual_set if s < 1 or s > expected_end])
            for r in records:
                if r.serial_number in out_of_range:
                    missing_serial_pages.add(r.page_no)
            for g in gaps:
                for r in records:
                    if r.serial_number in (g - 1, g + 1) and r.serial_number <= expected_end:
                        missing_serial_pages.add(r.page_no)

        serial_ok = (
            len(missing_serial_pages) == 0
            and len(dup_serials) == 0
            and len(gaps) == 0
            and len(out_of_range) == 0
            and len(serials) == len(records)
        )
        involved_pages.update(missing_serial_pages)
        serial_details = "Serials 1..{} continuous with no gaps or duplicates.".format(len(records))
        if not serial_ok:
            parts = []
            if gaps:
                parts.append(f"missing={gaps[:15]}")
            if out_of_range:
                parts.append(f"out_of_range={out_of_range[:15]}")
            if dup_serials:
                parts.append(f"duplicates={dup_serials[:15]}")
            if len(serials) != len(records):
                parts.append(f"unreadable_serial_rows={len(records) - len(serials)}")
            serial_details = "; ".join(parts)
        checkpoints.append(
            CheckpointResult(
                checkpoint_name="Serial Sequence 1..N",
                passed=serial_ok,
                details=serial_details,
                pages_involved=sorted(missing_serial_pages),
            )
        )

        # Compute extracted counts
        non_deleted = [r for r in records if r.status != ElectorStatus.DELETED]
        deleted_rows = [r for r in records if r.status == ElectorStatus.DELETED]
        mother_rows = [r for r in records if r.record_type == RecordType.MOTHER_ROLL]
        addition_rows = [r for r in records if r.record_type == RecordType.SUPPLEMENT_ADDITION]

        net_male = sum(1 for r in non_deleted if r.gender == GenderEnum.MALE)
        net_female = sum(1 for r in non_deleted if r.gender == GenderEnum.FEMALE)
        net_third = sum(1 for r in non_deleted if r.gender == GenderEnum.THIRD_GENDER)
        net_total = len(non_deleted)

        del_count = len(deleted_rows)
        add_count = len(addition_rows)
        mother_count = len(mother_rows)
        mod_count = sum(1 for r in records if r.has_hash_marker)
        flagged_count = sum(1 for r in records if r.is_flagged)

        extracted_totals = {
            "total_cards": len(records),
            "mother_total": mother_count,
            "additions": add_count,
            "deletions": del_count,
            "modifications": mod_count,
            "net_male": net_male,
            "net_female": net_female,
            "net_third_gender": net_third,
            "net_total": net_total,
            "flagged_for_review": flagged_count,
        }

        # Check 3: Summary page reconciliation
        match_results: Dict[str, bool] = {}
        summary_ok = False
        summary_details = "No SUMMARY page found or parsed."
        summary_pages = [p.page_no for p in page_logs if p.page_type == PageType.SUMMARY]

        gt = GroundTruthSummary()
        if summary_counts is not None and not summary_counts.parse_warnings:
            gt = GroundTruthSummary(
                starting_serial=1,
                ending_serial=max(serials) if serials else len(records),
                total_electors=summary_counts.net_total or 0,
                male=summary_counts.net_male or 0,
                female=summary_counts.net_female or 0,
                third_gender=summary_counts.net_third or 0,
                additions=summary_counts.additions_total or 0,
                deletions=summary_counts.deletions_total or 0,
                modifications=summary_counts.modifications or 0,
            )
            match_results = {
                "net_male": net_male == gt.male,
                "net_female": net_female == gt.female,
                "net_third_gender": net_third == gt.third_gender,
                "net_total": net_total == gt.total_electors,
                "mother_total": mother_count == (summary_counts.mother_total or 0),
                "additions": add_count == gt.additions,
                "deletions": del_count == gt.deletions,
            }
            summary_ok = all(match_results.values())
            if summary_ok:
                summary_details = (
                    f"Exact match with Summary page: Net={net_total} (M={net_male}, F={net_female}, TG={net_third}), "
                    f"Mother={mother_count}, Additions={add_count}, Deletions={del_count}."
                )
            else:
                bad_keys = [k for k, ok in match_results.items() if not ok]
                summary_details = f"Summary count mismatch on: {', '.join(bad_keys)}"
                # Pages with unresolved gender/status/review are involved
                for r in records:
                    if r.gender is None or r.is_flagged or r.status == ElectorStatus.DELETED:
                        involved_pages.add(r.page_no)
                involved_pages.update(summary_pages)
        else:
            if summary_counts and summary_counts.parse_warnings:
                summary_details = "; ".join(summary_counts.parse_warnings)
            involved_pages.update(summary_pages)

        checkpoints.append(
            CheckpointResult(
                checkpoint_name="Summary Page Reconciliation",
                passed=summary_ok,
                details=summary_details,
                pages_involved=sorted(involved_pages) if not summary_ok else [],
                metrics=extracted_totals,
            )
        )

        # Check 4: Zero flagged rows check? Wait: flagged rows can still reconcile if gender/serial were read,
        # OR should REVIEW rows keep verification status honest? Look at the prompt's exact Reconciliation list:
        # - Cards detected equals rows written, page by page.
        # - Serial numbers run from 1 to the last one with no gaps or repeats.
        # - Male, female, third gender and total counts match the roll's summary page, after allowing for additions and deletions.
        # If any check fails, mark the workbook NOT VERIFIED in Summary and list the pages involved.
        all_passed = all(cp.passed for cp in checkpoints)
        verification_status = "VERIFIED" if all_passed else "NOT VERIFIED"

        return ValidationReport(
            is_valid=all_passed,
            verification_status=verification_status,
            summary_counts=summary_counts,
            expected_totals=gt,
            extracted_totals=extracted_totals,
            match_results=match_results,
            closure_assertion_passed=closure_ok,
            total_cards_detected=total_cards_detected,
            valid_records_count=len(records),
            flagged_count=flagged_count,
            deleted_count=del_count,
            errors_count=len(errors),
            pages_involved=sorted(involved_pages),
            checkpoints=checkpoints,
            page_logs=page_logs,
            supplement_logs=supplement_logs,
        )
