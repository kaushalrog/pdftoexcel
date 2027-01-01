"""CLI: convert Electoral Roll PDF(s) to `<pdf_name>_voters.xlsx` (one workbook per PDF, one run each)."""

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn
from rich.table import Table

from src.config import OUTPUT_DIR
from src.engine.run import default_workers, run_single_pdf
from src.security import configure_secure_logging

console = Console()


def convert(pdf: Path, out_dir: Path, workers: int, agent_seconds=None, use_agent=True, approve_layout=False) -> dict:
    with Progress(TextColumn("{task.description}"), BarColumn(), TextColumn("{task.percentage:>3.0f}%"), console=console) as prog:
        task = prog.add_task(pdf.name, total=100)
        res = run_single_pdf(pdf, out_dir, progress=lambda st, pct, msg: prog.update(task, completed=pct, description=f"{st}: {msg}"[:100]),
                             workers=workers, agent_seconds=agent_seconds, use_agent=use_agent, approve_layout=approve_layout)
    if str(res["verdict"]).startswith("STOPPED"):
        console.print(f"[bold yellow]{res['verdict']}[/bold yellow]  sample pages: " + ", ".join(res.get("samples", [])))
        console.print("Look at the samples; re-run with --approve-layout to extract anyway.")
        return res
    color = "green" if res["verdict"] == "VERIFIED" else "red"
    console.print(f"[bold {color}]{res['verdict']}[/bold {color}]  {res['output_file']}")
    t = Table(show_header=True, header_style="bold")
    for col in ("Check", "Expected", "Extracted", "Result"):
        t.add_column(col)
    for c in res["checks"]:
        style = "green" if c["result"] == "PASS" else ("red" if c["result"] == "FAIL" else "yellow")
        t.add_row(c["check"], str(c["expected"]), str(c["extracted"]), f"[{style}]{c['result']}[/{style}]")
    console.print(t)
    console.print(
        f"rows={res['rows']} active={res['active']} deleted={res['deleted']} "
        f"M/F/TG={res['active_male']}/{res['active_female']}/{res['active_third']} "
        f"blank Father on Father cards={res['blank_father_on_father_cards']} yellow cells={res['yellow_cells']} "
        f"time={res['timings_s']['total']}s agent={res['timings_s'].get('agent', 0)}s "
        f"cleared by agent={(res.get('agent') or {}).get('cleared', 0)}"
    )
    return res


def edit(args) -> None:
    """Human fix from the command line: --edit OUT_DIR PAGE CARD COLUMN VALUE [--mark] (rewrites the same workbook)."""
    from src.engine.human import apply_edits

    out_dir, page, card, column, value = args.edit
    if not (Path(out_dir) / "run_log.json").exists():
        console.print(f"[red]No finished run in {out_dir} (run_log.json missing)[/red]")
        sys.exit(1)
    res = apply_edits(out_dir, [{"page": int(page), "card": int(card), "column": column, "value": value,
                                 "mark": args.mark}], who="cli")
    if not res["ok"]:
        for e in res["errors"]:
            console.print(f"[red]{e['column']}: {e['error']}[/red]")
        sys.exit(1)
    console.print(f"{res['verdict']}  yellow cells={res['yellow_cells']}  workbook re-verified={res['reopen_ok']}")
    if not res["workbook_written"]:
        console.print(f"[yellow]{res['message']}[/yellow]")
        sys.exit(3)


def main():
    configure_secure_logging()
    ap = argparse.ArgumentParser(description="Convert Electoral Roll PDFs into <pdf_name>_voters.xlsx (sheets Voters + Check).")
    ap.add_argument("input_path", nargs="?", default="", help="A roll PDF or a folder of PDFs")
    ap.add_argument("-o", "--output-dir", default=str(OUTPUT_DIR), help="Output folder (one sub-folder per PDF for a folder input)")
    ap.add_argument("--workers", type=int, default=default_workers(), help="Parallel page worker processes")
    ap.add_argument("--fail-on-unverified", action="store_true", help="Exit with code 2 if any roll is NOT VERIFIED")
    ap.add_argument("--agent-seconds", type=float, default=None,
                    help="Re-verification agent time limit (default 120 s, or PDF2XL_AGENT_SECONDS)")
    ap.add_argument("--no-agent", action="store_true", help="Skip the re-verification agent")
    ap.add_argument("--approve-layout", action="store_true", help="Extract even if the layout is unknown (after looking at the samples)")
    ap.add_argument("--edit", nargs=5, metavar=("OUT_DIR", "PAGE", "CARD", "COLUMN", "VALUE"),
                    help="Human fix of any cell in a finished run (saved in human_edits.json); input_path is ignored")
    ap.add_argument("--mark", choices=("value", "blank", "unreadable"), default="value",
                    help="With --edit: value (default), blank (the card prints nothing) or unreadable (stays yellow)")
    args = ap.parse_args()
    if args.edit:
        edit(args)
        return

    src = Path(args.input_path)
    if not args.input_path or not src.exists():
        console.print(f"[red]Input not found: {src}[/red]")
        sys.exit(1)
    pdfs = sorted(src.glob("*.pdf")) if src.is_dir() else [src]
    if not pdfs:
        console.print(f"[red]No PDFs in {src}[/red]")
        sys.exit(1)
    out = Path(args.output_dir)
    unverified = False
    for pdf in pdfs:
        target = out / pdf.stem if len(pdfs) > 1 else out
        try:
            unverified |= convert(pdf, target, args.workers, args.agent_seconds, not args.no_agent,
                                  args.approve_layout)["verdict"] != "VERIFIED"
        except Exception as exc:  # keep going through a folder; report the failure
            unverified = True
            console.print(f"[red]Failed {pdf.name}: {exc}[/red]")
    if args.fail_on_unverified and unverified:
        sys.exit(2)


if __name__ == "__main__":
    main()
