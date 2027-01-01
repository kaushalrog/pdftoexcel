# Re-verification agent (`src/engine/agent.py`, v3.1.0)

Rule-based loop that runs after extraction and rescan, before the workbook is written. No LLM decides any value.

## Baseline before the agent (Booth 23, branch `feature/reverify-agent`, step 1)

Run on battery power (CPU throttled): 271.7 s. The same code took 139 s on mains power in v3.0.0.
All count checks PASS; 272 yellow cells (114 in Active rows, 158 in the 36 Deleted rows) → `NOT VERIFIED`.

Yellow cells by cause (from `run_log.json`):

| Cause | Active | Deleted | Total |
|---|---|---|---|
| Only Tesseract gave a valid read (RapidOCR read missing or invalid) | 37 | 52 | 89 |
| Engines give different values | 36 | 35 | 71 |
| No valid read from either engine | 5 | 33 | 38 |
| Label not found (DELETED stamp over the label, or crop) | 0 | 30 | 30 |
| Engines agree, but a competing value or the spacing rule rejected it | 18 | 0 | 18 |
| Engines differ only in spaces / dots / `I`-strokes | 17 | 0 | 17 |
| Only RapidOCR gave a valid read | 1 | 8 | 9 |
| **Total** | **114** | **158** | **272** |

By column: Name 75, House No 68, Father Name 48, Gender 30, Other Relation 23, Age 22, Voter ID 6.
