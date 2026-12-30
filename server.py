"""FastAPI Backend Server for Electoral Roll Review Screen and Batch Processing."""

import io
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, List
import openpyxl
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from src.models import (
    ElectorStatus,
    GenderEnum,
    ProgressUpdate,
    RelationshipEnum,
    VoterRecord,
)
from src.pipeline import ElectoralRollPipeline

app = FastAPI(title="Electoral Roll PDF to Excel Studio", version="2.0.0")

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


def _record_to_ui_dict(r: VoterRecord) -> Dict[str, Any]:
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
        "has_image": bool(r.crop_image_path and Path(r.crop_image_path).exists()),
    }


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
            save_review_crops_dir=crops_dir,
            progress_callback=progress_callback,
        )

        # Also save crop PNGs for any non-flagged cards if needed? Keeping flagged + deleted is fast,
        # or save all cards so clicking any row in Review UI shows its card image immediately!
        for rec in res["records"]:
            if not rec.crop_image_path and rec.card_id in res["card_images"]:
                cpath = crops_dir / f"{rec.card_id}.png"
                cpath.parent.mkdir(parents=True, exist_ok=True)
                res["card_images"][rec.card_id].save(str(cpath))
                rec.crop_image_path = str(cpath)

        rep = res["validation_report"]
        ui_records = [_record_to_ui_dict(r) for r in res["records"]]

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
        job["result"] = {
            "verification_status": rep.verification_status,
            "is_valid": rep.is_valid,
            "pages_involved": rep.pages_involved,
            "total_cards_detected": res["total_cards_detected"],
            "valid_records_count": res["valid_records_count"],
            "flagged_count": res["flagged_count"],
            "deleted_count": res["deleted_count"],
            "extracted_totals": rep.extracted_totals,
            "summary_counts": rep.summary_counts.model_dump() if rep.summary_counts else None,
            "match_results": rep.match_results,
            "checkpoints": [cp.model_dump() for cp in rep.checkpoints],
            "page_logs": [pl.model_dump() for pl in rep.page_logs],
            "records": ui_records,
            "output_file": str(res["output_file"]),
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        job["status"] = "failed"
        job["error"] = str(e)
        job["progress"]["stage"] = "FAILED"
        job["progress"]["message"] = f"Extraction failed: {e}"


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


@app.get("/api/status/{job_id}")
async def get_job_status(job_id: str):
    """Return status, progress, reconciliation report, and extracted rows for a job."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    job = jobs_db[job_id]
    payload = {
        k: v for k, v in job.items()
        if k not in ("pipeline_report", "pipeline_records", "pdf_path", "output_dir")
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
    crops_dir = Path(jobs_db[job_id]["output_dir"]) / "crops"
    img_path = crops_dir / f"{card_id}.png"
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Card image not found.")
    return FileResponse(img_path, media_type="image/png")


@app.post("/api/save-edited/{job_id}")
async def save_edited_records(job_id: str, payload: Dict[str, Any] = Body(...)):
    """Save manual Review Screen edits and regenerate the unified 3-sheet Excel workbook."""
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
        rec.relative_name = str(row.get("relation_name") or "").strip()
        rec.father_name = rec.relative_name if rec.relationship_type == RelationshipEnum.FATHER else ""

        st_str = str(row.get("status") or "OK").strip().upper()
        if st_str in ("OK", "REVIEW", "DELETED"):
            rec.status = ElectorStatus(st_str)
        rec.review_reasons = [s.strip() for s in str(row.get("review_reason") or "").split(";") if s.strip()] if rec.status != ElectorStatus.OK else []
        updated_records.append(rec)

    # Re-run reconciliation (preserving existing page_logs, summary_counts, supplement_logs)
    orig_rep = job["pipeline_report"]
    page_counts: Dict[int, int] = {}
    for pl in orig_rep.page_logs:
        if pl.card_count > 0:
            page_counts[pl.page_no] = pl.card_count

    new_rep = pipeline_instance.validator.verifier.reconcile(
        records=updated_records,
        page_card_counts=page_counts,
        total_cards_detected=orig_rep.total_cards_detected,
        page_logs=orig_rep.page_logs,
        summary_counts=orig_rep.summary_counts,
        supplement_logs=orig_rep.supplement_logs,
    )

    xlsx_path = Path(job["result"]["output_file"])
    pipeline_instance.excel_exporter.export_workbook(
        records=updated_records,
        report=new_rep,
        output_path=xlsx_path,
    )

    job["pipeline_records"] = updated_records
    job["pipeline_report"] = new_rep
    job["result"]["records"] = [_record_to_ui_dict(r) for r in updated_records]
    job["result"]["verification_status"] = new_rep.verification_status
    job["result"]["flagged_count"] = new_rep.flagged_count
    job["result"]["deleted_count"] = new_rep.deleted_count
    job["result"]["extracted_totals"] = new_rep.extracted_totals
    job["result"]["match_results"] = new_rep.match_results
    job["result"]["checkpoints"] = [cp.model_dump() for cp in new_rep.checkpoints]
    job["result"]["pages_involved"] = new_rep.pages_involved

    return JSONResponse({
        "success": True,
        "verification_status": new_rep.verification_status,
        "message": f"Saved {len(updated_records)} rows ({new_rep.verification_status}).",
        "download_url": f"/api/download/{job_id}/voters",
    })


@app.get("/api/download/{job_id}/{file_type}")
async def download_file(job_id: str, file_type: str):
    """Download the unified 3-sheet Excel workbook or ZIP bundle."""
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found.")

    job = jobs_db[job_id]
    if job["status"] != "completed" or not job.get("result"):
        raise HTTPException(status_code=400, detail="Job is not completed yet.")

    xlsx_path = Path(job["result"]["output_file"])
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail="Generated workbook not found.")

    if file_type in ("voters", "workbook"):
        return FileResponse(
            xlsx_path,
            filename=xlsx_path.name,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    elif file_type == "bundle":
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(xlsx_path, arcname=xlsx_path.name)
        zip_buffer.seek(0)
        return StreamingResponse(
            zip_buffer,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{xlsx_path.stem}_export.zip"'},
        )
    else:
        raise HTTPException(status_code=400, detail=f"Invalid file_type: {file_type}")


@app.get("/api/batch-download/{batch_id}")
async def download_batch_zip(batch_id: str):
    """Download all generated workbooks in a batch as a single ZIP archive."""
    if batch_id not in batches_db:
        raise HTTPException(status_code=404, detail="Batch ID not found.")
    batch = batches_db[batch_id]
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for jid in batch["job_ids"]:
            j = jobs_db.get(jid)
            if j and j.get("status") == "completed" and j.get("result"):
                p = Path(j["result"]["output_file"])
                if p.exists():
                    zf.write(p, arcname=p.name)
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
