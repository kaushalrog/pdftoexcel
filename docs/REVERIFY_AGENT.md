# Re-verification agent (`src/engine/agent.py`, v3.1.0)

A rule-based loop that runs inside `run_single_pdf` after extraction and rescan, before the workbook is written:

```
extract -> rescan -> agent -> export -> verify      (then, optionally, human edits -> export -> verify)
```

No LLM decides any value. The agent only re-reads what failed, with methods the extraction did not use, and accepts a
value only when Tesseract and RapidOCR agree on the same new crop and every validation passes. It reuses `src/engine`
(page loading, card crops, field parsing, `derive_row`); the old `src/cross_verifier_agent` is not used.

## Triggers and actions

`build_work_list()` turns what the run left behind into tasks (`Task(trigger, scope, page, card_index, column)`):

| Trigger | Detected by | Agent action |
|---|---|---|
| `counts_unreadable` | first-page counts not found; summary net counts missing; summary arithmetic wrong or a summary check FAILs | New crops/zooms of the first page (table lines removed, one Tesseract pass per image, so two votes = two images) and of the summary page (1.5x/2.5x/3x/gamma). A summary read must be self-consistent; a first-page read must equal the summary page when that is readable |
| `unknown_page` | page class UNKNOWN and no cards | Edge-Hough deskew, rotate 90/180/270, reclassify (`process_page(mode="agent_rotate")`) |
| `worker_crashed` | a page worker raised or its process died (`_run_pages` records an ERROR page) | Retry that page alone in its own single-worker process; then with the rescan detector |
| `fewer_cards` | an empty grid slot before the last card of a page | New detection settings (binarisation 185/215/230, border support 0.55-0.60) + grid-slot rebuild (`agent_detect`) |
| `serial_missing_or_repeated` | missing / repeated serials | Re-read that page and its voter-page neighbours (`agent_detect`), then re-read the serial cells |
| `engines_disagree` | a cell whose reads disagree | Re-read the field with new crops |
| `blank_or_invalid` | no valid read, label not found, Father card without a name | Wider crop, higher zoom, single-line Tesseract, gamma |
| `stamp_covers_text` | unresolved cell on a Deleted / stamped card | Four stamp-removal variants, then a wide crop |
| `duplicate_active_voter_id` | same Voter ID on two Active rows | Re-read both cards' Voter ID |
| `excel_differs` | reopened workbook differs | Rewrite and verify again (up to 2 rewrites, `export_workbook`) |
| `unknown_layout` | no first-page counts and no page with voter cards | Stop this file: nothing is exported; sample page images are saved for approval (`--approve-layout` / `POST /api/approve/{job_id}`) |

A page re-read is kept only if it is better: no crash, more cards or fewer missing/repeated serials, never worse.

## Re-read methods (up to 5 per cell, in this order)

