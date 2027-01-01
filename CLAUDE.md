# CLAUDE.md — working rules for this repo

## Rule 0: push every change before continuing

- Work on branch `feature/reverify-agent`. Merge into the default branch (`main`) only at the end, after the
  owner approves.
- After EVERY file change, even one line: `git status`, check the diff, `git add <those files only>`, commit,
  `git push`.
- Confirm the push succeeded before the next edit. If a push fails, stop and tell the owner.
- Never use `git add -A` (or `git add .`) and never force push.
- Never commit PDFs, Excel files, crops, databases, `run_log.json` or any real voter data — also not in tests,
  docs or code comments. Use synthetic values (e.g. `ABC1234567`, `TEST NAME`) in examples.

## Product rules (v3 single-run engine, `src/engine/`)

- One download: `<pdf_name>_voters.xlsx` with sheet `Voters` (Serial No | Voter ID | Name | Father Name |
  House No | Age | Gender | Other Relation | Status) and sheet `Check`.
- Deleted voters are included (Status = Deleted). Father Name only for Father cards.
- All processing is local. No LLM decides values; a value is accepted only when Tesseract and RapidOCR agree
  and validation passes. Never guess, never invent rows, never hardcode counts, never overwrite a human edit.
