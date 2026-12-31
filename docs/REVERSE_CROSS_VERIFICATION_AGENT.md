# Reverse Cross-Verification Agent

A controlled Python verification loop (`Steps 1-5`) that takes any electoral roll source PDF, current Excel output, and extraction report, re-reads missing, blank, suspect, or mismatched records directly from original PDF pages, enforces strict multi-read agreement rules, and outputs verified workbooks without guessing or overwriting human-confirmed cells.

## Architecture & Module Layout

- `src/cross_verifier_agent/models.py`: Pydantic-free dataclasses and enums for work-list items, problem categories, attempts, change logs, human queue items, reconciliation metrics, and agent results.
- `src/cross_verifier_agent/worklist.py`: Step 1 work-list builder (`build_work_list`) comparing current Excel rows against summary expectations, serial sequences, duplicate EPICs, blank/invalid/highlighted cells, and low-card pages (while suppressing false alarms on section-break pages when Mother/Additions totals close).
- `src/cross_verifier_agent/tools.py`: Fixed agent toolbelt (`CrossVerificationTools`) exposing `get_work_list`, `render_page`, `classify_page`, `detect_cards`, `crop_zone` (including widened border-erased `serial_wide` / `epic_wide` and targeted field strips), `run_ocr` (Tesseract + PaddleOCR with height-normalized preprocessing variants), `ask_vision_model`, and `validate`.
- `src/cross_verifier_agent/recovery.py`: Step 2 missing/rotated page and missing voter-card grid recovery (`run_page_and_card_recovery`).
- `src/cross_verifier_agent/cell_reader.py`: Step 3 controlled cell re-reading loop (`run_cell_reverification_loop`) opening original PDF pages (up to `max_attempts=5`) with dynamic point-width DPI scaling, page-ordinal serial plausibility guards, strict `>= 2` agreeing valid reads gating, human-lock respect (`KEPT_HUMAN`), and JSON resume checkpointing (`reverse_verify_checkpoint.json`).
- `src/cross_verifier_agent/vlm_benchmark.py`: Step 4 local VLM Keep/Reject benchmark evaluator (`evaluate_step4_vision_model`, `detect_local_ollama_vision_models`).
- `src/cross_verifier_agent/agent.py`: Step 5 orchestrator (`ReverseCrossVerificationAgent`), reopened `openpyxl` reconciliation (`reconcile_reopened_excel`), and multi-sheet `verification_report.xlsx` + 7-column `voters_verified.xlsx` exporter.
- `reverse_verify.py`: Standalone CLI runner supporting resume checkpoints and batch/single PDF verification.
- `server.py`, `static/index.html`, `static/app.js`: FastAPI routes (`POST /api/reverse-verify/{job_id}`, `GET /api/download/{job_id}/voters_verified`), human-lock preservation in `save_edited_records`, and Review Studio controls (`Run Reverse Cross-Verify Agent`, `Download voters_verified.xlsx`).

## Core Rules Enforced

1. **Strict Multi-Read Consensus**: A cell is updated only when at least two independent validated reads agree and pass field validation. Any vision-model candidate must also agree with at least one OCR read.
2. **Original PDF Evidence**: Re-reading always renders directly from the source PDF page rather than relying solely on previously saved crops.
3. **Human Lock Protection**: Cells previously confirmed or corrected by a human reviewer are never overwritten (`KEPT_HUMAN`).
4. **Non-Father Relation Integrity**: `Father Name` stays blank when the printed relation label is `Husband`, `Mother`, or `Other` (`not applicable`, excluded from missing-cell defects).
5. **Conservative Status Reporting**: Output workbooks are labeled `NOT VERIFIED` whenever any check, page discrepancy, summary mismatch, missing serial, or human-queue item remains unresolved.
6. **Zero External Data Leakage**: Processing stays 100% local; PDFs, crops, SQLite files, and Excel exports remain excluded from Git.

## Build Order Results (Steps 1-5)

### Step 1: Work List Construction
- Verified via `tests/test_cross_agent_step1.py`.
- Live audit on `Booth 23` (`ca6ac5c6`): identified `8` blank cells, `205` highlighted yellow cells, `9` missing serials (`[111, 112, 175, 380, 441, 523, 547, 656, 684]`), and work-list buckets `Cell blank or invalid: 209`, `Serial number missing: 9`, `Counts differ from summary: 2`.
- Live audit on `6 ONTILLU HARIJANA WADA.pdf`: identified `missing_ser=[779]`, `out_range=[7719]`, and `Cell blank or invalid: 12`.

### Step 2: Page & Card Grid Recovery
- Verified via `tests/test_cross_agent_step2.py`: detects and corrects 90-degree rotated pages and recovers missing voter cards from page grid geometry.

### Step 3: Cell Re-Reading Loop & Checkpointing
- Verified via `tests/test_cross_agent_step3.py`: enforces the 5-attempt escalation ladder, human-lock skip, non-Father rule, and resumable JSON checkpoints.

