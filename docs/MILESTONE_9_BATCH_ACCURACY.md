# Milestone 9: Full Batch Test on Unseen PDFs & End-to-End Accuracy Report

## 1. Unseen 3-PDF Full Batch Reconciliation Summary
Executed end-to-end via `python main.py "output\unseen_m9_in" -o "output\unseen_m9" --workers 6` on 3 previously unseen electoral rolls spanning pure image scans (`1983x2806`), `GlyphLessFont` image rolls (`1983x2806`), and third-gender counts:

| PDF Roll | Scan Format / Quality | Total Cards | Active Rows (`voters.xlsx`) | Deleted Excluded | Summary Counts Check | All 6 Pipeline Checks | Doubtful Cells Flagged | Verification Status |
|---|---|---:|---:|---:|---|---:|---:|---|
| `1 THURPUPALLE.pdf` | `scan_only_1983x2806` | 640 | 638 | 2 | Mother `632` + Add `8` - Del `2` = `638` (`M=322, F=316, TG=0`) | **6 / 6 PASS** | 15 | **`VERIFIED`** |
| `48 KOMARAGUNTA 2.pdf` | `glyphless_1983x2806` | 822 | 809 | 13 | Mother `795` + Add `27` - Del `13` = `809` (`M=408, F=401, TG=0`) | **6 / 6 PASS** | 41 | **`VERIFIED`** |
| `6 ONTILLU HARIJANA WADA.pdf` | `scan_only_1983x2806` | 798 | 797 | 1 | Mother `781` + Add `17` - Del `1` = `797` (`M=396, F=400, TG=1`) | **5 / 6 PASS** | 12 | **`NOT VERIFIED`** (Page 32 serial sequence `missing=[779], out_of_range=[7719]`) |

### Re-Verification & Workbook Integrity Checks
- Every `voters.xlsx` workbook verified via reopened `openpyxl` check: sheet `['Voters']`, exact 7 headers (`Serial No`, `Voter ID`, `Name`, `Father Name`, `House No`, `Age`, `Gender`), **`0`** cells missing `@` text format on `Voter ID` / `House No`, and yellow `#FFFF00` highlighting matched flagged `Doubtful Cells & Crops` counts (`15`, `41`, `12` respectively).
- Step 2 400 DPI re-verification log actions across the 3 unseen rolls:
  - `1 THURPUPALLE.pdf`: `Blank=0, Filled=0, Replaced=30, Inferred Serials=0`
  - `48 KOMARAGUNTA 2.pdf`: `Blank=0, Filled=0, Replaced=33, Inferred Serials=0`
  - `6 ONTILLU HARIJANA WADA.pdf`: `Blank=0, Filled=0, Replaced=29, Inferred Serials=0`
- `Booth 23 KAVURUVARIPALLE.pdf` compressed regression fixture (`587x831`, `786` cards = `750` active + `36` deleted) remains guarded in `tests/test_milestone9_regression_and_batch.py` (`NOT VERIFIED` with `214` yellow-flagged doubtful cells across degraded pages; never mislabelled `VERIFIED`).

## 2. Measured Accuracy Breakdown (Per Column, Per Row, Per PDF, Per Quality Class)

### A. Unseen 3-PDF Locked Test Evaluation (18 Hand-Checked Cards)
- **Card Detection Recall**: `100.00%` (`18/18`)
- **Active/Deleted Status Accuracy**: `100.00%` (`18/18`)
- **Full-Row Exact Match**: `88.89%` (`16/18`) — `1 THURPUPALLE`: `6/6 (100.00%)`, `48 KOMARAGUNTA 2`: `5/6 (83.33%)`, `6 ONTILLU HARIJANA WADA`: `5/6 (83.33%)`

