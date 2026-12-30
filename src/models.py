"""Pydantic data models and enums for the Electoral Roll extraction pipeline."""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class GenderEnum(str, Enum):
    MALE = "Male"
    FEMALE = "Female"
    THIRD_GENDER = "Third Gender"


class RelationshipEnum(str, Enum):
    FATHER = "Father"
    HUSBAND = "Husband"
    MOTHER = "Mother"
    OTHER = "Other"


class ElectorStatus(str, Enum):
    OK = "OK"
    REVIEW = "REVIEW"
    DELETED = "DELETED"
    # Legacy aliases kept for backward-compatibility with existing unit test imports if needed
    ACTIVE = "OK"
    MODIFIED = "OK"
    ADDED = "OK"
    UNKNOWN = "REVIEW"


class RecordType(str, Enum):
    MOTHER_ROLL = "MOTHER_ROLL"
    SUPPLEMENT_ADDITION = "SUPPLEMENT_ADDITION"
    SUPPLEMENT_DELETION = "SUPPLEMENT_DELETION"
    SUPPLEMENT_CORRECTION = "SUPPLEMENT_CORRECTION"


class PageType(str, Enum):
    COVER = "COVER"
    MAPS_PHOTOS = "MAPS_PHOTOS"
    VOTER_GRID = "VOTER_GRID"
    ADDITIONS = "ADDITIONS"
    DELETIONS = "DELETIONS"
    CORRECTIONS = "CORRECTIONS"
    SUMMARY = "SUMMARY"
    UNKNOWN = "UNKNOWN"


class PageClassificationLog(BaseModel):
    page_no: int
    page_type: PageType
    evidence: str = ""
    card_count: int = 0
    skew_angle: float = 0.0
    render_dpi: int = 300
    image_size: str = ""
    error: str = ""


class CardBoundingBox(BaseModel):
    x: int
    y: int
    w: int
    h: int
    row_idx: int
    col_idx: int
    page_num: int
    card_id: str


class VoterRecord(BaseModel):
    serial_number: Optional[int] = None
    raw_serial_text: str = ""
    has_hash_marker: bool = False
    voter_id: str = ""
    name: str = ""
    father_name: str = ""
    house_no: str = ""
    age: Optional[int] = None
    raw_age_text: str = ""
    gender: Optional[GenderEnum] = None
    raw_gender_text: str = ""
    relationship_type: Optional[RelationshipEnum] = None
    relative_name: str = ""
    status: ElectorStatus = ElectorStatus.OK
    review_reasons: List[str] = Field(default_factory=list)
    page_no: int = 0
    card_index: int = 0
    card_id: str = ""
    record_type: RecordType = RecordType.MOTHER_ROLL
    deletion_reason_code: Optional[str] = None
    deletion_reason_desc: Optional[str] = None
    ocr_confidence: float = 0.0
    labels_found: Dict[str, bool] = Field(default_factory=dict)
    serial_mismatch: bool = False
    epic_mismatch: bool = False
    enlarged_crop_diff: bool = False
    stamp_detected: bool = False
    crop_image_path: Optional[str] = None
    # Legacy optional metadata fields
    photo_status: str = "Available"
    section_no: Optional[int] = None
    section_name: str = ""
    assembly_constituency: str = ""
    part_no: str = ""
    extraction_tier: str = "300 DPI"
    extraction_notes: str = ""

    @property
    def review_reason_text(self) -> str:
        return "; ".join(self.review_reasons)

    @property
    def is_flagged(self) -> bool:
        return self.status == ElectorStatus.REVIEW or len(self.review_reasons) > 0


class SupplementLogEntry(BaseModel):
    serial_number: Optional[int] = None
    voter_id: str = ""
    action: str  # "ADDITION", "DELETION", "CORRECTION", "INLINE_MODIFICATION", "INLINE_DELETION"
    page_no: int = 0
    card_index: int = 0
    original_values: Dict[str, Any] = Field(default_factory=dict)
    new_values: Dict[str, Any] = Field(default_factory=dict)
    note: str = ""


class ExtractionError(BaseModel):
    card_id: str
    page_no: int
    row_idx: int
    col_idx: int
    raw_ocr_text: str = ""
    error_reason: str = ""
    attempted_tiers: List[str] = Field(default_factory=list)
    suggested_action: str = "Manual review required"


