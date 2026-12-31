"""Review Service: Apply Edit, Approve, Reject, and Mark Unreadable cleanly across SQLite & Excel (Milestone 6)."""

from pathlib import Path
from typing import Any, Dict, Optional
import openpyxl
from openpyxl.styles import PatternFill

from src.db.sqlite_store import SQLiteStore
from src.feedback.correction_store import CorrectionStore
from src.validation.lifecycle import VOTER_COLUMNS, field_passes_rule

_CLEAR_FILL = PatternFill(fill_type=None)
_YELLOW_FILL = PatternFill(start_color="FFF59D", end_color="FFF59D", fill_type="solid")


class ReviewService:
    """Handles reviewer decisions and persists updates atomically to SQLite, voters Excel, and CorrectionStore."""

    def __init__(self, store: SQLiteStore, correction_store: Optional[CorrectionStore] = None):
        self.store = store
        self.correction_store = correction_store or CorrectionStore(store=self.store)

    def apply_cell_decision(
        self,
        job_id: str,
        voter_uid: str,
        field_name: str,
        decision: str,  # EDIT_APPROVE | APPROVE | REJECT | UNREADABLE
        new_value: Optional[str] = None,
        reviewer: str = "reviewer",
        note: str = "",
        voters_xlsx_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        if field_name not in VOTER_COLUMNS:
            raise ValueError(f"Unsupported column: {field_name}")
        decision_u = decision.upper()
        if decision_u not in ("EDIT_APPROVE", "APPROVE", "REJECT", "UNREADABLE"):
            raise ValueError(f"Unsupported review decision: {decision}")

        job = self.store.get_job(job_id)
        if not job:
            raise KeyError(f"Job not found: {job_id}")

        voters = self.store.get_voters(job_id)
        target = next((v for v in voters if v["voter_uid"] == voter_uid), None)
        if not target:
            raise KeyError(f"Voter not found: {voter_uid}")

        col_attr = {
            "Serial No": "serial_no",
            "Voter ID": "voter_id",
            "Name": "name",
            "Father Name": "father_name",
            "House No": "house_no",
            "Age": "age",
            "Gender": "gender",
        }[field_name]
        orig_val = str(target.get(col_attr) if target.get(col_attr) is not None else "")

        if decision_u == "APPROVE":
            final_val = orig_val if new_value is None else str(new_value)
            ok, err = field_passes_rule(field_name, final_val, allow_not_applicable=(field_name == "Father Name" and target.get("relation_type", "Father") != "Father"))
            if not ok:
                raise ValueError(f"Cannot approve invalid value for {field_name}: {err}")
            new_status = "HUMAN_CORRECTED" if final_val != orig_val else "VERIFIED"
        elif decision_u == "EDIT_APPROVE":
            final_val = "" if new_value is None else str(new_value).strip()
            ok, err = field_passes_rule(field_name, final_val, allow_not_applicable=(field_name == "Father Name" and target.get("relation_type", "Father") != "Father"))
            if not ok:
                raise ValueError(f"Cannot save invalid edited value for {field_name}: {err}")
            new_status = "HUMAN_CORRECTED"
        elif decision_u == "REJECT":
            final_val = orig_val
            new_status = "NEEDS_REVIEW"  # Rejected values MUST remain unresolved!
        else:  # UNREADABLE
            final_val = ""
            new_status = "MISSING"  # Unreadable values MUST remain unresolved!

        self.store.update_voter_cell(
            job_id=job_id,
            voter_uid=voter_uid,
            field_name=field_name,
            new_value=final_val,
            new_status=new_status,
            actor=reviewer,
            action=decision_u,
            note=note,
        )

        # Update Excel workbook immediately & verify written cell
        xl_updated = False
        xl_path = Path(voters_xlsx_path) if voters_xlsx_path else None
        if xl_path is None and job.get("output_dir"):
            odir = Path(job["output_dir"])
            if (odir / "voters.xlsx").exists():
                xl_path = odir / "voters.xlsx"
            else:
                matches = sorted(odir.glob("*_voters.xlsx"))
                xl_path = matches[0] if matches else None
        if xl_path and xl_path.exists():
            wb = openpyxl.load_workbook(str(xl_path))
            ws = wb["Voters"]
            # Locate exact row matching voter order or serial/epic
            row_idx = next((idx + 2 for idx, v in enumerate(voters) if v["voter_uid"] == voter_uid), None)
            if row_idx is not None and row_idx <= ws.max_row:
                col_idx = VOTER_COLUMNS.index(field_name) + 1
                cell = ws.cell(row_idx, col_idx)
                if field_name in ("Serial No", "Age") and final_val.isdigit():
                    cell.value = int(final_val)
                else:
                    cell.value = final_val if final_val != "" else (None if field_name in ("Serial No", "Age") else "")
                if field_name in ("Voter ID", "House No"):
                    cell.number_format = "@"
                cell.fill = _YELLOW_FILL if new_status in ("NEEDS_REVIEW", "MISSING", "INVALID") else _CLEAR_FILL
                wb.save(str(xl_path))
                wb.close()
                # Round-trip confirm saved cell
                check_wb = openpyxl.load_workbook(str(xl_path))
                saved_v = check_wb["Voters"].cell(row_idx, col_idx).value
                check_wb.close()
                if str(saved_v if saved_v is not None else "") != str(final_val):
                    raise RuntimeError("Excel save round-trip check failed!")
                xl_updated = True
            else:
                wb.close()

        # Save structured training/feedback sample for learning loop
        ev = (target.get("field_evidence") or {}).get(field_name, {})
        alts = ev.get("alternatives") or []
        e1_pred = ev.get("engine1_pred") or (str(alts[0]) if len(alts) > 0 else orig_val)
        e2_pred = ev.get("engine2_pred") or (str(alts[1]) if len(alts) > 1 else "")
        fb = self.correction_store.save_feedback(
            source_pdf=job["filename"],
            pdf_sha256=job["file_sha256"],
            page_no=target["page_no"],
            card_index=target["card_index"],
            field_name=field_name,
            decision=decision_u,
            original_pred=orig_val,
            corrected_value=final_val,
            engine1_pred=e1_pred,
            engine2_pred=e2_pred,
            crop_src_path=Path(target["crop_image_path"]) if target.get("crop_image_path") else None,
            reviewer=reviewer,
        )
        return {
            "job_id": job_id,
            "voter_uid": voter_uid,
            "field_name": field_name,
            "decision": decision_u,
            "new_status": new_status,
            "new_value": final_val,
            "excel_updated": xl_updated,
            "feedback_id": fb["id"],
            "split": fb["split"],
        }
