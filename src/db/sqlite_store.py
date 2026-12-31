"""SQLite Persistence Layer for jobs, page-level checkpoints, layout profiles, and batch tracking."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    """Thread-safe SQLite store enabling page-level resume, SHA-256 deduplication, cancel, and profile versioning."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self):
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS batches (
                    batch_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    total_files INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    batch_id TEXT,
                    filename TEXT NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    profile_id TEXT,
                    profile_version TEXT,
                    total_pages INTEGER NOT NULL DEFAULT 0,
                    retries INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    output_dir TEXT,
                    error TEXT,
                    metadata_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_sha256 ON jobs(file_sha256);

                CREATE TABLE IF NOT EXISTS pages (
                    job_id TEXT NOT NULL,
                    page_no INTEGER NOT NULL,
                    page_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_mode TEXT NOT NULL DEFAULT 'IMAGE_OCR',
                    image_sha256 TEXT,
                    printed_page_no INTEGER,
                    rotation_deg INTEGER NOT NULL DEFAULT 0,
                    skew_angle REAL NOT NULL DEFAULT 0.0,
                    is_blank INTEGER NOT NULL DEFAULT 0,
                    is_damaged INTEGER NOT NULL DEFAULT 0,
                    is_duplicate_of INTEGER,
                    is_out_of_order INTEGER NOT NULL DEFAULT 0,
                    constituency TEXT,
                    polling_station TEXT,
                    part_no TEXT,
                    section_name TEXT,
                    card_count INTEGER NOT NULL DEFAULT 0,
                    serial_min INTEGER,
                    serial_max INTEGER,
                    evidence TEXT,
                    error TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, page_no),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS layout_profiles (
                    profile_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    fingerprint TEXT,
                    approved INTEGER NOT NULL DEFAULT 0,
                    approved_by TEXT,
                    approved_at TEXT,
                    profile_json TEXT NOT NULL,
                    sample_crops_json TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (profile_id, version)
                );

                CREATE TABLE IF NOT EXISTS voters (
                    voter_uid TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    page_no INTEGER NOT NULL,
                    card_index INTEGER NOT NULL,
                    card_id TEXT NOT NULL,
                    section_name TEXT,
                    serial_no TEXT,
                    voter_id TEXT,
                    name TEXT,
                    father_name TEXT,
                    relation_type TEXT,
                    relative_name TEXT,
                    house_no TEXT,
                    age INTEGER,
                    gender TEXT,
                    lifecycle_state TEXT NOT NULL,
                    overall_status TEXT NOT NULL,
                    field_statuses_json TEXT NOT NULL,
                    field_evidence_json TEXT NOT NULL,
                    change_history_json TEXT NOT NULL,
                    crop_image_path TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_voters_job ON voters(job_id);
                CREATE INDEX IF NOT EXISTS idx_voters_epic ON voters(job_id, voter_id);

                CREATE TABLE IF NOT EXISTS audit_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    voter_uid TEXT,
                    field_name TEXT,
                    action TEXT NOT NULL,
                    before_value TEXT,
                    after_value TEXT,
                    actor TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    role TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    role TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS corrections_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_pdf TEXT NOT NULL,
                    pdf_sha256 TEXT NOT NULL,
                    split TEXT NOT NULL,
                    page_no INTEGER NOT NULL,
                    card_index INTEGER NOT NULL,
                    field_name TEXT NOT NULL,
                    crop_path TEXT,
                    engine1_pred TEXT,
                    engine2_pred TEXT,
                    original_pred TEXT,
                    corrected_value TEXT,
                    decision TEXT NOT NULL,
                    language TEXT NOT NULL,
                    script TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_corr_split ON corrections_feedback(split, pdf_sha256);
                """
            )

    def create_batch(self, batch_id: str, total_files: int) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO batches (batch_id, status, total_files, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (batch_id, "QUEUED", int(total_files), now, now),
            )

    def update_batch_status(self, batch_id: str, status: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE batches SET status = ?, updated_at = ? WHERE batch_id = ?",
                (status, _utc_now(), batch_id),
            )

    def find_duplicate_job_by_sha256(self, file_sha256: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE file_sha256 = ? AND status IN ('COMPLETED', 'AUDITED') ORDER BY updated_at DESC LIMIT 1",
                (file_sha256,),
            ).fetchone()
            return dict(row) if row else None

    def create_job(
        self,
        job_id: str,
        filename: str,
        file_sha256: str,
        file_size: int,
        batch_id: Optional[str] = None,
        output_dir: Optional[str] = None,
        max_retries: int = 2,
    ) -> Dict[str, Any]:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, batch_id, filename, file_sha256, file_size, status,
                    retries, max_retries, cancel_requested, output_dir, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'QUEUED', 0, ?, 0, ?, ?, ?)
                """,
                (job_id, batch_id, filename, file_sha256, int(file_size), int(max_retries), output_dir, now, now),
            )
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return dict(row) if row else None

    def list_jobs(self, batch_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if batch_id:
                rows = conn.execute("SELECT * FROM jobs WHERE batch_id = ? ORDER BY created_at ASC", (batch_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _utc_now()
        if "metadata" in fields:
            fields["metadata_json"] = json.dumps(fields.pop("metadata"))
        cols = ", ".join(f"{k} = ?" for k in fields.keys())
        vals = list(fields.values()) + [job_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE job_id = ?", vals)

    def request_cancel(self, job_id: str) -> None:
        self.update_job(job_id, cancel_requested=1, status="CANCELLED")

    def is_cancel_requested(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        return bool(job and job.get("cancel_requested"))

    def can_retry_job(self, job_id: str) -> Tuple[bool, int, int]:
        job = self.get_job(job_id)
        if not job:
            return False, 0, 0
        retries = int(job.get("retries", 0))
        max_r = int(job.get("max_retries", 2))
        return retries < max_r, retries, max_r

    def increment_retry(self, job_id: str) -> bool:
        ok, retries, _ = self.can_retry_job(job_id)
        if not ok:
            return False
        self.update_job(job_id, retries=retries + 1, status="QUEUED", error=None)
        return True

    def upsert_page(self, job_id: str, page_no: int, **fields: Any) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT 1 FROM pages WHERE job_id = ? AND page_no = ?", (job_id, int(page_no))
            ).fetchone()
            if existing is None:
                defaults = {
                    "page_type": fields.get("page_type", "UNKNOWN"),
                    "status": fields.get("status", "PENDING"),
                    "source_mode": fields.get("source_mode", "IMAGE_OCR"),
                    "image_sha256": fields.get("image_sha256"),
                    "printed_page_no": fields.get("printed_page_no"),
                    "rotation_deg": int(fields.get("rotation_deg", 0)),
                    "skew_angle": float(fields.get("skew_angle", 0.0)),
                    "is_blank": int(bool(fields.get("is_blank", False))),
                    "is_damaged": int(bool(fields.get("is_damaged", False))),
                    "is_duplicate_of": fields.get("is_duplicate_of"),
                    "is_out_of_order": int(bool(fields.get("is_out_of_order", False))),
                    "constituency": fields.get("constituency"),
                    "polling_station": fields.get("polling_station"),
                    "part_no": fields.get("part_no"),
                    "section_name": fields.get("section_name"),
                    "card_count": int(fields.get("card_count", 0)),
                    "serial_min": fields.get("serial_min"),
                    "serial_max": fields.get("serial_max"),
                    "evidence": fields.get("evidence", ""),
                    "error": fields.get("error"),
                    "updated_at": now,
                }
                cols = ["job_id", "page_no"] + list(defaults.keys())
                placeholders = ", ".join(["?"] * len(cols))
                conn.execute(
                    f"INSERT INTO pages ({', '.join(cols)}) VALUES ({placeholders})",
                    [job_id, int(page_no)] + list(defaults.values()),
                )
            else:
                upd = dict(fields)
                for bkey in ("is_blank", "is_damaged", "is_out_of_order"):
                    if bkey in upd:
                        upd[bkey] = int(bool(upd[bkey]))
                upd["updated_at"] = now
                assign = ", ".join(f"{k} = ?" for k in upd.keys())
                conn.execute(
                    f"UPDATE pages SET {assign} WHERE job_id = ? AND page_no = ?",
                    list(upd.values()) + [job_id, int(page_no)],
                )

    def get_pages(self, job_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pages WHERE job_id = ? ORDER BY page_no ASC", (job_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_pending_pages(self, job_id: str) -> List[int]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT page_no FROM pages WHERE job_id = ? AND status != 'DONE' ORDER BY page_no ASC",
                (job_id,),
            ).fetchall()
            return [int(r["page_no"]) for r in rows]

    def upsert_layout_profile(
        self,
        profile_id: str,
        version: str,
        profile_dict: Dict[str, Any],
        fingerprint: str = "",
        approved: bool = False,
        approved_by: Optional[str] = None,
        sample_crops: Optional[List[str]] = None,
    ) -> None:
        now = _utc_now()
        approved_at = now if approved else None
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO layout_profiles (
                    profile_id, version, fingerprint, approved, approved_by, approved_at,
                    profile_json, sample_crops_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, version) DO UPDATE SET
                    fingerprint=excluded.fingerprint,
                    approved=excluded.approved,
                    approved_by=COALESCE(excluded.approved_by, layout_profiles.approved_by),
                    approved_at=COALESCE(excluded.approved_at, layout_profiles.approved_at),
                    profile_json=excluded.profile_json,
                    sample_crops_json=COALESCE(excluded.sample_crops_json, layout_profiles.sample_crops_json)
                """,
                (
                    profile_id,
                    version,
                    fingerprint,
                    1 if approved else 0,
                    approved_by,
                    approved_at,
                    json.dumps(profile_dict),
                    json.dumps(sample_crops or []),
                    now,
                ),
            )

    def approve_layout_profile(self, profile_id: str, version: str, approved_by: str) -> bool:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT profile_json FROM layout_profiles WHERE profile_id = ? AND version = ?",
                (profile_id, version),
            ).fetchone()
            if not row:
                return False
            data = json.loads(row["profile_json"])
            data["approved"] = True
            data["approved_by"] = approved_by
            data["approved_at"] = now
            conn.execute(
                "UPDATE layout_profiles SET approved = 1, approved_by = ?, approved_at = ?, profile_json = ? WHERE profile_id = ? AND version = ?",
                (approved_by, now, json.dumps(data), profile_id, version),
            )
            return True

    def get_layout_profile(self, profile_id: str, version: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM layout_profiles WHERE profile_id = ? AND version = ?", (profile_id, version)
            ).fetchone()
            if not row:
                return None
            out = dict(row)
            out["profile"] = json.loads(out.pop("profile_json"))
            out["sample_crops"] = json.loads(out.pop("sample_crops_json") or "[]")
            out["approved"] = bool(out["approved"])
            return out

    def get_approved_profiles(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM layout_profiles WHERE approved = 1 ORDER BY created_at ASC"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["profile"] = json.loads(d.pop("profile_json"))
                d["sample_crops"] = json.loads(d.pop("sample_crops_json") or "[]")
                d["approved"] = True
                out.append(d)
            return out

    def upsert_voters_bulk(self, job_id: str, voter_rows: List[Dict[str, Any]]) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM voters WHERE job_id = ?", (job_id,))
            for r in voter_rows:
                conn.execute(
                    """
                    INSERT INTO voters (
                        voter_uid, job_id, page_no, card_index, card_id, section_name,
                        serial_no, voter_id, name, father_name, relation_type, relative_name,
                        house_no, age, gender, lifecycle_state, overall_status,
                        field_statuses_json, field_evidence_json, change_history_json,
                        crop_image_path, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["voter_uid"], job_id, int(r["page_no"]), int(r["card_index"]), r["card_id"],
                        r.get("section_name", ""), r.get("serial_no", ""), r.get("voter_id", ""),
                        r.get("name", ""), r.get("father_name", ""), r.get("relation_type", ""),
                        r.get("relative_name", ""), r.get("house_no", ""), r.get("age"),
                        r.get("gender", ""), r["lifecycle_state"], r["overall_status"],
                        json.dumps(r.get("field_statuses", {}), ensure_ascii=False),
                        json.dumps(r.get("field_evidence", {}), ensure_ascii=False),
                        json.dumps(r.get("change_history", []), ensure_ascii=False),
                        r.get("crop_image_path", ""), now,
                    ),
                )

    def get_voters(self, job_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM voters WHERE job_id = ? ORDER BY CAST(NULLIF(serial_no,'') AS INTEGER) ASC, page_no ASC, card_index ASC",
                (job_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["field_statuses"] = json.loads(d.pop("field_statuses_json") or "{}")
                d["field_evidence"] = json.loads(d.pop("field_evidence_json") or "{}")
                d["change_history"] = json.loads(d.pop("change_history_json") or "[]")
                out.append(d)
            return out

    def update_voter_cell(
        self,
        job_id: str,
        voter_uid: str,
        field_name: str,
        new_value: Any,
        new_status: str,
        actor: str,
        action: str = "HUMAN_EDIT",
        note: str = "",
    ) -> bool:
        col_map = {
            "Serial No": "serial_no",
            "Voter ID": "voter_id",
            "Name": "name",
            "Father Name": "father_name",
            "House No": "house_no",
            "Age": "age",
            "Gender": "gender",
        }
        db_col = col_map.get(field_name)
        if not db_col:
            return False
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM voters WHERE job_id = ? AND voter_uid = ?", (job_id, voter_uid)
            ).fetchone()
            if not row:
                return False
            old_val = str(row[db_col] if row[db_col] is not None else "")
            f_statuses = json.loads(row["field_statuses_json"] or "{}")
            f_statuses[field_name] = new_status
            bad = any(s in ("NEEDS_REVIEW", "MISSING", "INVALID") for s in f_statuses.values())
            overall = "NEEDS_REVIEW" if bad else "VERIFIED"
            db_val = int(new_value) if (field_name == "Age" and str(new_value).isdigit()) else (None if (field_name == "Age" and str(new_value) == "") else str(new_value))
            conn.execute(
                f"UPDATE voters SET {db_col} = ?, field_statuses_json = ?, overall_status = ?, updated_at = ? WHERE job_id = ? AND voter_uid = ?",
                (db_val, json.dumps(f_statuses, ensure_ascii=False), overall, now, job_id, voter_uid),
            )
            conn.execute(
                """
                INSERT INTO audit_history (job_id, voter_uid, field_name, action, before_value, after_value, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, voter_uid, field_name, action, old_val, str(new_value), actor, note, now),
            )
            return True

    def log_audit_event(
        self,
        job_id: str,
        action: str,
        actor: str,
        voter_uid: Optional[str] = None,
        field_name: Optional[str] = None,
        before_value: str = "",
        after_value: str = "",
        note: str = "",
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_history (job_id, voter_uid, field_name, action, before_value, after_value, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, voter_uid, field_name, action, before_value, after_value, actor, note, _utc_now()),
            )

    def get_audit_history(self, job_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_history WHERE job_id = ? ORDER BY id ASC", (job_id,)
            ).fetchall()
            return [dict(r) for r in rows]
