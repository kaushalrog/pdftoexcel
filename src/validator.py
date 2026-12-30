"""Validator: Consolidates per-row validation and full-roll reconciliation."""

from typing import Dict, List, Optional
from src.cross_verifier import CrossVerifier
from src.models import (
    ExtractionError,
    PageClassificationLog,
    SummaryCounts,
    SupplementLogEntry,
    ValidationReport,
    VoterRecord,
)


class PipelineValidator:
    """Runs validation flags and reconciliation checks."""

    def __init__(self):
        self.verifier = CrossVerifier()

    def validate_records(self, records: List[VoterRecord]) -> List[VoterRecord]:
        return self.verifier.validate_and_flag_records(records)

    def validate_dataset(
        self,
        records: List[VoterRecord],
        errors: List[ExtractionError],
        page_card_counts: Dict[int, int],
        total_cards_detected: int,
        page_logs: Optional[List[PageClassificationLog]] = None,
        summary_counts: Optional[SummaryCounts] = None,
        supplement_logs: Optional[List[SupplementLogEntry]] = None,
    ) -> ValidationReport:
        self.verifier.validate_and_flag_records(records)
        return self.verifier.reconcile(
            records=records,
            page_card_counts=page_card_counts,
            total_cards_detected=total_cards_detected,
            page_logs=page_logs or [],
            summary_counts=summary_counts,
            supplement_logs=supplement_logs or [],
            errors=errors,
        )
