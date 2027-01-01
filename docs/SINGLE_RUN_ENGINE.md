# Single-Run Engine (`src/engine/`)

One PDF in, one workbook out: `<pdf_name>_voters.xlsx`. Extraction, rescan, the re-verification agent, count
reconciliation and the reverse check of the written workbook all run in one call
(extract → rescan → agent → export → verify; agent: [REVERIFY_AGENT.md](REVERIFY_AGENT.md)):

```python
from src.engine.run import run_single_pdf
res = run_single_pdf("roll.pdf", "output/roll")   # -> output/roll/roll_voters.xlsx + run_log.json + crops/
```

CLI: `python main.py roll.pdf -o output\roll` · Web: `python -m uvicorn server:app` (one Convert button, one Download button).

These rules replace the older ones (7 columns, deleted entries excluded, several downloads).

## Output

**Sheet `Voters`** — one row for every printed serial, additions and deleted entries included, in page/card order:

`Serial No | Voter ID | Name | Father Name | House No | Age | Gender | Other Relation | Status`

- `Status` is `Active` or `Deleted` (deletion badge E/S/R/M/Q in the serial box; stamp strokes are a secondary signal).
- `Father Name` is filled only on cards whose label says Father. Husband / Mother / Other cards leave it blank
  and write e.g. `Husband: <name>` in `Other Relation`. A father's name is never taken from other voters.
- `Voter ID` and `House No` are stored as text. Names are kept exactly as printed (case, dots, spaces).
- Every unresolved cell is yellow. A card that cannot be read at all still gets a row, fully yellow.

**Sheet `Check`** — verdict, the first-page and summary-page figures as read, every check (expected /
extracted / PASS-FAIL), the reopened-workbook check, and the list of unresolved cells with all OCR reads.

`VERIFIED` requires all of: total rows = end serial − start serial + 1, Active rows = net total, Active
male/female/third = printed figures, no missing or repeated serials, no duplicate Voter ID among Active rows,
summary page consistent with the first page, reopened workbook identical to the extraction, and **zero**
unresolved cells. Anything else is `NOT VERIFIED`, with the missing serials and failing checks listed.
Counts are never hardcoded, rows are never invented, statuses are never changed to force a match.

Logs stay internal as JSON (`run_log.json`: timings, per-page classification, every cell's reads and how it
was resolved, rescans, unresolved cells).

## Stages