class SummaryCounts(BaseModel):
    mother_male: Optional[int] = None
    mother_female: Optional[int] = None
    mother_third: Optional[int] = None
    mother_total: Optional[int] = None
    additions_male: Optional[int] = None
    additions_female: Optional[int] = None
    additions_third: Optional[int] = None
    additions_total: Optional[int] = None
    deletions_male: Optional[int] = None
    deletions_female: Optional[int] = None
    deletions_third: Optional[int] = None
    deletions_total: Optional[int] = None
    gender_diff_male: Optional[int] = None
    gender_diff_female: Optional[int] = None
    gender_diff_third: Optional[int] = None
    gender_diff_total: Optional[int] = None
    net_male: Optional[int] = None
    net_female: Optional[int] = None
    net_third: Optional[int] = None
    net_total: Optional[int] = None
    modifications: Optional[int] = None
    parse_warnings: List[str] = Field(default_factory=list)


class GroundTruthSummary(BaseModel):
    starting_serial: int = 1
    ending_serial: int = 0
    total_electors: int = 0
    male: int = 0
    female: int = 0
    third_gender: int = 0
    additions: int = 0
    deletions: int = 0
    modifications: int = 0


class CheckpointResult(BaseModel):
    checkpoint_name: str
    passed: bool
    details: str
    pages_involved: List[int] = Field(default_factory=list)
    metrics: Dict[str, Any] = Field(default_factory=dict)


class DoubtfulCellLog(BaseModel):
    page_no: int
    card_index: int
    card_id: str
    serial_no: Optional[int] = None
    column_name: str
    excel_value: str = ""
    all_readings: str = ""
    reason: str = ""
    crop_image_path: Optional[str] = None


class DeletedEntryLog(BaseModel):
    page_no: int
    card_index: int
    card_id: str
    serial_no: Optional[int] = None
    voter_id: str = ""
    name: str = ""
    father_name: str = ""
    relation_type: str = ""
    relation_name: str = ""
    house_no: str = ""
    age: Optional[int] = None
    gender: str = ""
    deletion_marker: str = ""
    crop_image_path: Optional[str] = None


class NonFatherRelationLog(BaseModel):
    page_no: int
    card_index: int
    serial_no: Optional[int] = None
    voter_id: str = ""
    name: str = ""
    relation_type: str
    relation_name: str


class ReverificationLogEntry(BaseModel):
    page_no: int
    card_index: int
    card_id: str
    column_name: str
    action: str  # "FILLED", "REPLACED", "INFERRED_SERIAL"
    before_value: str = ""
    after_value: str = ""
    readings: str = ""
    note: str = ""


class ReverificationSummary(BaseModel):
    total_rows_checked: int = 0
    blank_cells_remaining: int = 0
    filled_on_reverification: int = 0
    replaced_on_reverification: int = 0
    inferred_serials: int = 0
    flagged_cells_count: int = 0
    deleted_excluded_count: int = 0
    paddle_used: bool = False


class ValidationReport(BaseModel):
    is_valid: bool = False
    verification_status: str = "NOT VERIFIED"
    detected_language: str = "eng"
    language_details: str = ""
    summary_counts: Optional[SummaryCounts] = None
    expected_totals: GroundTruthSummary = Field(default_factory=GroundTruthSummary)
    extracted_totals: Dict[str, int] = Field(default_factory=dict)
    match_results: Dict[str, bool] = Field(default_factory=dict)
    closure_assertion_passed: bool = False
    total_cards_detected: int = 0
    valid_records_count: int = 0
    flagged_count: int = 0
    deleted_count: int = 0
    errors_count: int = 0
    pages_involved: List[int] = Field(default_factory=list)
    checkpoints: List[CheckpointResult] = Field(default_factory=list)
    page_logs: List[PageClassificationLog] = Field(default_factory=list)
    supplement_logs: List[SupplementLogEntry] = Field(default_factory=list)
    doubtful_cells: List[DoubtfulCellLog] = Field(default_factory=list)
    deleted_entries: List[DeletedEntryLog] = Field(default_factory=list)
    non_father_relations: List[NonFatherRelationLog] = Field(default_factory=list)
    reverification_logs: List[ReverificationLogEntry] = Field(default_factory=list)
    reverification_summary: ReverificationSummary = Field(default_factory=ReverificationSummary)


class ProgressUpdate(BaseModel):
    stage: str
    current: int
    total: int
    percentage: float
    message: str
