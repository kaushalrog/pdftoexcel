"""Data structures for the Reverse Cross-Verification Agent (Steps 1-5)."""

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ProblemCategory(str, Enum):
    PAGE_FAILED_OR_SKIPPED = "Page failed or skipped"
    TOO_FEW_CARDS = "Too few cards on a page"
    SERIAL_MISSING = "Serial number missing"
    CELL_BLANK_OR_INVALID = "Cell blank or invalid"
    COUNTS_DIFFER_FROM_SUMMARY = "Counts differ from summary"
    EXCEL_ROW_SUSPECT = "Excel row may be wrong"


class AgentWorkItem(BaseModel):
    item_id: str
    category: ProblemCategory
    priority: int = 3  # 1=page problem, 2=missing row/serial, 3=cell problem, 4=count mismatch
    page_no: Optional[int] = None
    card_index: Optional[int] = None
    excel_row: Optional[int] = None
    serial_no: Optional[str] = None
    column_name: Optional[str] = None
    current_value: str = ""
    cause: str = ""
    existing_readings: str = ""
    crop_image_path: Optional[str] = None
    resolved: bool = False
    attempts_used: int = 0
    action_taken: str = ""


class CellChangeRecord(BaseModel):
    item_id: str
    page_no: Optional[int] = None
    card_index: Optional[int] = None
    excel_row: Optional[int] = None
    serial_no: str = ""
    column_name: str
    old_value: str = ""
    new_value: str = ""
    method: str = ""
    attempt_no: int = 0
    agreement_reads: str = ""
    card_crop_path: Optional[str] = None
    status: str = "UPDATED"  # UPDATED / KEPT_HUMAN / SENT_TO_HUMAN


class HumanQueueEntry(BaseModel):
    item_id: str
    page_no: Optional[int] = None
    card_index: Optional[int] = None
    excel_row: Optional[int] = None
    serial_no: str = ""
    column_name: str
    excel_value: str = ""
    attempts_made: int = 0
    all_readings: str = ""
    reason: str = ""
    card_crop_path: Optional[str] = None


class PageRecoveryRecord(BaseModel):
    page_no: int
    issue: str
    action: str
    cards_before: int = 0
    cards_after: int = 0
    recovered_serials: List[int] = Field(default_factory=list)
    note: str = ""


class WorkListReport(BaseModel):
    pdf_path: str
    voters_xlsx_path: str
    report_xlsx_path: Optional[str] = None
    total_pdf_pages: int = 0
    active_excel_rows: int = 0
    deleted_rows: int = 0
    non_father_rows: int = 0
    blank_non_father_cells: int = 0
    yellow_flagged_cells: int = 0
    missing_serials: List[int] = Field(default_factory=list)
    duplicate_serials: List[int] = Field(default_factory=list)
    out_of_range_serials: List[int] = Field(default_factory=list)
    duplicate_epics: List[str] = Field(default_factory=list)
    pages_with_problems: List[int] = Field(default_factory=list)
    category_counts: Dict[str, int] = Field(default_factory=dict)
    items: List[AgentWorkItem] = Field(default_factory=list)
