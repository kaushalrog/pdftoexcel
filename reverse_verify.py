"""CLI Runner for the Controlled Reverse Cross-Verification Agent (Steps 1-5)."""

import argparse
from pathlib import Path
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.cross_verifier_agent.agent import ReverseCrossVerificationAgent
from src.security import configure_secure_logging

configure_secure_logging()
console = Console()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reverse Cross-Verification Agent: compare roll PDF vs current Excel and produce voters_verified.xlsx."
    )
    parser.add_argument("pdf_path", type=str, help="Source Electoral Roll PDF")
    parser.add_argument("voters_xlsx", type=str, help="Existing voters.xlsx (or directory containing voters.xlsx)")
    parser.add_argument("-o", "--output-dir", type=str, default="", help="Output directory for voters_verified.xlsx")
    parser.add_argument("--report-xlsx", type=str, default="", help="Optional existing verification_report.xlsx")
    parser.add_argument("--no-resume", action="store_true", help="Disable resume checkpoint")
    parser.add_argument("--enable-vlm", action="store_true", help="Enable optional local VLM tie-breaker (Step 4)")
    args = parser.parse_args()

    pdf = Path(args.pdf_path)
    vx_in = Path(args.voters_xlsx)
    if vx_in.is_dir():
        rep_default = vx_in / "verification_report.xlsx"
        vx = vx_in / "voters.xlsx"
    else:
        vx = vx_in
        rep_default = vx.parent / "verification_report.xlsx"

    out_dir = Path(args.output_dir) if args.output_dir else vx.parent
    rep_in = Path(args.report_xlsx) if args.report_xlsx else (rep_default if rep_default.exists() else None)

    console.print(
        Panel.fit(
            f"[bold blue]Reverse Cross-Verification Agent (Steps 1-5)[/bold blue]\n"
            f"[cyan]PDF:[/cyan] {pdf}\n"
            f"[cyan]Excel In:[/cyan] {vx}\n"
            f"[cyan]Output:[/cyan] {out_dir / 'voters_verified.xlsx'}",
            border_style="blue",
        )
    )

    agent = ReverseCrossVerificationAgent(enable_vision_model=args.enable_vlm)
    res = agent.run(
        pdf_path=pdf,
        voters_xlsx_path=vx,
        output_dir=out_dir,
        report_xlsx_path=rep_in,
        resume=not args.no_resume,
    )

    rec = res["reconcile"]
    st = res["loop_stats"]
    color = "green" if res["verdict"] == "VERIFIED" else "red"
    console.print(f"\n[bold {color}]Final Verdict: {res['verdict']}[/bold {color}] | Failing Pages: {rec['failing_pages'] or 'None'}")
    console.print(
        f"Missing Rows/Serials: {rec['missing_rows_before']} -> {rec['missing_rows_after']} | "
        f"Blank Cells: {rec['blank_cells_before']} -> {rec['blank_cells_after']} | "
        f"Updated by Agent: {st['resolved_by_ocr'] + st['resolved_by_vlm']} | Human Queue: {len(res['human_queue'])}"
    )

    tbl = Table(title="Reverse Cross-Verification Checks", border_style="cyan")
    tbl.add_column("Check")
    tbl.add_column("Result", justify="center")
    tbl.add_column("Details")
    for chk in rec["checks"]:
        c_col = "green" if chk["result"] == "PASS" else ("yellow" if chk["result"] == "UNCONFIRMED" else "red")
        tbl.add_row(chk["check"], f"[{c_col}]{chk['result']}[/{c_col}]", chk["details"])
    console.print(tbl)
    console.print(f"Saved: {res['voters_verified_path']} & {res['verification_report_path']}")


if __name__ == "__main__":
    main()