| Column | Exact Match | CER | WER | Flagged (Yellow) | Auto-Accepted Error Rate |
|---|---:|---:|---:|---:|---:|
| `Serial No` | 100.00% (`18/18`) | 0.00% | 0.00% | 0 | 0.00% (`0/18`) |
| `Voter ID` | 100.00% (`18/18`) | 0.00% | 0.00% | 0 | 0.00% (`0/18`) |
| `Name` | 94.44% (`17/18`) | 0.40% | 5.56% | 0 | 5.56% (`1/18`) |
| `Father Name` | 94.44% (`17/18`) | 0.31% | 1.85% | 1 | 0.00% (`0/17`) |
| `House No` | 100.00% (`18/18`) | 0.00% | 0.00% | 0 | 0.00% (`0/18`) |
| `Age` | 100.00% (`18/18`) | 0.00% | 0.00% | 0 | 0.00% (`0/18`) |
| `Gender` | 100.00% (`18/18`) | 0.00% | 0.00% | 0 | 0.00% (`0/18`) |

### B. Combined 7-PDF Corpus Evaluation (78 Hand-Checked Cards: 75 Active + 3 Deleted)
- **Card Detection Recall**: `100.00%` (`78/78`)
- **Active/Deleted Status Accuracy**: `100.00%` (`78/78`)
- **Full-Row Exact Match (Active)**: `85.33%` (`64/75`)

| Column | Exact Match | CER | WER | Flagged (Yellow) | Auto-Accepted Error Rate |
|---|---:|---:|---:|---:|---:|
| `Serial No` | 100.00% (`75/75`) | 0.00% | 0.00% | 0 | 0.00% (`0/75`) |
| `Voter ID` | 100.00% (`75/75`) | 0.00% | 0.00% | 0 | 0.00% (`0/75`) |
| `Name` | 92.00% (`69/75`) | 1.16% | 6.67% | 2 | 5.48% (`4/73`) |
| `Father Name` | 96.00% (`72/75`) | 0.40% | 1.78% | 2 | 1.37% (`1/73`) |
| `House No` | 97.33% (`73/75`) | 0.67% | 2.67% | 0 | 2.67% (`2/75`) |
| `Age` | 100.00% (`75/75`) | 0.00% | 0.00% | 0 | 0.00% (`0/75`) |
| `Gender` | 100.00% (`75/75`) | 0.00% | 0.00% | 1 | 0.00% (`0/74`) |

### C. Breakdown by PDF Quality Class & Layout (`eci_ap_eng_3col v1.0.0`, 3-Column Grid)
| PDF Quality Class | PDFs Evaluated | Active Cards | Full-Row Exact Match | `Name` Exact | `House No` Exact | `Name` Auto-Accept Error Rate |
|---|---|---:|---:|---:|---:|---:|
| `glyphless_1983x2806` | `100 KARVETINAGARAM 7`, `48 KOMARAGUNTA 2` | 18 | **94.44%** (`17/18`) | 100.00% | 100.00% | 0.00% |
| `scan_only_1983x2806` | `1 THURPUPALLE`, `6 ONTILLU`, `143 Nishankadurgam`, `234 CHOWTURU` | 42 | **88.10%** (`37/42`) | 92.86% | 100.00% | 4.88% |
| `compressed_587x831` | `Booth 23 KAVURUVARIPALLE` | 15 | **66.67%** (`10/15`) | 80.00% | 86.67% | 14.29% |

## 3. Honest Residual Gaps & Recommendations
1. **Unseen Serial-No OCR Outlier (`779 -> 7719`)**: Detected automatically by the serial sequence validator on Page 32 of `6 ONTILLU HARIJANA WADA.pdf`, causing the workbook to be marked `NOT VERIFIED` until reviewed in Review Studio rather than guessing or shipping silently corrupted serials.
2. **Name Initial Spacing / Single-Character Errors**: Responsible for the residual `5.56%` auto-accepted `Name` error rate on the unseen set and `5.48%` across all 7 PDFs (primarily `150 DPI` scans and `587x831` compressed pages). Human Review Studio (`/api/v2/review/{job_id}/decision`) captures corrected line crops to feed Milestone 7 recognizer fine-tuning once >=500 reviewed lines accumulate.
3. **100% Accuracy Not Claimed**: In accordance with strict evaluation standards, `voters.xlsx` distinguishes `AUTO_ACCEPTED` from human-verified records and blocks `VERIFIED` status whenever any check or cell fails.
