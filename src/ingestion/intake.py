"""Batch Intake Manager: SHA-256 deduplication, page-by-page resumable SQLite audit, cancel, and bounded retries."""

import hashlib
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
import pymupdf

from src.db.sqlite_store import SQLiteStore
from src.ingestion.page_auditor import PageAuditor
from src.pdf_processor import PDFProcessor
from src.profiles.profile_manager import LayoutProfileManager

logger = logging.getLogger("electoral_roll.intake")


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class BatchIntakeManager:
    """Handles single/batch PDF registration, SHA-256 dedupe, layout gating, resumable page audits, cancel, and retry."""

    def __init__(
        self,
        store: SQLiteStore,
        profile_manager: Optional[LayoutProfileManager] = None,
        page_auditor: Optional[PageAuditor] = None,
        workspace_dir: Optional[Path] = None,
    ):
        self.store = store
        self.profile_manager = profile_manager or LayoutProfileManager(store=self.store)
        self.page_auditor = page_auditor or PageAuditor()
        self.workspace_dir = Path(workspace_dir or (self.store.db_path.parent / "intake_samples"))

    def register_pdfs(
        self,
        pdf_paths: List[Path],
        deduplicate: bool = True,
        max_retries: int = 2,
    ) -> Dict[str, Any]:
        batch_id = uuid.uuid4().hex[:10]
        self.store.create_batch(batch_id, len(pdf_paths))

        jobs_meta: List[Dict[str, Any]] = []
        for raw_p in pdf_paths:
            p = Path(raw_p)
            if not p.exists():
                job_id = uuid.uuid4().hex[:8]
                job = self.store.create_job(
                    job_id=job_id,
                    filename=p.name,
                    file_sha256="MISSING_FILE",
                    file_size=0,
                    batch_id=batch_id,
                    max_retries=max_retries,
                )
                self.store.update_job(job_id, status="FAILED", error=f"File not found: {p.name}")
                jobs_meta.append({"job_id": job_id, "filename": p.name, "duplicate_of": None, "status": "FAILED", "path": str(p)})
                continue

            fhash = compute_file_sha256(p)
            dup = self.store.find_duplicate_job_by_sha256(fhash) if deduplicate else None
            job_id = uuid.uuid4().hex[:8]
            job = self.store.create_job(
                job_id=job_id,
                filename=p.name,
                file_sha256=fhash,
                file_size=p.stat().st_size,
                batch_id=batch_id,
                max_retries=max_retries,
            )
            if dup is not None:
                logger.info(f"Intake job={job_id} detected duplicate sha256 matching prior job={dup['job_id']}")
                self.store.update_job(
                    job_id,
                    status="DUPLICATE",
                    profile_id=dup.get("profile_id"),
                    profile_version=dup.get("profile_version"),
                    metadata={"duplicate_of": dup["job_id"], "file_sha256": fhash},
                )
                jobs_meta.append({"job_id": job_id, "filename": p.name, "duplicate_of": dup["job_id"], "status": "DUPLICATE", "path": str(p)})
                continue

            jobs_meta.append({"job_id": job_id, "filename": p.name, "duplicate_of": None, "status": job["status"], "path": str(p)})

        return {"batch_id": batch_id, "jobs": jobs_meta}

    def audit_job(
        self,
        job_id: str,
        pdf_path: Path,
        resume: bool = True,
        dpi: int = 200,
    ) -> Dict[str, Any]:
        """
        Inspect PDF structure & match/propose an approved layout profile,
        then audit pending pages one by one into SQLite so failures isolate and resume skips DONE pages.
        """
        job = self.store.get_job(job_id)
        if not job:
            raise KeyError(f"Unknown job_id: {job_id}")
        if self.store.is_cancel_requested(job_id):
            return {"job_id": job_id, "status": "CANCELLED", "pages": self.store.get_pages(job_id)}

        self.store.update_job(job_id, status="RUNNING", error=None)
        try:
            with pymupdf.open(str(pdf_path)) as doc:
                total_pages = len(doc)
            self.store.update_job(job_id, total_pages=total_pages)

            # Match approved layout profile or propose one (never apply unapproved!)
            sample_dir = self.workspace_dir / job_id
            match_res = self.profile_manager.match_or_propose(pdf_path, sample_dir=sample_dir)
            prof = match_res.profile
            self.store.update_job(
                job_id,
                profile_id=prof.profile_id if prof else None,
                profile_version=prof.version if prof else None,
            )

            if not match_res.matched or prof is None or not prof.approved:
                self.store.update_job(
                    job_id,
                    status="AWAITING_PROFILE_APPROVAL",
                    metadata={
                        "profile_evidence": match_res.evidence,
                        "sample_crops": match_res.sample_crop_paths,
                    },
                )
                return {
                    "job_id": job_id,
                    "status": "AWAITING_PROFILE_APPROVAL",
                    "profile_match": match_res.model_dump(),
                    "pages": self.store.get_pages(job_id),
                }

            # Initialize page ledger if not already created
            existing_pages = {p["page_no"]: p for p in self.store.get_pages(job_id)}
            for pno in range(1, total_pages + 1):
                if pno not in existing_pages:
                    self.store.upsert_page(job_id, pno, page_type="UNKNOWN", status="PENDING")

            pending = self.store.get_pending_pages(job_id) if resume else list(range(1, total_pages + 1))

            with PDFProcessor(pdf_path) as proc:
                for pno in pending:
                    if self.store.is_cancel_requested(job_id):
                        return {"job_id": job_id, "status": "CANCELLED", "pages": self.store.get_pages(job_id)}
                    try:
                        p_res = self.page_auditor.audit_page(proc, pno, dpi=dpi)
                        self.store.upsert_page(job_id, **{k: v for k, v in p_res.items()})
                    except Exception as page_err:
                        logger.warning(f"Page audit error job={job_id} page={pno}: {page_err}")
                        self.store.upsert_page(
                            job_id,
                            page_no=pno,
                            page_type="UNKNOWN",
                            status="FAILED",
                            is_damaged=True,
                            error=str(page_err),
                        )

            all_pages = self.store.get_pages(job_id)
            anomalies = self.page_auditor.analyze_document_anomalies(all_pages)
            # Propagate anomaly flags back into SQLite
            for p in all_pages:
                if p.get("is_duplicate_of") or p.get("is_out_of_order"):
                    self.store.upsert_page(
                        job_id,
                        page_no=p["page_no"],
                        is_duplicate_of=p.get("is_duplicate_of"),
                        is_out_of_order=bool(p.get("is_out_of_order")),
                    )

            failed_pages = [p["page_no"] for p in all_pages if p["status"] == "FAILED"]
            final_status = "AUDITED_WITH_WARNINGS" if (failed_pages or anomalies["unknown_pages"]) else "AUDITED"
            self.store.update_job(
                job_id,
                status=final_status,
                metadata={"anomalies": anomalies, "profile_evidence": match_res.evidence},
            )
            return {
                "job_id": job_id,
                "status": final_status,
                "profile_id": prof.profile_id,
                "profile_version": prof.version,
                "anomalies": anomalies,
                "pages": self.store.get_pages(job_id),
            }

        except Exception as e:
            logger.error(f"Job audit failed job={job_id}: {e}")
            self.store.update_job(job_id, status="FAILED", error=str(e))
            return {"job_id": job_id, "status": "FAILED", "error": str(e)}

    def run_batch_audit(
        self,
        pdf_paths: List[Path],
        deduplicate: bool = True,
        dpi: int = 200,
    ) -> Dict[str, Any]:
        """Run isolated batch intake & page auditing; one failed/unapproved PDF never aborts the batch."""
        reg = self.register_pdfs(pdf_paths, deduplicate=deduplicate)
        batch_id = reg["batch_id"]
        self.store.update_batch_status(batch_id, "RUNNING")

        results = []
        for entry in reg["jobs"]:
            if entry["status"] in ("FAILED", "DUPLICATE"):
                results.append(entry)
                continue
            res = self.audit_job(entry["job_id"], Path(entry["path"]), resume=True, dpi=dpi)
            results.append(res)

        any_err = any(r.get("status") in ("FAILED", "AWAITING_PROFILE_APPROVAL") for r in results)
        self.store.update_batch_status(batch_id, "COMPLETED_WITH_ISSUES" if any_err else "COMPLETED")
        return {"batch_id": batch_id, "jobs": results}
