"""Superseded: reverse verification now runs automatically inside every conversion.

`python main.py <roll.pdf>` extracts, re-reads flagged cells, reconciles counts against the first page and
summary page, writes `<pdf_name>_voters.xlsx`, then reopens that workbook and verifies it (result in the
"Check" sheet). There is no separate `voters_verified.xlsx` any more.

The legacy agent code is still importable from `src.cross_verifier_agent` for reference.
"""

import sys

if __name__ == "__main__":
    print(__doc__.strip())
    print("\nRun instead:  python main.py \"path\\to\\roll.pdf\" -o output\\roll")
    sys.exit(1)
