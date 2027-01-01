"""FastAPI server: one upload, one automatic run, one Excel download (`<pdf_name>_voters.xlsx`).

Extraction, rescan, the re-verification agent, count reconciliation and the reverse check of the written
workbook all run inside `src.engine.run.run_single_pdf`; logs stay on disk as JSON (`run_log.json`).
Cells that stay yellow can be fixed by a person (POST /api/edit/{job_id}); the same workbook is rewritten.
"""

import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.engine.human import apply_edits
from src.engine.run import run_single_pdf
from src.review.router import router as review_v2_router
from src.security import configure_secure_logging

configure_secure_logging()

app = FastAPI(title="Electoral Roll PDF to Excel", version="3.1.0")
app.include_router(review_v2_router)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOADS_DIR = BASE_DIR / "uploads"
JOBS_DIR = BASE_DIR / "jobs_output"
for _d in (STATIC_DIR, UPLOADS_DIR, JOBS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
jobs_db: Dict[str, Dict[str, Any]] = {}
_run_lock = threading.Lock()  # one run at a time: each run already uses every worker process


RESULT_KEYS = ("verdict", "rows", "active", "deleted", "active_male", "active_female", "active_third",
               "father_cards", "blank_father_on_father_cards", "yellow_cells", "unreadable_rows",
               "missing_serials", "repeated_serials", "duplicate_epics_active", "timings_s", "cover", "agent")


def _result_from(res: Dict[str, Any]) -> Dict[str, Any]:
    """UI view of a run (or of the run log after human edits)."""
    cards = res["cards"]
    out = {k: res.get(k) for k in RESULT_KEYS}
    out["checks"] = res["checks"]
    out["output_name"] = Path(res["output_file"]).name
    out["human_edits"] = sum(len(c.get("human_edits") or {}) for c in cards)
    out["unresolved"] = [
        {"row": i + 2, "page": c["page"], "card": c["card_index"], "serial": c["values"]["Serial No"],
         "status": c["values"]["Status"], "column": col, "value": c["values"].get(col, ""), "reason": why}
        for i, c in enumerate(cards) for col, why in c["unresolved"].items()
    ]
    return out


def _run_job(job_id: str, approve_layout: bool = False):
    job = jobs_db[job_id]

    def progress(stage: str, pct: float, msg: str):
        job["progress"] = {"stage": stage, "percentage": round(float(pct), 1), "message": msg}

    try:
        with _run_lock:
            job["status"] = "processing"
            job["started"] = time.time()
            res = run_single_pdf(job["pdf_path"], job["output_dir"], progress=progress, approve_layout=approve_layout)
        if str(res.get("verdict", "")).startswith("STOPPED"):
            # unknown layout: nothing exported until a person approves the sample pages
            job["samples"] = res.get("samples", [])
            job["result"] = {"verdict": res["verdict"], "samples": len(job["samples"])}
            job["status"] = "needs_approval"
            job["progress"] = {"stage": "STOPPED", "percentage": 100.0, "message": res["verdict"]}
            return
        cards = res["cards"]
        job["result"] = _result_from(res)
        job["output_file"] = res["output_file"]
        job["crops"] = {f"{c['page']}_{c['card_index']}": c.get("crop_path") for c in cards}
        job["status"] = "completed"
        job["progress"] = {"stage": "DONE", "percentage": 100.0,
                           "message": f"{res['verdict']}: {res['rows']} rows, {res['yellow_cells']} yellow cells"}
    except Exception as exc:  # surface the failure to the UI; the traceback goes to the server log
        import traceback

        traceback.print_exc()
        job["status"] = "failed"
        job["error"] = str(exc)
        job["progress"] = {"stage": "FAILED", "percentage": job["progress"].get("percentage", 0), "message": f"Failed: {exc}"}


@app.post("/api/convert")
async def start_conversion(file: UploadFile = File(...)):
    """Upload one Electoral Roll PDF; extraction, re-checks and verification run automatically."""
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
    content = await file.read()
    job_id = uuid.uuid4().hex[:8]
    up = UPLOADS_DIR / job_id
    up.mkdir(parents=True, exist_ok=True)
    pdf_path = up / Path(file.filename).name
    pdf_path.write_bytes(content)
    jobs_db[job_id] = {
        "job_id": job_id, "filename": Path(file.filename).name, "status": "queued",
        "progress": {"stage": "QUEUED", "percentage": 0.0, "message": "Queued"},
        "result": None, "error": None, "pdf_path": str(pdf_path), "output_dir": str(JOBS_DIR / job_id),
    }
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return JSONResponse({"job_id": job_id, "filename": jobs_db[job_id]["filename"], "status": "queued"})


@app.get("/api/status/{job_id}")
async def get_job_status(job_id: str):
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    return JSONResponse({k: job.get(k) for k in ("job_id", "filename", "status", "progress", "result", "error")})


@app.get("/api/jobs")
async def list_jobs():
    items = [{"job_id": j["job_id"], "filename": j["filename"], "status": j["status"],
              "verdict": (j.get("result") or {}).get("verdict")} for j in reversed(list(jobs_db.values()))]
    return JSONResponse({"jobs": items[:25]})


@app.get("/api/download/{job_id}")
async def download(job_id: str):
    """The one deliverable: `<pdf_name>_voters.xlsx` (sheets "Voters" and "Check")."""
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job is not completed yet.")
    path = Path(job["output_file"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Workbook not found.")
    return FileResponse(path, filename=path.name, media_type=XLSX_MIME)


@app.post("/api/edit/{job_id}")
async def edit_cells(job_id: str, payload: Dict[str, Any] = Body(...)):
    """
    Human fix for yellow cells: {"edits": [{"page", "card", "column", "value"}]}. Each edit is validated,
    recorded as human-edited, reconciliation runs again and the same workbook is rewritten and re-verified.
    """
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job is not completed yet.")
    edits = payload.get("edits") or []
    if not edits or not all(isinstance(e, dict) and {"page", "card", "column", "value"} <= set(e) for e in edits):
        raise HTTPException(status_code=400, detail="Send edits as [{page, card, column, value}].")
    with _run_lock:
        res = apply_edits(job["output_dir"], edits, who="web")
    if not res["ok"]:
        return JSONResponse({"ok": False, "errors": res["errors"]}, status_code=422)
    log = res["log"]
    job["result"] = _result_from(log)
    job["progress"] = {"stage": "DONE", "percentage": 100.0,
                       "message": f"{log['verdict']}: {log['rows']} rows, {log['yellow_cells']} yellow cells"}
    return JSONResponse({"ok": True, "applied": res["applied"], "result": job["result"]})


@app.get("/api/sample/{job_id}/{n}")
async def layout_sample(job_id: str, n: int):
    """Sample page image shown when a file stopped on an unknown layout."""
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    samples = job.get("samples") or []
    if not 0 <= n < len(samples) or not Path(samples[n]).exists():
        raise HTTPException(status_code=404, detail="Sample not found.")
    return FileResponse(samples[n], media_type="image/png")


@app.post("/api/approve/{job_id}")
async def approve_layout(job_id: str):
    """A person looked at the sample pages and approves extraction of this unknown layout."""
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    if job["status"] != "needs_approval":
        raise HTTPException(status_code=400, detail="This job is not waiting for layout approval.")
    job["status"] = "queued"
    job["progress"] = {"stage": "QUEUED", "percentage": 0.0, "message": "Approved; extracting"}
    threading.Thread(target=_run_job, args=(job_id, True), daemon=True).start()
    return JSONResponse({"job_id": job_id, "status": "queued"})


@app.get("/api/card-image/{job_id}/{page}/{card}")
async def card_image(job_id: str, page: int, card: int):
    """Card crop for checking an unresolved (yellow) cell against the original."""
    job = jobs_db.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job ID not found.")
    p = (job.get("crops") or {}).get(f"{page}_{card}")
    if not p or not Path(p).exists():
        raise HTTPException(status_code=404, detail="Card image not found.")
    return FileResponse(p, media_type="image/png")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return index_file.read_text(encoding="utf-8")
    return "<h1>Electoral Roll PDF to Excel</h1>"


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
