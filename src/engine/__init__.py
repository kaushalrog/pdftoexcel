"""Single-run extraction engine: one PDF in, one `<pdf_name>_voters.xlsx` out.

Stages (each timed): native page load -> card detection (once per page, cached) ->
stacked Tesseract OCR + RapidOCR recognition-only cross-checks -> targeted re-reads of
flagged cells -> count reconciliation against the cover page and summary page ->
rescan of pages/serials that do not reconcile -> Excel ("Voters" + "Check") -> reopen and
verify the written workbook.

Entry point: `src.engine.run.run_single_pdf`.
"""
