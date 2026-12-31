# Milestone 2: Batch Intake, Page Audit, SQLite Resume, and Versioned Layout Profiles

## Components Implemented
- **`SQLiteStore` (`src/db/sqlite_store.py`)**: Persistent SQLite (`WAL` mode) storage for `batches`, `jobs`, `pages`, and `layout_profiles`, supporting SHA-256 duplicate detection, page-level `DONE`/`PENDING`/`FAILED` checkpoints for resume, job cancellation, and bounded automatic retries (`max_retries=2`).
- **`LayoutProfileManager` (`src/profiles/profile_manager.py`, seed profile `config/profiles/eci_ap_eng_v1.json`)**: Structural fingerprinting (page aspect ratio, column layout, card aspect ratio, script detection, header keywords) and versioned profiles. Unrecognized layouts never auto-run: the manager proposes an unapproved profile (`approved=False`), exports visual sample preview crops for human inspection, sets job status `AWAITING_PROFILE_APPROVAL`, and runs only after explicit profile approval (`approve_profile`).
- **`PageAuditor` (`src/ingestion/page_auditor.py`)**: Accounts for every page (`COVER`, `MAPS_PHOTOS`, `VOTER_GRID`, `ADDITIONS`, `DELETIONS`, `CORRECTIONS`, `SUMMARY`, `UNKNOWN`), selects `IMAGE_OCR` vs `EMBEDDED_TEXT_VERIFIED` by verifying fonts and comparing sample OCR overlap (rejecting `GlyphLessFont`), computes canonical image SHA-256 hashes (duplicate page detection), sharpness/ink density (blank & damaged page detection), rotation/skew metrics, and printed metadata (`Constituency`, `Part No`, `Section Name`, printed page numbers).
- **`BatchIntakeManager` (`src/ingestion/intake.py`)**: Isolates per-file and per-page failures so one corrupt/unapproved PDF does not abort a batch.

## Verification Results
- **Automated Tests (`pytest -v`)**: **36 / 36 passed in `16.10s`**, verifying SHA-256 dedupe, batch failure isolation, bounded retries, cancel, page resume skipping completed pages, unapproved layout gating + explicit approval unlock, and page anomaly detection (`duplicate`, `out_of_order`, `rotated`, `blank`, `unknown`).
- **4-PDF Batch Page Audit (91 Real Pages Total)**:
  - `234 CHOWTURU.pdf`: `15/15` pages accounted (`AUDITED`, `eci_ap_eng_3col v1.0.0`, `IMAGE_OCR`, `0` anomalies)
  - `143 Mandal Parishad Primary School, Nishankadurgam.pdf`: `13/13` pages accounted (`AUDITED`, `eci_ap_eng_3col v1.0.0`, `IMAGE_OCR`, `0` anomalies)
  - `100 KARVETINAGARAM 7.pdf`: `29/29` pages accounted (`AUDITED`, `eci_ap_eng_3col v1.0.0`, `IMAGE_OCR`, `0` anomalies)
  - `Booth 23 KAVURUVARIPALLE.pdf`: `34/34` pages accounted (`AUDITED`, `eci_ap_eng_3col v1.0.0`, `IMAGE_OCR`, `0` anomalies)
