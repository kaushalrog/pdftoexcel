"""Correction & Feedback Store with strict PDF-level 70/15/15 Train/Val/Test Split (Milestone 6-7)."""

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.db.sqlite_store import SQLiteStore


class CorrectionStore:
    """
    Persists approved corrections and rejection/unreadable feedback alongside line/card crops,
    both engine predictions, original prediction, language, script, reviewer, and source PDF.
    Guarantees zero data leakage between train/val/test by splitting strictly by PDF SHA-256.
    """

    def __init__(self, store: SQLiteStore, feedback_dir: Optional[Path] = None):
        self.store = store
        self.feedback_dir = Path(feedback_dir or (self.store.db_path.parent.parent / "review_feedback"))
        self.feedback_dir.mkdir(parents=True, exist_ok=True)
        self.crops_dir = self.feedback_dir / "crops"
        self.crops_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.feedback_dir / "corrections.jsonl"

    @staticmethod
    def assign_pdf_split(pdf_sha256: str, locked_test_hashes: Optional[set] = None) -> str:
        """
        Deterministically assign all samples from a PDF to 'test' (15%), 'val' (15%), or 'train' (70%).
        Locked hand-checked test PDFs are ALWAYS kept strictly out of training ('test').
        """
        if locked_test_hashes and pdf_sha256 in locked_test_hashes:
            return "test"
        bucket = int(hashlib.sha256(pdf_sha256.encode("utf-8")).hexdigest()[:8], 16) % 100
        if bucket < 15:
            return "test"
        if bucket < 30:
            return "val"
        return "train"

    def save_feedback(
        self,
        source_pdf: str,
        pdf_sha256: str,
        page_no: int,
        card_index: int,
        field_name: str,
        decision: str,
        original_pred: str,
        corrected_value: str,
        engine1_pred: str = "",
        engine2_pred: str = "",
        crop_src_path: Optional[Path] = None,
        language: str = "eng",
        script: str = "Latin",
        reviewer: str = "reviewer",
        locked_test_hashes: Optional[set] = None,
    ) -> Dict[str, Any]:
        split = self.assign_pdf_split(pdf_sha256, locked_test_hashes=locked_test_hashes)
        now = datetime.now(timezone.utc).isoformat()

        saved_crop_path = ""
        if crop_src_path and Path(crop_src_path).exists():
            dest_dir = self.crops_dir / (pdf_sha256[:12] or "unknown_pdf")
            dest_dir.mkdir(parents=True, exist_ok=True)
            safe_field = "".join(c if c.isalnum() else "_" for c in field_name)
            dest = dest_dir / f"p{page_no:03d}_c{card_index:02d}_{safe_field}{Path(crop_src_path).suffix or '.png'}"
            if Path(crop_src_path).resolve() != dest.resolve():
                shutil.copy2(str(crop_src_path), str(dest))
            saved_crop_path = str(dest)

        with self.store._lock, self.store._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO corrections_feedback (
                    source_pdf, pdf_sha256, split, page_no, card_index, field_name,
                    crop_path, engine1_pred, engine2_pred, original_pred, corrected_value,
                    decision, language, script, reviewer, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_pdf, pdf_sha256, split, int(page_no), int(card_index), field_name,
                    saved_crop_path, engine1_pred, engine2_pred, original_pred, corrected_value,
                    decision, language, script, reviewer, now,
                ),
            )
            row_id = cur.lastrowid

        record = {
            "id": row_id,
            "source_pdf": source_pdf,
            "pdf_sha256": pdf_sha256,
            "split": split,
            "page_no": int(page_no),
            "card_index": int(card_index),
            "field_name": field_name,
            "crop_path": saved_crop_path,
            "engine1_pred": engine1_pred,
            "engine2_pred": engine2_pred,
            "original_pred": original_pred,
            "corrected_value": corrected_value,
            "decision": decision,
            "language": language,
            "script": script,
            "reviewer": reviewer,
            "created_at": now,
        }
        with open(self.jsonl_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def list_samples(self, split: Optional[str] = None, approved_only: bool = True) -> List[Dict[str, Any]]:
        with self.store._lock, self.store._connect() as conn:
            clauses = []
            params: List[Any] = []
            if split:
                clauses.append("split = ?")
                params.append(split)
            if approved_only:
                clauses.append("decision IN ('APPROVE', 'EDIT_APPROVE')")
            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(f"SELECT * FROM corrections_feedback {where} ORDER BY id ASC", params).fetchall()
            return [dict(r) for r in rows]