### Step 4: Vision Model Gate (Keep/Reject)
- Evaluated local Ollama/HuggingFace hardware availability (`detect_local_ollama_vision_models`: `[]`, `has_local_vlm_provider`: `False`, `torch 2.8.0+cpu`).
- **Verdict**: `REJECT` in local environment (kept disabled when no local VLM weights are installed; benchmarked for `KEEP` vs `REJECT` semantics in `tests/test_cross_agent_step4.py` requiring higher resolution with `0` added errors).

### Step 5: Reopened Excel Verification & Multi-PDF Evaluation
- Verified end-to-end via `tests/test_cross_agent_step5_e2e.py`.
- Executed across all 7 real reference electoral roll PDFs:

| Roll Document | Missing Serials (Before -> After) | Blank Cells (Before -> After) | Logged Agent Updates (Strict `old != new`) | Human Queue | Status & Key Checks |
|---|---:|---:|---:|---:|---|
| `Booth 23` (`ca6ac5c6`) | `9 -> 2` (`656, 684` left) | `8 -> 6` | `72` (`49`) | `135` | `NOT VERIFIED`; EPIC `PASS` (`0` invalid / `0` dup), Age `0` invalid, Gender `8` invalid, Net `M=368/F=374` vs `375/375` |
| `6 ONTILLU HARIJANA WADA.pdf` | `1 -> 0` | `0 -> 0` | `9` (`8`) | `3` | `NOT VERIFIED`; Failing pages `[5, 13, 32]`; Serial `PASS` (`1..798`), Summary `PASS` |
| `48 KOMARAGUNTA 2.pdf` | `0 -> 0` | `0 -> 0` | `20` (`17`) | `21` | `NOT VERIFIED`; Serial / EPIC / Age / Gender / Summary `ALL PASS` |
| `1 THURPUPALLE.pdf` | `0 -> 0` | `0 -> 0` | `8` (`8`) | `7` | `NOT VERIFIED`; Serial / EPIC / Age / Gender / Summary `ALL PASS` |
| `100 KARVETINAGARAM 7.pdf` | - | - | `10` (`10`) | `2` | `NOT VERIFIED`; Failing pages `[3]` |
| `143 Nishankadurgam.pdf` | - | - | `6` (`6`) | `1` | `NOT VERIFIED`; Failing pages `[3]` |
| `234 CHOWTURU.pdf` | - | - | `3` (`3`) | `2` | `NOT VERIFIED`; Failing pages `[3]` |
| **Total Across 7 PDFs** | - | - | **`128` (`101`)** | **`171`** | Clean partial recovery with explicit human escalation |

## 100-Cell Visual Hand-Check Audit

All `100` strictly changed cells (`old != new`, items `#001-#100`) were rendered with their original PDF card crops across 10 contact sheets (`sheet_01.png` to `sheet_10.png`) and inspected cell-by-cell against the printed card image:

- **Sheets 1-5 (`#001-#050`)**: **`38 / 50` (`76.0%`)** strictly exact, `12` wrong (`#008, #018, #021, #022, #023, #026, #027, #031, #033, #037, #038, #045`).
- **Sheets 6-10 (`#051-#100`)**: **`35 / 50` (`70.0%`)** strictly exact, `15` wrong (`#057, #062, #063, #067, #074, #075, #079, #084, #086, #087, #088, #090, #091, #094, #095`).
- **Combined 100-Cell Result**: **`73 / 100` (`73.0%`) strictly exact**, **`27` residual errors**.

### Field & Error Breakdown
- **High-Reliability Gains Observed**:
  - Recovered Serial Numbers (`#001-#007`, `#050`): **`8 / 8` (`100%`)** exact.
  - Corrected EPIC IDs on Sheets 1-5 (`#014, #019, #028, #029, #035, #046, #047`): **`7 / 7` (`100%`)** exact.
  - Corrected Gender values on Sheets 1-5 (`#013, #016, #020, #024, #025, #030, #034, #041`): **`8 / 8` (`100%`)** exact.
  - Filled Blank cells on Sheets 1-5 (`#032, #039`): **`2 / 2` (`100%`)** exact.
- **27 Residual Error Causes**:
  - Indian surname initial (`PI.` / `I`) stripped or altered: `13`
  - Whitespace or trailing character drop: `5`
  - Low-resolution scan `Age` single-digit truncation (`587x831` sources): `3`
  - Low-resolution scan `House No` slash/digit corruption: `3`
  - Inline field label leak (`Fathers`): `1`
  - Character confusion (`D -> O`): `1`
  - Character confusion (`J -> d`): `1`

## Running CLI & Web Studio

```powershell
# Standalone CLI (with checkpoint resume support)
python reverse_verify.py --pdf "path\to\roll.pdf" --excel "path\to\voters.xlsx" --report "path\to\report.xlsx" --output-dir "output\verified_run" --resume

# Start FastAPI Review Studio server
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```