| Cause | Methods |
|---|---|
| engines disagree | `ag_pad` (3 px taller crop), `ag_zoom2` (2x Lanczos + unsharp), `ag_psm7` (one single-line Tesseract call per crop, not stacked), `ag_contrast` (2-98 % stretch), `ag_light` (gamma 0.6) |
| blank / invalid | `ag_wide`, `ag_zoom2`, `ag_psm7`, `ag_light`, `ag_contrast` |
| stamp over text | `ag_stamp_k13`, `ag_stamp_k25`, `ag_stamp_ns`, `ag_stamp_angles` (opening length / angle spread / mask dilation / inpainting differ from the extraction's), `ag_wide` |
| serial, duplicate Voter ID | `ag_psm7`, `ag_pad`, `ag_zoom2`, `ag_contrast`, `ag_thin` |

Methods already present in a cell's reads (`run_log.json`) are skipped. Names are split into words on the native crop
(gap measurement needs native pixels); pixel variants are applied to the word crops. For stamp variants the card is
cleaned and re-parsed, so a label hidden by the stamp can be found; the extraction's field positions are used otherwise.
Stacked Tesseract read a printed `513` as `913` on every variant; alone (`ag_psm7`) it reads `513`.

## Decision rules (`decide`, `_name_value`, `glyph_problem`)

- Both engines must produce the same valid value from **this attempt's crop**. Two reads of one engine never count.
- Reject if another valid value was read by both engines earlier, or read twice earlier (reads from the agent's own
  earlier attempts count as earlier reads).
- A value the extraction already confirmed (re-read because of a repeat) can be confirmed, never replaced.
- Serials: outside the first page's start..end range, or already confirmed on another card, is not a valid read.
- Names (stricter than extraction): every valid read of the attempt has exactly the same letters; no read with those
  letters (earlier or now) shows a space the value lacks or differs only in letter case; every Tesseract line read with
  those letters has exactly the value's spacing; the image split agrees; the `I`/`l` stroke rule is never used.
- House numbers / ages: the crop (and, for stamp variants, the same place in the normal stamp-cleaned image) must not
  show more letter-sized glyphs or hyphens than the value has; a house number may not end in `1`/`I`/`l` where the
  image shows a bare bar.
- A relation label found only in a stamp variant is used only if RapidOCR reads the same label on the same line.
- Maximum 5 attempts per cell; then it stays yellow and every reading is kept in the cell's reads (Check sheet).
- Never guess, never copy between rows. A Voter ID confirmed on a Deleted row and an Active row is listed as a
  suggestion in the Check sheet only.
- Never touch a human-edited cell (`card["human_edits"]`; `derive_row` also gives human edits precedence).

## Limits

- Time limit: 120 s by default (`PDF2XL_AGENT_SECONDS`, `run_single_pdf(agent_seconds=...)`, `main.py --agent-seconds`).
  Checked before every batch; on expiry the rest is logged as "not tried: agent time limit" and the run continues.
  On a slow or throttled machine the agent therefore clears fewer cells.
- `--no-agent` / `use_agent=False` skips it.

## Log format (`run_log.json` -> `agent_log`)

```
time_limit_s, elapsed_s, stopped ("" | "time_limit" | "unknown_layout"), work_list_summary {trigger: n},
work_list   [ {trigger, scope, page, card_index, column, detail, action, attempts:[{method, reads, result}]} ],
counts      [ {page, what, variants|votes, result} ],
pages_replaced [ {page, trigger, note} ],
updates     [ {page, card_index, card_id, serial, column, trigger, old_value, new_value, method, crop, attempts} ],
confirmed   [ same, value confirmed ],  unresolved [ same + readings ],
relation_types [ {page, card_index, tess, rapid, method, accepted} ], excel_rewrites [ {attempt, problems} ],
cell_seconds_by_page, samples (unknown layout)
```

`crop` is the PNG the value was accepted from (`agent_crops/pPPP_cCC_<field>_<method>.png`).

## Human fix (`src/engine/human.py`)

In the web UI every yellow cell has an input beside the card crop, and **Edit any row** opens all 9 values of any row;
**Save** posts `POST /api/edit/{job_id}` (`{"edits": [{page, card, column, value, mark}]}`, rows by page and card).
Each value is validated (Voter ID format, age 18-120, gender, `Husband: NAME` in Other Relation); `mark` can say the
card prints nothing (`blank`) or the cell is `unreadable` (stays yellow). The edit is saved to `human_edits.json` in the
job folder first, then reconciliation runs again and the same workbook is rewritten (temp file, reopened, replaced).
If Excel has the file open the edit is kept and the UI offers **Retry**. A later extraction/agent run in the same folder
re-applies the saved edits. CLI: `python main.py --edit OUT_DIR PAGE CARD COLUMN VALUE [--mark blank|unreadable]`.
`VERIFIED` only when no yellow cell remains and every check passes. Storage and API details: `PROJECT_KT.md`, section 3.

## Results

### Booth 23 per step (786 rows = 750 Active + 36 Deleted in every run; all count checks PASS)

| Step | Time | Yellow | Note |
|---|---|---|---|
| 1 Baseline (v3.0.0 code) | 271.7 s | 272 | on battery (v3.0.0 took 139 s on mains power) |
| 2 Work list, agent wired in | 133.6 s | 272 | agent only lists tasks |
| 3 Page / card / serial / count recovery | 233.0 s | 272 | no page-level failures on Booth 23; power reconnected mid-run |
| 4 Field re-reading | agent 82.7 s | 210 | agent-only replay on the step-3 state, not a full run |
| 5 Stamped deleted cards | 209.6 s | 184 | full run (agent 88.0 s) |
| 6 Human edit in the UI | 213.5 s | 184 -> 183 | web run; one edit saved, workbook rewritten and re-verified |
| Final (after hand-check tightening) | **216.3 s** | **215** | extraction 118.6 s + agent 97.2 s; 57 cells cleared |

Each hand-check round tightened the rules (see Hand check), so the final agent clears fewer cells than at step 5,
but none of the 100 checked cells is wrong. A run on a throttled machine took 355 s (agent stopped at its time limit).

### Other rolls (final code)

| Roll | Pages | Rows = Active + Deleted | Yellow before -> after agent | Time (agent) | Other checks |
|---|---|---|---|---|---|
| 1 THURPUPALLE | 28 | 640 = 638 + 2 | 26 -> 10 | 135.6 s (35.4 s) | 8 missing serials recovered (Tesseract misread 5 as 9) |
| 234 CHOWTURU | 15 | 263 = 262 + 1 | 10 -> 7 | 64.7 s (26.6 s) | summary page re-read: mother roll 295 -> 255, all summary checks PASS |
| 143 Nishankadurgam | 13 | 248 = 248 + 0 | 6 -> 1 | 62.1 s (18.8 s) | 2 missing serials recovered |
| 125 JANDLAPENTA | 16 | 339 = 338 + 1 | 12 -> 9 | 82.1 s (24.0 s) | |
| 61 PATHAGUNTA 2 | 16 | 346 = 343 + 3 | 21 -> 16 | 61.7 s (13.5 s) | |
| 69 RENTALA CHENU 2 | 20 | 447 = 446 + 1 | 19 -> 17 | 77.3 s (14.7 s) | |
| 161 MUDDIKUPPAM 1 | 20 | 488 = 488 + 0 | 14 -> 9 | 72.8 s (10.9 s) | |
| 136 Kollagunta | 20 | 430 = 430 + 0 | 15 -> 11 | 90.0 s (25.0 s) | |

All rolls: every count check PASS; verdict NOT VERIFIED only because yellow cells remain.

### Hand check of agent-cleared cells

Every cleared cell was compared with its crop and card:
- First round (Booth 23, 88 cells): 7 wrong, all house numbers (`5-78/I` -> `5-78/1` twice, `6-18B` -> `6-188`, and four
  stamp-covered numbers cut short, e.g. `4-23` -> `4`). Rules added: glyph count, bare bar, read-twice.
- Second round (63 + 20 cells): 2 wrong (`5-2?` -> `52`, `Y .NAME` -> `Y . NAME`). Rules added: hyphen count,
  Tesseract line spacing.
- Third round (12 cells): 2 wrong (dropped space, lowercase for a printed capital). Rules added: case dispute,
  earlier-attempt reads.
- Final code, 100 cleared cells from 9 rolls: **100 / 100 correct** by this check (2 of them are `PI.` initials, where
  `I` and `l` are the same bar in this font and the project convention reads `I`). Pending: the joint hand check with
  the owner (`output/profile/agent_handcheck_100.html`, local only because it contains voter data).

Known limits: text under the DELETED stamp is often unreadable for both engines at ~150 DPI and stays yellow; the agent
cannot fix a cell both engines misread the same way when the image gives no contrary sign.
