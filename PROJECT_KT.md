# Project Knowledge Transfer (KT): Electoral Roll PDF to Excel (`v3.1.1`)

> v3.1.1 fixes saving of human edits: edits are stored in the job folder, survive a server restart, work on any cell of any row, and a workbook locked by Excel no longer loses the edit (see section 3, "Human edits").

**Repository:** `pdftoexcel` ([https://github.com/navaddip/pdftoexcel](https://github.com/navaddip/pdftoexcel))  
**Stack:** Python 3.10+, PyMuPDF (`pymupdf`), OpenCV, Tesseract OCR 5, RapidOCR (`onnxruntime`), RapidFuzz, openpyxl, Pandas, Pydantic, FastAPI, Uvicorn, SQLite (WAL), Pytest

---

## 1. System Purpose & Core Integrity Principles

Converts Indian Electoral Roll PDFs into an auditable Excel workbook (`<pdf_name>_voters.xlsx`) inside **one automatic pass**: extraction → rescan → re-verification agent → export → verify (reopened-workbook check). Cells that stay yellow can then be fixed by a person in the web UI; the same workbook is rewritten and re-verified.

1. **No Guessing or Silent Invention**: Values are accepted only via cross-engine agreement (`Tesseract` + `RapidOCR`) or strict high-confidence clean single-read gates (disabled when `CROSSCHECK_ALL_NAMES=1`). The re-verification agent accepts a value only when both engines agree on a new crop. No LLM decides any value. Ambiguous cells remain highlighted **yellow (`#FFFF00`)** and are listed in the `Check` sheet with every OCR reading alongside a cropped PNG reference. A human edit always wins and is never overwritten by the agent.
2. **Active + Deleted Inclusivity**: Every printed voter card—main roll, additions, and deleted entries—gets a row in page/card reading order (`Status` is `Active` or `Deleted`). Deleted stamps are inpainted before full card OCR retries.
3. **Text & Relation Rules**:
   - `Voter ID` and `House No` stay formatted as text (`@`) to keep leading zeros, hyphens, and slashes intact.
   - `Father Name` is populated **only** when the printed label is `Father`. Cards with `Husband`, `Mother`, or `Other` leave `Father Name` blank and store `<RelationType>: <name>` in `Other Relation`.
4. **Truthful `VERIFIED` Gate**: The workbook is marked `VERIFIED` only when all rows = `end - start + 1`, `Active` rows = net total, `Active` M/F/TG counts match printed cover/summary figures, zero missing/repeated serials exist, zero active duplicate Voter IDs exist, the reopened `openpyxl` workbook matches the extraction in structure and values, and **zero** cells remain unresolved (yellow).

---

## 2. Active `v3.1.0` Single-Run Engine (`src/engine/`)

As documented in [README.md](README.md) and [docs/SINGLE_RUN_ENGINE.md](docs/SINGLE_RUN_ENGINE.md), both [main.py](main.py) (CLI) and [server.py](server.py) (Web UI) invoke `run_single_pdf` in [`src/engine/run.py`](src/engine/run.py).

### Deliverable Schema (`<pdf_name>_voters.xlsx`)
- **Sheet `Voters`** (9 columns):
  `Serial No | Voter ID | Name | Father Name | House No | Age | Gender | Other Relation | Status`
- **Sheet `Check`**: Printed first-page & summary figures, per-check PASS/FAIL/NOT CHECKED audit table, reopened-workbook verification result, overall verdict, re-verification agent summary, suggestions that were **not** applied (a Voter ID on both a Deleted and an Active row), human-edited cells, and every unresolved (yellow) cell with page, card, reading list, and reason.
- **Sidecar artifacts** (local output folder, gitignored): `run_log.json` (timings, page classes, per-cell read provenance, rescans, `agent_log`, `human_edit_log`, unresolved items), `crops/` (`pXXX_cYY.png`) and `agent_crops/` (the crop each agent value was accepted from).

Pipeline: **extract → rescan → agent → export → verify** (`run_single_pdf`), then optional human edits → export → verify (`src/engine/human.py`).

### Pipeline Stages & Modules (`src/engine/`)

| Module | Responsibility |
|---|---|
| [pages.py](src/engine/pages.py) | Loads embedded page scans at native resolution (`load_page_gray`, falling back to `~1700 px` render only when needed) and performs millisecond skew estimation from long horizontal frame rules. |
| [worker.py](src/engine/worker.py) | `ProcessPoolExecutor` page worker initializer (`init_worker`, `process_page`), pinning native libraries to 1 thread per process (`OMP_THREAD_LIMIT=1`, `OMP_NUM_THREADS=1`, `cv2.setNumThreads(1)`). Default workers: `min(8, CPUs // 2)` (override via `PDF2XL_WORKERS`). |
| [ocr.py](src/engine/ocr.py) | `stack_tesseract` batches many cropped zones into one tall image to eliminate Windows per-process Tesseract startup overhead; `RapidRec` wraps RapidOCR recognition-only on padded strips (`DIGIT_STRETCH=1.6`); `split_words` measures horizontal pixel ink gaps; `gamma` darkens faint strokes without binarization artifacts. |
| [card_reader.py](src/engine/card_reader.py) | Crops zones once per page using [VoterCardDetector](src/voter_card_detector.py), reads batched zones via stacked Tesseract + recognition-only RapidOCR, splits fields with [FieldExtractor](src/field_extractor.py) (with separator handling preserving initials like `PI.` / `I.`), enforces cross-engine consensus rules (`CONF_MIN=80`, `CROSSCHECK_ALL_NAMES`), and inpaints angled `DELETED` stamp strokes (`STAMP_MIN=250`). |
| [cover.py](src/engine/cover.py) | Parses `NUMBER OF ELECTORS` from page 1 across multiple OCR variants, accepting counts only when arithmetic (`male + female + third == total`, `total <= end - start + 1`) and two variants agree. |
| [reconcile.py](src/engine/reconcile.py) | Evaluates count continuity, duplicates, and summary/cover cross-checks (`reconcile`), and flags only problematic pages (`missing`/`repeated`/`unreadable` serials) via `pages_to_rescan`. |
| [run.py](src/engine/run.py) | Coordinates parallel Stage 1 extraction (`_run_pages`, a crashed page becomes an ERROR page instead of failing the run), sequence corroboration (`confirm_serials_by_sequence`), Stage 2 targeted rescan (`rescan` mode accepting pages only on strict quality gain), Stage 3 agent (`run_agent`), Stage 4 `export_workbook` (write, reopen, rewrite up to 2x if it differs). Stops on an unknown layout unless `approve_layout=True`. |
| [agent.py](src/engine/agent.py) | **Re-verification agent** (rule-based). Triggers: counts unreadable/inconsistent, unknown page class, crashed page worker, fewer cards than the grid, missing/repeated serial, engines disagree, blank/invalid value, DELETED stamp over text, duplicate Active Voter ID, Excel differs after reopening, unknown layout (stop + sample pages for approval). Decision rules: Tesseract and RapidOCR must agree on a **new** crop (same-engine agreement never counts), no conflicting earlier value, confirmed values only confirmed never replaced, serials within start..end and not confirmed elsewhere, strict name spacing/case rules, glyph/hyphen/bare-bar image checks for house numbers and ages, max **5 attempts per cell**, **120 s** time limit (`PDF2XL_AGENT_SECONDS`, `--agent-seconds`), never touches human edits. Log: `run_log.json["agent_log"]` (work list with every attempt, updates with old value / new value / method / crop, unresolved with all readings). Details: [docs/REVERIFY_AGENT.md](docs/REVERIFY_AGENT.md). |
| [human.py](src/engine/human.py) | Human fix of any cell of any row (addressed by page + card, never by serial): validates the value per column, or takes the marks `blank` (the card prints nothing) / `unreadable` (stays yellow); saves the edit to `human_edits.json` **first**, re-runs reconciliation, rewrites + re-verifies the same workbook (temp file, then replace). `reapply_saved_edits` puts saved edits back on a new extraction/agent run in the same folder, so they are never overwritten. |
| [excel.py](src/engine/excel.py) | Formats and writes `<pdf_name>_voters.xlsx` (`write_workbook`), highlights unresolved cells yellow (`#FFFF00`), enforces `@` text format on `Voter ID` & `House No`, and runs `verify_written` by reopening the saved `.xlsx`. |

---

## 3. Web Studio UI & REST API (`v3.1.0`)

- **Frontend ([static/index.html](static/index.html), [static/style.css](static/style.css), [static/app.js](static/app.js))**: Clean single-flow interface: drop/select roll PDF → **Convert to Excel** → live percentage bar → Verdict badge, Checks table, Yellow Cells card-crop gallery with an **input beside each yellow cell** (plus a choice: as typed / shown value is correct / card prints nothing / unreadable) and a **Save** button, an **Edit any row** search (serial, page/card such as `3/1`, Voter ID or name) that opens all 9 values of a row for editing, a status line that says **Saved** or shows the real error (with **Retry writing the workbook** when Excel has the file open), and one **Download Excel** button. The job id is kept in the address (`/#job=<id>`), so a reload or a server restart returns to the same job. An unknown layout shows sample pages and an **Approve and extract** button.
- **FastAPI Server ([server.py](server.py))**:
  - `GET /`: Serves Web Studio UI.
  - `POST /api/convert`: Queues one PDF under `uploads/<job_id>/` and runs `run_single_pdf` sequentially behind `_run_lock` (each run already utilizes multi-process workers).
  - `GET /api/status/{job_id}` & `GET /api/jobs`: Live progress percentages, summary metrics, check rows, timings, and unresolved cell payloads.
  - `GET /api/download/{job_id}`: Streams `<pdf_name>_voters.xlsx` (`Cache-Control: no-store`). If the last save could not write the workbook it is rewritten first; if it is still locked: 409 with the message (a stale file is never served).
  - `GET /api/card-image/{job_id}/{page}/{card}`: Serves individual cropped card PNGs for visual comparison.
  - `POST /api/edit/{job_id}`: Human fix of any cell, body `{"edits": [{"page", "card", "column", "value", "mark"}]}` (`mark`: `value` default, `blank`, `unreadable`). 200 `{ok, saved, workbook_written, message, applied, result}`; 422 `{errors: [{column, error}]}` if any edit is invalid or the card does not exist (nothing changes); 400 for a bad body or unknown column; 404 unknown job. If the workbook is open in Excel: 200 with `workbook_written: false` and a message to close it and retry; the edit is already saved.
  - `POST /api/rewrite/{job_id}`: Retry writing the workbook after it was locked (same response as an edit).
  - `GET /api/rows/{job_id}?q=`: Find rows to edit by serial, `page/card`, Voter ID or part of a name (values, yellow columns, human-edited columns).
  - `GET /api/sample/{job_id}/{n}` and `POST /api/approve/{job_id}`: sample pages of a file stopped on an unknown layout, and approval to extract it.
- **Errors**: every error is JSON (`{"detail": ...}`), including unexpected 500s, so the UI can always show the message.
- **Human edits: storage and behaviour** (`src/engine/human.py`, job folder `jobs_output/<job_id>/`):
  - `job.json`: job metadata (file name, status, paths). On a restart the server rebuilds jobs from the folders; a conversion cut off by the restart is reported as failed ("upload again").
  - `human_edits.json`: every human edit in order, `{"version": 1, "edits": [{page, card, card_id, serial, column, value, typed, mark, old_value, at, by}]}`; the latest edit of a cell wins. Written first (temp file + replace).
  - `run_log.json`: updated cards, counts, verdict, `human_edit_log`, `workbook_stale` (true while a save could not replace the workbook). Written with temp file + replace.
  - The workbook is written to `~saving_<name>.xlsx`, reopened and compared, then replaces `<pdf_name>_voters.xlsx`; a failed write never leaves a half file.
  - An edited cell is not yellow (unless marked `unreadable`). Father Name typed on a non-Father card makes it a Father card (and Other Relation is cleared), and the reverse for Other Relation: the person reading the card decides the relation.
  - Extraction and agent re-runs in the same folder re-apply `human_edits.json` before the agent and before export; the agent skips human-edited cells. Measured on roll 143: 8 of 8 edits kept after a full re-run.
  - VERIFIED only when no yellow cell remains and every count check passes.
  - The UI never uses the SQLite `/api/v2/review/...` endpoints; v3 jobs are not stored in SQLite.
- **V2 Governance & Auth Router ([src/review/router.py](src/review/router.py))**: Mounted on `server.py` backed by WAL SQLite (`data/app_state.db` in [src/db/sqlite_store.py](src/db/sqlite_store.py)) providing `/api/auth/login`, `/logout`, `/me`, `/users`, `/api/profiles/{profile_id}/approve`, and `/api/v2/review/{job_id}/decision`, `/history`.

---

## 4. Running & Testing (`Windows PowerShell`)

```powershell
# Install dependencies (requires Python 3.10+ and Tesseract OCR 5)
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. Start Web Studio (http://127.0.0.1:8000/)
python -m uvicorn server:app --host 127.0.0.1 --port 8000
# or: python run_app.py

# 2. CLI conversion (single PDF or directory of PDFs)
python main.py "path\to\roll.pdf" -o output\roll
python main.py "path\to\folder" -o output\batch --workers 8 --fail-on-unverified

# 3. Human fix of any cell from the CLI (page, card, column; saved in human_edits.json; rewrites the same workbook)
python main.py --edit output\roll 28 12 Name "TEST NAME"
python main.py --edit output\roll 28 12 "House No" "" --mark blank

# 4. Run automated test suite (v3.1.1: 145 passed + 1 opt-in Booth 23 test skipped)
python -m pytest -v
$env:RUN_BOOTH23="1"; python -m pytest tests/test_engine.py -k booth23
```

### Git workflow (Rule 0, see [CLAUDE.md](CLAUDE.md))
- Work on branch `feature/reverify-agent`; merge into `main` only after the owner approves.
- After every file change: `git status`, check the diff, `git add <those files only>`, commit, `git push`; confirm the push before the next edit; stop and report if a push fails.
- Never `git add -A`, never force push.
- Never commit PDFs, Excel files, crops, databases, `run_log.json` or real voter data (also not in tests, docs or comments); use synthetic values.

### Runtime Toggles ([src/config.py](src/config.py), [src/engine/run.py](src/engine/run.py), [src/engine/card_reader.py](src/engine/card_reader.py))
- `TESSERACT_CMD`: Explicit path to `tesseract.exe` if outside standard install locations.
- `PDF2XL_WORKERS`: Override default `min(8, CPUs // 2)` worker process count.
- `PDF2XL_AGENT_SECONDS`: Agent time limit (default `120`); CLI `--agent-seconds N`, `--no-agent`, `--approve-layout`.
- `CROSSCHECK_ALL_NAMES`: Set `1`/`true` to force RapidOCR verification on every name rather than trusting confident clean Tesseract reads (`186s` vs `139s` on Booth 23 in v3.0.0; `0` silent errors on the **50 untuned rows only**, see section 5).
- `ENABLE_AUTH`: Set `true` to enforce RBAC bearer token auth on `/api/v2/*`, `/api/profiles/*`, and `/api/auth/users`.

---

## 5. Measured Performance & Accuracy (`Booth 23` & Unit Suite)

All numbers below come from real runs (i7-13700H, 8 workers, mains power unless noted); none are estimates.

- **Pytest Verification (v3.1.1)**: **`145 passed, 1 skipped`** in 180 s (v3.1.0: 130 passed, 1 skipped; with `RUN_BOOTH23=1` 131 passed in 245 s). v3.1.1 adds `tests/test_human_save_api.py` (save then download, 5 edits survive a restart, any row / blank / unreadable, locked Excel, bad job or card id, JSON errors) and storage / lock / re-run tests in `tests/test_human_edit.py`. New: `tests/test_agent.py` (every trigger, page/crash/layout/count recovery, decision rules, stamp variants, Excel rewrite), `tests/test_human_edit.py`, server tests for the edit and approval endpoints.
- **`Booth 23`, v3.1.0 final** (extract → rescan → agent → export → verify):
  - **Runtime**: **`216.3s`** (extraction 118.6 s + agent 97.2 s); v3.0.0 without the agent took `139s`. One run on a throttled machine took 355 s (agent stopped at its 120 s limit and cleared fewer cells).
  - **Completeness**: **`786` rows** (`750 Active`: `375 Male / 375 Female / 0 Third Gender`, plus `36 Deleted`), `0` missing / repeated serials, all count checks PASS.
  - **Yellow cells**: `272` before the agent → **`215`** after (57 cleared) → verdict `NOT VERIFIED` solely due to unresolved cells. `2` Father cards have a blank (yellow) Father Name: stamped Deleted cards whose relation label the agent confirmed as Father but whose name is unreadable.
- **8 other rolls** (final code): every count check PASS; the agent recovered 8 missing serials in `1 THURPUPALLE`, 2 in `143`, and a misread summary page in `234 CHOWTURU`. Table in [docs/REVERIFY_AGENT.md](docs/REVERIFY_AGENT.md).
- **Agent accuracy**: 100 agent-cleared cells from 9 rolls compared with their cards: **100 / 100 correct** (2 are `PI.` initials where `I`/`l` are the same glyph). Earlier rounds found 11 wrong values (house numbers cut short or with `1`/`8` for `I`/`B`, a dropped hyphen, two spacing errors, one case error); each led to a tighter rule before the final runs. The joint hand check with the owner is pending.
- **Extraction accuracy (v3.0.0 hand check, unchanged)**:
  - `100` rows (seed `2027`), **used to tune the rules**: `878 / 898` cells exact (**`97.8%`**), `20` wrong-but-yellow, `0` wrong-and-not-yellow. Because these rows were used for tuning, this `0` is not an independent measurement.
  - `50` fresh rows (seed `99`): `443 / 449` cells exact (**`98.7%`**), `5` wrong-but-yellow, `1` silent error.
  - `50` fresh rows with `CROSSCHECK_ALL_NAMES=1` (`186s`): `442 / 449` cells exact (**`98.4%`**), `7` yellow, `0` silent errors. **"0 silent errors" was measured on these 50 rows only.**

---

## 6. Supporting & Legacy Modules Kept for Reference

The earlier modules remain in the repository (passing unit/integration tests) as reusable primitives or reference history alongside milestone reports:

- **Shared Primitives Still Used by `v3.1.0`**: [src/config.py](src/config.py), [src/layout_detector.py](src/layout_detector.py), [src/page_classifier.py](src/page_classifier.py), [src/voter_card_detector.py](src/voter_card_detector.py), [src/field_extractor.py](src/field_extractor.py), [src/summary_parser.py](src/summary_parser.py), [src/models.py](src/models.py), [config/labels.json](config/labels.json), [src/security/logging_filter.py](src/security/logging_filter.py), [src/security/auth.py](src/security/auth.py), [src/db/sqlite_store.py](src/db/sqlite_store.py), [src/review/router.py](src/review/router.py).
- **Superseded Extraction / Agent Modules**:
  - Two-pass pipeline: [src/pipeline.py](src/pipeline.py), [src/reverifier.py](src/reverifier.py), [src/excel_exporter.py](src/excel_exporter.py), [src/cross_verifier.py](src/cross_verifier.py), [src/status_detector.py](src/status_detector.py), [src/ocr_engine.py](src/ocr_engine.py), [src/image_preprocessor.py](src/image_preprocessor.py), [src/pdf_processor.py](src/pdf_processor.py).
  - Separate Reverse Cross-Verify Agent (`reverse_verify.py` now points to `main.py`): [src/cross_verifier_agent/](src/cross_verifier_agent/agent.py).
  - Modular Milestone 1–9 reference components: `src/ingestion/`, `src/profiles/` ([config/profiles/eci_ap_eng_v1.json](config/profiles/eci_ap_eng_v1.json)), `src/detection/`, `src/ocr/`, `src/extraction/`, `src/validation/`, `src/export/`, `src/feedback/`, `src/training/`, `src/evaluation/`.
  - Historical reports: `docs/MILESTONE_1_BASELINE.md` through `docs/MILESTONE_9_BATCH_ACCURACY.md`, [docs/REVERSE_CROSS_VERIFICATION_AGENT.md](docs/REVERSE_CROSS_VERIFICATION_AGENT.md), and [docs/SINGLE_RUN_ENGINE.md](docs/SINGLE_RUN_ENGINE.md).

---

## 7. Security, Privacy & Known Limitations

- **Zero External Uploads**: All processing and database storage run offline on localhost.
- **PII Protection**: [`PIIRedactingFilter`](src/security/logging_filter.py) scrubs EPIC IDs, names, and field strings from logger output; [.gitignore](.gitignore) blocks PDFs, crops, SQLite files, and Excel exports (`*.pdf`, `*.xlsx`, `*.xls`, `*.png`, `*.db`, `PDF/`, `uploads/`, `output/`, `jobs_output/`).
- **Known OCR Limits**: Characters occluded beneath heavy dark `DELETED` stamps on ~150 DPI scans, as well as tight house-number look-alikes (`B`/`8`, `C`/`0`, `Q`/`0`, `I`/`1`), can remain genuinely unreadable for both engines and stay flagged yellow for a human fix in the UI. The agent cannot correct a value both engines misread identically when the image gives no contrary sign.
- **Git history**: real voter names/IDs that earlier commits had in tests, docs and comments were replaced with synthetic values on `feature/reverify-agent`; they remain in older commits (removing them needs a history rewrite and force push, which Rule 0 forbids without the owner's decision).
