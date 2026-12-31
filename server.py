"""FastAPI Backend Server for Electoral Roll Review Screen and Batch Processing."""

import io
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
import openpyxl
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from src.cross_verifier import CrossVerifier
from src.cross_verifier_agent.agent import ReverseCrossVerificationAgent
from src.models import (
    DeletedEntryLog,
    ElectorStatus,
    GenderEnum,
    NonFatherRelationLog,
    ProgressUpdate,
    RelationshipEnum,
    VoterRecord,
)
from src.pipeline import ElectoralRollPipeline
from src.review.router import router as review_v2_router
from src.security import configure_secure_logging

configure_secure_logging()

app = FastAPI(title="Electoral Roll PDF to Excel Studio", version="2.0.0")
app.include_router(review_v2_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOADS_DIR = BASE_DIR / "uploads"
JOBS_DIR = BASE_DIR / "jobs_output"

STATIC_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
JOBS_DIR.mkdir(parents=True, exist_ok=True)

jobs_db: Dict[str, Dict[str, Any]] = {}
batches_db: Dict[str, Dict[str, Any]] = {}
pipeline_instance = ElectoralRollPipeline()
reconciler_verifier = CrossVerifier()


def _record_to_ui_dict(r: VoterRecord, doubts_map: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    rel_type = r.relationship_type.value if r.relationship_type else ""
    rel_name = r.relative_name or ""
    father_name = rel_name if rel_type == "Father" else ""
    return {
        "serial_no": r.serial_number if r.serial_number is not None else r.raw_serial_text,
        "voter_id": r.voter_id or "",
        "name": r.name or "",
        "father_name": father_name,
        "house_no": r.house_no or "",
        "age": r.age if r.age is not None else r.raw_age_text,
        "gender": r.raw_gender_text or (r.gender.value if r.gender else ""),
        "relation_type": rel_type,
        "relation_name": rel_name,
        "status": r.status.value,
        "review_reason": r.review_reason_text,
        "page": r.page_no,
        "card": r.card_index,
        "card_id": r.card_id,
        "is_flagged": r.is_flagged,
        "doubtful_cols": (doubts_map or {}).get(r.card_id, {}),
        "has_image": bool(r.crop_image_path and Path(r.crop_image_path).exists()),
    }


def _build_doubts_map(doubtful_cells: List[Any]) -> Dict[str, Dict[str, Any]]:
    col_to_ui = {
        "Serial No": "serial_no",
        "Voter ID": "voter_id",
        "Name": "name",
        "Father Name": "father_name",
        "House No": "house_no",
        "Age": "age",
        "Gender": "gender",
    }
    out: Dict[str, Dict[str, Any]] = {}
    for d in doubtful_cells:
        ui_key = col_to_ui.get(d.column_name, d.column_name)
        out.setdefault(d.card_id, {})[ui_key] = {
            "column": d.column_name,
            "readings": d.all_readings,
            "reason": d.reason,
        }
    return out


def _run_job(job_id: str):
    job = jobs_db[job_id]
    pdf_path = Path(job["pdf_path"])
    output_dir = Path(job["output_dir"])
    crops_dir = output_dir / "crops"

    def progress_callback(update: ProgressUpdate):
        job["progress"] = {
            "stage": update.stage,
            "current": update.current,
            "total": update.total,
            "percentage": update.percentage,
            "message": update.message,
        }

    try:
        job["status"] = "processing"
        res = pipeline_instance.run(
            pdf_path=pdf_path,
            output_dir=output_dir,
            progress_callback=progress_callback,
        )

        rep = res["validation_report"]
        doubts_map = _build_doubts_map(rep.doubtful_cells)
        ui_records = [_record_to_ui_dict(r, doubts_map) for r in res["records"]]
        out_files = res.get("output_files", {})
        voters_file = out_files.get("voters", res["output_file"])
        report_file = out_files.get("verification_report", output_dir / "verification_report.xlsx")
        neural_name = getattr(pipeline_instance.ocr_engine, "neural_backend", "") or "none"

        job["status"] = "completed"
        job["progress"] = {
            "stage": "COMPLETED",
            "current": 100,
            "total": 100,
            "percentage": 100.0,
            "message": f"Completed ({rep.verification_status})",
        }
        job["pipeline_report"] = rep
        job["pipeline_records"] = res["records"]
        job["pipeline_yellow_cells"] = res.get("yellow_cells", set())
        job["result"] = {
            "verification_status": rep.verification_status,
            "is_valid": rep.is_valid,
            "detected_language": rep.detected_language,
            "ocr_engines": f"Tesseract + {neural_name}" if pipeline_instance.ocr_engine.has_paddle else "Tesseract",
            "pages_involved": rep.pages_involved,
            "total_cards_detected": res["total_cards_detected"],
            "valid_records_count": res["valid_records_count"],
            "flagged_count": res["flagged_count"],
            "deleted_count": res["deleted_count"],
            "extracted_totals": rep.extracted_totals,
            "summary_counts": rep.summary_counts.model_dump() if rep.summary_counts else None,
            "match_results": rep.match_results,
            "reverification_summary": rep.reverification_summary.model_dump() if rep.reverification_summary else None,
            "doubtful_cells": [dc.model_dump() for dc in rep.doubtful_cells],
            "checkpoints": [cp.model_dump() for cp in rep.checkpoints],
            "page_logs": [pl.model_dump() for pl in rep.page_logs],
            "records": ui_records,
            "output_file": str(voters_file),
            "report_file": str(report_file),
            "voters_verified_file": None,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        job["status"] = "failed"
        job["error"] = str(e)
        job["progress"]["stage"] = "FAILED"
        job["progress"]["message"] = f"Extraction failed: {e}"


def _run_reverse_verify_job(job_id: str):
    job = jobs_db[job_id]
    try:
        job["status"] = "processing"
        res_cur = job.get("result") or {}
        pdf_path = Path(job["pdf_path"])
        out_dir = Path(job["output_dir"])
        voters_in = Path(res_cur["output_file"])
        report_in = Path(res_cur.get("report_file") or (out_dir / "verification_report.xlsx"))
        protected = set(job.get("human_protected_keys") or set())

        def prog_cb(stage: str, pct: float, msg: str):
            job["progress"] = {
                "stage": stage,
                "current": int(pct),
                "total": 100,
                "percentage": float(pct),
                "message": msg,
            }

        agent = ReverseCrossVerificationAgent()
        agent_res = agent.run(
            pdf_path=pdf_path,
            voters_xlsx_path=voters_in,
            output_dir=out_dir,
            report_xlsx_path=report_in if report_in.exists() else None,
            human_protected_keys=protected,
            resume=True,
            progress_callback=prog_cb,
        )

        # Sync updated rows back to pipeline_records & UI table
        by_ser_or_xl = {}
        for chg in agent_res.get("changes", []):
            if chg.get("status") == "UPDATED":
                by_ser_or_xl[(chg.get("page_no"), chg.get("card_index"), chg["column_name"])] = chg["new_value"]
                if chg.get("serial_no"):
                    by_ser_or_xl[("ser", chg["serial_no"], chg["column_name"])] = chg["new_value"]

        hq_by_pos: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        col_to_ui = {
            "Serial No": "serial_no",
            "Voter ID": "voter_id",
            "Name": "name",
            "Father Name": "father_name",
            "House No": "house_no",
            "Age": "age",
            "Gender": "gender",
        }
        for h in agent_res.get("human_queue", []):
            ui_k = col_to_ui.get(h["column_name"], h["column_name"])
            hq_by_pos.setdefault((h.get("page_no"), h.get("card_index")), {})[ui_k] = {
                "column": h["column_name"],
                "readings": h.get("all_readings", ""),
                "reason": h.get("reason", ""),
            }

        for rec in job.get("pipeline_records", []):
            if rec.status == ElectorStatus.DELETED:
                continue
            for col_name in ("Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"):
                nv = by_ser_or_xl.get((rec.page_no, rec.card_index, col_name)) or by_ser_or_xl.get(("ser", str(rec.serial_number or ""), col_name))
                if nv is not None:
                    if col_name == "Serial No" and str(nv).isdigit():
                        rec.raw_serial_text = str(nv)
                        rec.serial_number = int(nv)
                    elif col_name == "Voter ID":
                        rec.voter_id = str(nv)
                    elif col_name == "Name":
                        rec.name = str(nv)
                    elif col_name == "Father Name":
                        rec.father_name = str(nv)
                        if rec.relationship_type == RelationshipEnum.FATHER:
                            rec.relative_name = str(nv)
                    elif col_name == "House No":
                        rec.house_no = str(nv)
                    elif col_name == "Age" and str(nv).isdigit():
                        rec.raw_age_text = str(nv)
                        rec.age = int(nv)
                    elif col_name == "Gender":
                        rec.raw_gender_text = str(nv)
                        rec.gender = GenderEnum.MALE if nv == "Male" else (GenderEnum.FEMALE if nv == "Female" else (GenderEnum.THIRD if nv == "Third Gender" else rec.gender))

            flags = hq_by_pos.get((rec.page_no, rec.card_index), {})
            if flags:
                rec.status = ElectorStatus.REVIEW
                rec.review_reasons = [f"{v['column']}: {v['reason']}" for v in flags.values()]
            else:
                rec.status = ElectorStatus.OK
                rec.review_reasons = []

        ui_records = []
        for rec in job.get("pipeline_records", []):
            d_dict = _record_to_ui_dict(rec)
            d_dict["doubtful_cols"] = hq_by_pos.get((rec.page_no, rec.card_index), {})
            ui_records.append(d_dict)

        rec_summary = agent_res["reconcile"]
        job["status"] = "completed"
        job["progress"] = {
            "stage": "COMPLETED",
            "current": 100,
            "total": 100,
            "percentage": 100.0,
            "message": f"Reverse Cross-Verify Complete ({agent_res['verdict']})",
        }
        res_cur["verification_status"] = agent_res["verdict"]
        res_cur["pages_involved"] = rec_summary.get("failing_pages", [])
        res_cur["flagged_count"] = len(agent_res.get("human_queue", []))
        res_cur["valid_records_count"] = rec_summary.get("active_rows", res_cur.get("valid_records_count", 0))
        res_cur["deleted_count"] = rec_summary.get("deleted_rows", res_cur.get("deleted_count", 0))
        ec = rec_summary.get("extracted_counts") or {}
        res_cur["extracted_totals"] = {
            **(res_cur.get("extracted_totals") or {}),
            "deletions_total": ec.get("Deletions Total", res_cur.get("deleted_count", 0)),
            "net_male": ec.get("Net Male", 0),
            "net_female": ec.get("Net Female", 0),
            "net_third_gender": ec.get("Net Third Gender", 0),
            "net_total": ec.get("Net Total Electors", rec_summary.get("active_rows", 0)),
        }
        res_cur["checkpoints"] = [
            {
                "name": c["check"],
                "status": c["result"],
                "passed": c["result"] == "PASS",
                "details": c["details"],
                "pages_involved": rec_summary.get("failing_pages", []) if c["result"] == "FAIL" else [],
            }
            for c in rec_summary.get("checks", [])
        ]
        res_cur["voters_verified_file"] = agent_res["voters_verified_path"]
        res_cur["report_file"] = agent_res["verification_report_path"]
        res_cur["agent_summary"] = rec_summary
        res_cur["agent_changes_count"] = len(agent_res.get("changes", []))
        res_cur["records"] = ui_records
    except Exception as e:
        import traceback
        traceback.print_exc()
        job["status"] = "completed"  # Restore job accessibility while reporting error
        job["error"] = f"Reverse verify error: {e}"
        job["progress"]["stage"] = "AGENT_ERROR"
        job["progress"]["message"] = f"Reverse verification error: {e}"


def _run_batch_worker(batch_id: str, job_ids: List[str]):
    for jid in job_ids:
        _run_job(jid)
    batches_db[batch_id]["status"] = "completed"


def _create_job_entry(filename: str, content: bytes) -> str:
    job_id = str(uuid.uuid4())[:8]
    job_upload_dir = UPLOADS_DIR / job_id
    job_output_dir = JOBS_DIR / job_id
    job_upload_dir.mkdir(parents=True, exist_ok=True)
    job_output_dir.mkdir(parents=True, exist_ok=True)

    dest_pdf = job_upload_dir / filename
    with open(dest_pdf, "wb") as f:
        f.write(content)

    jobs_db[job_id] = {
        "job_id": job_id,
        "filename": filename,
        "file_size": len(content),
        "status": "queued",
        "progress": {
            "stage": "QUEUED",
            "current": 0,
            "total": 100,
            "percentage": 0.0,
            "message": "Queued for extraction...",
        },
        "result": None,
        "error": None,
        "pdf_path": str(dest_pdf),
        "output_dir": str(job_output_dir),
    }
    return job_id


@app.post("/api/convert")
async def start_conversion(file: UploadFile = File(...)):
    """Upload a single Electoral Roll PDF and start extraction."""
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    content = await file.read()
    job_id = _create_job_entry(file.filename, content)

    thread = threading.Thread(target=_run_job, args=(job_id,), daemon=True)
    thread.start()

    return JSONResponse({"job_id": job_id, "filename": file.filename, "status": "queued"})


@app.post("/api/convert-batch")
async def start_batch_conversion(files: List[UploadFile] = File(...)):
    """Upload multiple Electoral Roll PDFs and process them sequentially as a batch."""
    if not files:
        raise HTTPException(status_code=400, detail="No PDF files uploaded.")
    job_ids: List[str] = []
    for f in files:
        if not f.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Unsupported file (PDF required): {f.filename}")
        content = await f.read()
        job_ids.append(_create_job_entry(f.filename, content))

    batch_id = str(uuid.uuid4())[:8]
    batches_db[batch_id] = {
        "batch_id": batch_id,
        "status": "processing",
        "job_ids": job_ids,
    }

    thread = threading.Thread(target=_run_batch_worker, args=(batch_id, job_ids), daemon=True)
    thread.start()

    return JSONResponse({"batch_id": batch_id, "job_ids": job_ids, "status": "processing"})


@app.get("/api/jobs")
async def list_jobs():
    """Return all active and completed jobs in reverse chronological order."""
    items = []
    for jid, j in reversed(list(jobs_db.items())):
        res = j.get("result") or {}
        items.append({
            "job_id": jid,
            "filename": j.get("filename", ""),
            "status": j.get("status", ""),
            "progress": j.get("progress") or {},
            "verification_status": res.get("verification_status"),
            "valid_records_count": res.get("valid_records_count", 0),
            "flagged_count": res.get("flagged_count", 0),
            "deleted_count": res.get("deleted_count", 0),
        })
    return JSONResponse({"jobs": items[:25]})


@app.get("/api/status/{job_id}")
async def get_job_status(job_id: str):
    """Return status, progress, reconciliation report, and extracted rows for a job."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    job = jobs_db[job_id]
    payload = {
        k: v for k, v in job.items()
        if k not in ("pipeline_report", "pipeline_records", "pipeline_yellow_cells", "pdf_path", "output_dir")
    }
    return JSONResponse(payload)


@app.get("/api/batch/{batch_id}")
async def get_batch_status(batch_id: str):
    """Return batch status and per-file summaries."""
    if batch_id not in batches_db:
        raise HTTPException(status_code=404, detail="Batch ID not found.")
    batch = batches_db[batch_id]
    items = []
    all_done = True
    for jid in batch["job_ids"]:
        j = jobs_db[jid]
        if j["status"] in ("queued", "processing"):
            all_done = False
        res = j.get("result") or {}
        items.append({
            "job_id": jid,
            "filename": j["filename"],
            "status": j["status"],
            "progress": j["progress"],
            "verification_status": res.get("verification_status"),
            "valid_records_count": res.get("valid_records_count", 0),
            "flagged_count": res.get("flagged_count", 0),
            "deleted_count": res.get("deleted_count", 0),
            "error": j.get("error"),
        })
    return JSONResponse({
        "batch_id": batch_id,
        "status": "completed" if all_done else "processing",
        "items": items,
    })


@app.get("/api/card-image/{job_id}/{card_id}")
async def get_card_image(job_id: str, card_id: str):
    """Serve the cropped PNG image of a specific voter card for side-by-side manual review."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    job = jobs_db[job_id]
    crops_dir = Path(job["output_dir"]) / "crops"

    for r in job.get("pipeline_records", []):
        if r.card_id == card_id and r.crop_image_path:
            p = Path(r.crop_image_path)
            if p.exists():
                return FileResponse(p, media_type="image/png")

    img_path = crops_dir / f"{card_id}.png"
    if not img_path.exists():
        # Match pXXX_cYY.png prefix if card_id starts with pXXX_cYY
        parts = card_id.split("_")
        if len(parts) >= 2:
            alt = crops_dir / f"{parts[0]}_{parts[1]}.png"
            if alt.exists():
                img_path = alt
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Card image not found.")
    return FileResponse(img_path, media_type="image/png")


@app.post("/api/save-edited/{job_id}")
async def save_edited_records(job_id: str, payload: Dict[str, Any] = Body(...)):
    """Save manual Review Screen edits and regenerate voters.xlsx and verification_report.xlsx."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")

    job = jobs_db[job_id]
    if job["status"] != "completed" or not job.get("result"):
        raise HTTPException(status_code=400, detail="Job is not completed.")

    edited_rows = payload.get("records", [])
    if not edited_rows:
        raise HTTPException(status_code=400, detail="No records provided.")

    # Update VoterRecord objects in place so reconciliation & 3-sheet export stay consistent
    existing_by_id = {r.card_id: r for r in job.get("pipeline_records", [])}
    updated_records: List[VoterRecord] = []

    rel_map = {e.value.lower(): e for e in RelationshipEnum}
    gender_map = {e.value.lower(): e for e in GenderEnum}

    for row in edited_rows:
        cid = row.get("card_id", "")
        rec = existing_by_id.get(cid)
        if rec is None:
            rec = VoterRecord(card_id=cid, page_no=int(row.get("page") or 0), card_index=int(row.get("card") or 0))

        raw_ser = str(row.get("serial_no") or "").strip()
        rec.raw_serial_text = raw_ser
        rec.serial_number = int(raw_ser) if raw_ser.isdigit() else None
        rec.voter_id = str(row.get("voter_id") or "").strip()
        rec.name = str(row.get("name") or "").strip()
        rec.house_no = str(row.get("house_no") or "").strip()

        raw_age = str(row.get("age") or "").strip()
        rec.raw_age_text = raw_age
        rec.age = int(raw_age) if raw_age.isdigit() else None

        raw_gender = str(row.get("gender") or "").strip()
        rec.raw_gender_text = raw_gender
        rec.gender = gender_map.get(raw_gender.lower())

        raw_rtype = str(row.get("relation_type") or "").strip()
        rec.relationship_type = rel_map.get(raw_rtype.lower())
        rel_name_in = str(row.get("relation_name") or "").strip()
        father_in = str(row.get("father_name") or "").strip()
        if rec.relationship_type == RelationshipEnum.FATHER:
            rec.relative_name = father_in if (father_in and not rel_name_in) or (father_in != rel_name_in and father_in) else rel_name_in
            rec.father_name = rec.relative_name
        else:
            rec.relative_name = rel_name_in
            rec.father_name = ""

        st_str = str(row.get("status") or "OK").strip().upper()
        if st_str in ("OK", "REVIEW", "DELETED"):
            rec.status = ElectorStatus(st_str)
        if rec.status == ElectorStatus.OK:
            locks = job.setdefault("human_protected_keys", set())
            for cname in ("Serial No", "Voter ID", "Name", "Father Name", "House No", "Age", "Gender"):
                if rec.raw_serial_text:
                    locks.add((rec.raw_serial_text, cname))
                if rec.voter_id:
                    locks.add((rec.voter_id, cname))
        rec.review_reasons = [s.strip() for s in str(row.get("review_reason") or "").split(";") if s.strip()] if rec.status != ElectorStatus.OK else []
        updated_records.append(rec)

    # Re-run reconciliation (preserving existing page_logs, summary_counts, supplement_logs)
    orig_rep = job["pipeline_report"]
    page_counts: Dict[int, int] = {}
    for pl in orig_rep.page_logs:
        if pl.card_count > 0:
            page_counts[pl.page_no] = pl.card_count

    reconciler_verifier.validate_and_flag_records(updated_records)
    new_rep = reconciler_verifier.reconcile(
        records=updated_records,
        page_card_counts=page_counts,
        total_cards_detected=orig_rep.total_cards_detected,
        page_logs=orig_rep.page_logs,
        summary_counts=orig_rep.summary_counts,
        supplement_logs=orig_rep.supplement_logs,
    )
    ok_cids = {r.card_id for r in updated_records if r.status == ElectorStatus.OK}
    new_rep.detected_language = orig_rep.detected_language
    new_rep.language_details = orig_rep.language_details
    new_rep.doubtful_cells = [d for d in orig_rep.doubtful_cells if d.card_id not in ok_cids]
    new_rep.reverification_logs = orig_rep.reverification_logs
    new_rep.reverification_summary = orig_rep.reverification_summary
    new_rep.flagged_count = len(new_rep.doubtful_cells)

    active_sorted = [
        r for r in sorted(updated_records, key=lambda rec: (rec.page_no, rec.card_index))
        if r.status != ElectorStatus.DELETED
    ]
    cid_to_row = {r.card_id: idx + 2 for idx, r in enumerate(active_sorted)}
    updated_yellow = {
        (cid_to_row[d.card_id], d.column_name)
        for d in new_rep.doubtful_cells
        if d.card_id in cid_to_row
    }
    job["pipeline_yellow_cells"] = updated_yellow
    new_rep.deleted_entries = [
        DeletedEntryLog(
            page_no=r.page_no,
            card_index=r.card_index,
            card_id=r.card_id,
            serial_no=r.serial_number,
            voter_id=r.voter_id or "",
            name=r.name or "",
            father_name=r.father_name or "",
            relation_type=r.relationship_type.value if r.relationship_type else "",
            relation_name=r.relative_name or "",
            house_no=r.house_no or "",
            age=r.age,
            gender=r.raw_gender_text or (r.gender.value if r.gender else ""),
            deletion_marker=r.deletion_reason_desc or r.deletion_reason_code or "DELETED",
            crop_image_path=r.crop_image_path,
        )
        for r in updated_records
        if r.status == ElectorStatus.DELETED
    ]
    new_rep.non_father_relations = [
        NonFatherRelationLog(
            page_no=r.page_no,
            card_index=r.card_index,
            serial_no=r.serial_number,
            voter_id=r.voter_id or "",
            name=r.name or "",
            relation_type=r.relationship_type.value,
            relation_name=r.relative_name or "",
        )
        for r in updated_records
        if r.status != ElectorStatus.DELETED
        and r.relationship_type is not None
        and r.relationship_type != RelationshipEnum.FATHER
    ]

    xlsx_path = Path(job["result"]["output_file"])
    report_xlsx_path = Path(job["result"].get("report_file") or (xlsx_path.parent / "verification_report.xlsx"))
    pipeline_instance.excel_exporter.export_voters_xlsx(
        records=updated_records,
        output_path=xlsx_path,
        yellow_cells=job.get("pipeline_yellow_cells"),
    )
    pipeline_instance.excel_exporter.export_verification_report_xlsx(
        report=new_rep,
        output_path=report_xlsx_path,
    )

    doubts_map = _build_doubts_map(new_rep.doubtful_cells)
    job["pipeline_records"] = updated_records
    job["pipeline_report"] = new_rep
    job["result"]["records"] = [_record_to_ui_dict(r, doubts_map) for r in updated_records]
    job["result"]["verification_status"] = new_rep.verification_status
    job["result"]["valid_records_count"] = len(active_sorted)
    job["result"]["flagged_count"] = len(new_rep.doubtful_cells)
    job["result"]["deleted_count"] = new_rep.deleted_count
    job["result"]["extracted_totals"] = new_rep.extracted_totals
    job["result"]["match_results"] = new_rep.match_results
    job["result"]["doubtful_cells"] = [dc.model_dump() for dc in new_rep.doubtful_cells]
    job["result"]["checkpoints"] = [cp.model_dump() for cp in new_rep.checkpoints]
    job["result"]["pages_involved"] = new_rep.pages_involved

    return JSONResponse({
        "success": True,
        "verification_status": new_rep.verification_status,
        "message": f"Saved {len(updated_records)} rows ({new_rep.verification_status}).",
        "download_url": f"/api/download/{job_id}/voters",
        "report_url": f"/api/download/{job_id}/report",
    })


@app.post("/api/reverse-verify/{job_id}")
async def start_reverse_verification(job_id: str):
    """Run controlled Reverse Cross-Verification Agent on an existing completed job."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    job = jobs_db[job_id]
    if job["status"] == "processing":
        return JSONResponse({"job_id": job_id, "status": "processing", "message": "Reverse cross-verification already running"})
    if job["status"] != "completed" or not job.get("result"):
        raise HTTPException(status_code=400, detail="Job must complete extraction before reverse cross-verification.")
    thread = threading.Thread(target=_run_reverse_verify_job, args=(job_id,), daemon=True)
    thread.start()
    return JSONResponse({"job_id": job_id, "status": "processing", "message": "Reverse cross-verification started"})


@app.get("/api/download/{job_id}/{file_type}")
async def download_file(job_id: str, file_type: str):
    """Download voters.xlsx, voters_verified.xlsx, verification_report.xlsx, or ZIP bundle."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")

    job = jobs_db[job_id]
    if job["status"] != "completed" or not job.get("result"):
        raise HTTPException(status_code=400, detail="Job is not completed yet.")

    xlsx_path = Path(job["result"]["output_file"])
    verified_path = Path(job["result"].get("voters_verified_file") or (xlsx_path.parent / "voters_verified.xlsx"))
    report_path = Path(job["result"].get("report_file") or (xlsx_path.parent / "verification_report.xlsx"))

    if file_type in ("voters", "workbook"):
        if not xlsx_path.exists():
            raise HTTPException(status_code=404, detail="Generated voters.xlsx not found.")
        return FileResponse(
            xlsx_path,
            filename=xlsx_path.name,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    elif file_type in ("voters_verified", "verified"):
        if not verified_path.exists():
            raise HTTPException(status_code=404, detail="voters_verified.xlsx not generated yet.")
        return FileResponse(
            verified_path,
            filename=verified_path.name,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    elif file_type == "report":
        if not report_path.exists():
            raise HTTPException(status_code=404, detail="Generated verification_report.xlsx not found.")
        return FileResponse(
            report_path,
            filename=report_path.name,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    elif file_type == "bundle":
        if not xlsx_path.exists():
            raise HTTPException(status_code=404, detail="Generated workbook not found.")
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(xlsx_path, arcname=xlsx_path.name)
            if verified_path.exists():
                zf.write(verified_path, arcname=verified_path.name)
            if report_path.exists():
                zf.write(report_path, arcname=report_path.name)
        zip_buffer.seek(0)
        stem = Path(job["filename"]).stem
        return StreamingResponse(
            zip_buffer,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{stem}_export.zip"'},
        )
    else:
        raise HTTPException(status_code=400, detail=f"Invalid file_type: {file_type}")


@app.get("/api/batch-download/{batch_id}")
async def download_batch_zip(batch_id: str):
    """Download voters.xlsx and verification_report.xlsx for all jobs in a batch as a ZIP archive."""
    if batch_id not in batches_db:
        raise HTTPException(status_code=404, detail="Batch ID not found.")
    batch = batches_db[batch_id]
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for jid in batch["job_ids"]:
            j = jobs_db.get(jid)
            if j and j.get("status") == "completed" and j.get("result"):
                stem = Path(j["filename"]).stem
                vp = Path(j["result"]["output_file"])
                if vp.exists():
                    zf.write(vp, arcname=f"{stem}_{vp.name}")
                rp = Path(j["result"].get("report_file") or (vp.parent / "verification_report.xlsx"))
                if rp.exists():
                    zf.write(rp, arcname=f"{stem}_{rp.name}")
    zip_buffer.seek(0)
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="batch_{batch_id}_workbooks.zip"'},
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        with open(index_file, "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>Electoral Roll Converter API Running</h1>"


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
