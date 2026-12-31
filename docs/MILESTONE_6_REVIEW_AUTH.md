# Milestone 6: Human Review UI, Role-Based Auth, and Learning Feedback Store

## Components Implemented
- **Role-Based Auth (`src/security/auth.py`)**: PBKDF2-SHA256 password hashing with per-user salts, SQLite bearer session store with expiry, and `require_user(min_role=...)` enforcing `'viewer'`, `'reviewer'`, and `'admin'` permissions across `/api/auth/*`, `/api/profiles/*/approve`, and `/api/v2/review/*` (`ENABLE_AUTH=true` strictly blocks unauthenticated/under-privileged access with HTTP 401/403).
- **Review Decisions & Excel Synchronization (`src/review/review_service.py`, `src/review/router.py`)**: Supports `EDIT_APPROVE`, `APPROVE`, `REJECT` (keeps cell highlighted yellow and unresolved `NEEDS_REVIEW`), and `UNREADABLE` (clears uncertain text cleanly without guessing and leaves unresolved `MISSING`), atomically updating both SQLite and reopened `voters.xlsx` with round-trip verification.
- **Correction Feedback Capture & PDF-Level Split (`src/feedback/correction_store.py`)**: Saves every review decision alongside copied crop PNG, engine predictions, original prediction, corrected value, language, script, reviewer, timestamp, and deterministic PDF SHA-256 `70% train / 15% val / 15% test` assignment (locking hand-checked test hashes strictly out of training).

## Verification Results
- **Automated Tests (`pytest -v`)**: **45 / 45 passed in `17.66s`**, verifying 401 unauthenticated / 403 viewer role blocks, live Excel + SQLite update & round-trip verify on `EDIT_APPROVE`, unresolved status retention on `UNREADABLE`, and zero-leakage PDF split capture.