| Stage | What happens | Where |
|---|---|---|
| Page load | Each page's embedded scan is decoded at native size (Booth 23: 1224×1732 ≈150 DPI). Only small crops are upscaled. Pages without one full-page scan are rendered at ~1700 px wide. | `pages.py` |
| Deskew | Skew from long horizontal rules only (ms per page). | `pages.py` |
| Detect + classify | Card borders detected **once per page**; page type from the header. | `worker.py` (reuses `LayoutDetector`, `PageClassifier`) |
| Read | All card crops of a page are stacked into one image per zone type → **one Tesseract call** per zone per page. RapidOCR **recognition-only** (no text detection) reads every serial and Voter ID. | `card_reader.py`, `ocr.py` |
| Re-read flagged cells | Only cells that fail a check or have low confidence are re-read, in batched rounds (RapidOCR word-by-word → Tesseract with a whitelist → variants), stopping as soon as two valid reads agree. | `card_reader.py` |
| Deleted cards | Stamp strokes (long straight lines at the stamp's own angle) are removed and inpainted, then the card is read fully; every field needs two agreeing reads. | `card_reader.py` |
| Reconcile | First page: start/end serial, M/F/TG, net total (accepted only if two OCR variants agree and the table arithmetic holds). Summary page cross-check. | `cover.py`, `reconcile.py` |
| Rescan | Pages holding missing/repeated/unreadable serials are re-processed (looser card detector, rotation). | `run.py` |
| Agent | Rule-based re-reading of everything still failing, with new methods; accepted only when both engines agree on a new crop (max 5 attempts per cell, 120 s). | `agent.py` |
| Write + reverse check | Workbook written, reopened with openpyxl and compared cell by cell; rewritten if it differs. | `excel.py`, `run.py` |
| Human fix | A typed value for a yellow cell is validated, recorded as human-edited; checks re-run, same workbook rewritten. | `human.py` |

Pages run in a `ProcessPoolExecutor` (default `min(8, cpus/2)` workers, `PDF2XL_WORKERS` overrides); every
native library is pinned to one thread per worker (`OMP_THREAD_LIMIT=1`, `OMP_NUM_THREADS=1`,
`cv2.setNumThreads(1)`), and OCR engines load once per worker.

## When is a value accepted?

- **Two engines agree**: Tesseract and RapidOCR produce the same valid value, and no *other* valid value was read
  twice. Two Tesseract reads are never enough (they share blind spots: this font's `I` becomes `!`, some spaces
  are dropped).
- **Single clean read** (name / relation name / age / gender only): Tesseract confidence ≥ 80, valid characters,
  no ink beyond the read text, spacing identical to the measured gaps, no lowercase `i`/`l`. Never for Voter ID,
  serial or house number, never on deleted cards. `CROSSCHECK_ALL_NAMES=1` also disables it for names.
- **Names — letters from both engines, spaces from the image**: words are split on measured ink gaps
  (Booth 23: letter gaps 1–2 px, word spaces 3–6 px at native resolution). ≥4 px is a space; 3 px is a space
  unless the next word starts with a dot. A dot is read with the word before it; a space goes *before* the dot
  only if the letter→dot gap is ≥4 px (`R .TESTMURTI` is 5|1 px, `P.SAMPLAIAH` 2|1 px). If a line read sees a
  space where the image shows no split, the spacing is ambiguous and nothing is accepted.
- **A word read is discarded** when the image shows a dot at either end that the read lacks, or more separate
  glyphs than the read has letters (a dropped letter: `EXAMPLEPALL` for `EXAMPLEPALLI`).
- **Bare strokes**: `I`, `l`, `1`, `|`, `!` are the same vertical bar in this font. Both engines must see a bar
  there and one must read a letter; `I` vs `l` is decided only inside an all-capitals word (`PI.` not `Pl.`).
- **Gender**: a read within one letter of exactly one of `Male` / `Female` / `Third Gender` (and further from the
  others) counts as that word. When a stamp hides the "Gender" label, the last word of the age line is used.
- **Age**: RapidOCR from two image variants plus a Tesseract read of the same length that agrees on every
  digit it produced (`&5` vs `55`), with no Tesseract read giving a different valid age.
- **Serial**: RapidOCR from two image variants, confirmed only if it is exactly previous + 1 and next − 1 of
  neighbours confirmed by both engines (counted separately as `serials_confirmed_by_sequence`; 5 on Booth 23).

Everything else stays unresolved (yellow) — the output never guesses.

## Results on Booth 23 (i7-13700H, 8 workers)

- 139 s (CLI), 141 s through the web UI; old pipeline 1404–1666 s.
- 786 rows = 750 Active (375 M / 375 F / 0 TG) + 36 Deleted; serials complete; all count checks PASS.
- 272 yellow cells (158 in the 36 stamped Deleted rows, 114 in 94 Active rows) → `NOT VERIFIED`.
- Hand check: 100 rows (used for tuning, so not independent) 878/898 cells = 97.8 %, 0 silent errors; 50 fresh rows
  443/449 = 98.7 %, 1 silent error. With `CROSSCHECK_ALL_NAMES=1`: 186 s, 0 silent errors on the 50 fresh rows
  (the only untuned sample).
- These are v3.0.0 figures (no agent). v3.1.0 results are in [REVERIFY_AGENT.md](REVERIFY_AGENT.md).
- Known limits: words under the DELETED stamp are often unreadable for both engines at ~150 DPI (left yellow);
  house-number suffixes `B`/`8`, `C`/`0`, `Q`/`0`, `I`/`1` and some 5/6/8 digits are genuinely ambiguous at this
  resolution (left yellow).

## Causes found while profiling the previous pipeline (Booth 23)

Slowness:
1. Step 2 re-verified every active row at 400 DPI: 1177 s of the 1404 s run (84%).
2. Every page was re-rasterised at 300 DPI and again at 400 DPI (2–2.7× upscale of a ~150 DPI scan).
3. Skew estimation ran a 0.1° Hough transform over all text edges: 0.3–3 s per page.
4. One Tesseract process per crop (0.2–0.4 s start-up on Windows), several per card.
5. RapidOCR ran full text detection on crops (2–4 s per call) behind a global lock, serialising threads.
6. The reverse-verify agent was a separate 765 s pass that rendered and detected pages again.

Errors:
1. The label regex consumed `| ! . #` after `Name:` — exactly how OCR renders an initial `I`/`I.` — so
   initials such as `PI.` / `I.` were stripped. The agent's normaliser also stripped a trailing `|`.
2. RapidOCR drops one of two identical adjacent characters when a crop is dense (CTC collapse:
   `ABC1233550` → `ABC123350`) and sometimes a trailing thin `I`.
3. Spaces were re-inserted from RapidOCR character boxes and were often dropped (`SITARAE`).
4. Two Tesseract variants agreeing counted as consensus, though both miss the same spaces and `I`s.
5. Value crops started where OCR *thought* the label ended, so they often included the colon
   (`: 5` read as `6`, `: C` as `et C`).
6. The Otsu "adaptive" variant fills digit counters (`55` → `65`).
7. Stamp removal (thick strokes at 2×) erased text; deleted rows were excluded from the workbook anyway.
8. Missing serials were inferred from neighbours (invented values).

Fixes are in `src/field_extractor.py` (separators), `src/cross_verifier_agent/cell_reader.py` (normaliser) and the
new engine (image-located colon, horizontal stretch ×1.6 for digit strings, gap-measured spacing, cross-engine
agreement, gamma instead of Otsu, angle-specific stamp removal, no inference).

## Tests

`python -m pytest` — engine rules in `tests/test_engine.py`, API in `tests/test_server.py`.
`RUN_BOOTH23=1 python -m pytest tests/test_engine.py -k booth23` runs the full Booth 23 check (counts taken from
its first page, never hardcoded; asserts < 300 s).

## Legacy modules

`src/pipeline.py`, `src/reverifier.py`, `src/excel_exporter.py` and `src/cross_verifier_agent/` (the old two-pass
pipeline, 7-column workbook and separate agent) are no longer used by the UI or CLI. They remain importable, with
their own unit tests, for reference.
