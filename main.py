"""CLI Entrypoint for Electoral Roll PDF-to-Excel Extraction & Re-Verification."""

import argparse
import sys
from pathlib import Path
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeRemainingColumn
from rich.table import Table

from src.config import LABELS_CONFIG_PATH, OUTPUT_DIR
from src.models import ProgressUpdate
from src.pipeline import ElectoralRollPipeline
from src.security import configure_secure_logging

configure_secure_logging()
console = Console()


def process_single_pdf(
    pipeline: ElectoralRollPipeline,
    pdf_file: Path,
    target_dir: Path,
    save_debug: bool = False,
    debug_dir: Path = Path("debug_images"),
) -> dict:
    console.print(
        Panel.fit(
            f"[bold blue]Electoral Roll PDF-to-Excel Extractor (Steps 1 & 2)[/bold blue]\n"
            f"[cyan]Input PDF:[/cyan] {pdf_file.resolve()}\n"
            f"[cyan]Output Dir:[/cyan] {target_dir.resolve()} (voters.xlsx + verification_report.xlsx)",
            border_style="blue",
        )
    )

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("[yellow]Starting...", total=100)

        def progress_cb(update: ProgressUpdate):
            progress.update(
                task,
                completed=update.percentage,
                description=f"[yellow]{update.stage}[/yellow]: {update.message}",
            )

        res = pipeline.run(
            pdf_path=pdf_file,
            output_dir=target_dir,
            debug_dir=debug_dir / pdf_file.stem if save_debug else None,
            save_debug_images=save_debug,
            progress_callback=progress_cb,
        )

    rep = res["validation_report"]
    rs = rep.reverification_summary
    status_color = "green" if rep.verification_status == "VERIFIED" else "red"
    console.print(
        f"\n[bold {status_color}]Status: {rep.verification_status}[/bold {status_color}] "
        f"| Cards={res['total_cards_detected']} | Active Rows={res['valid_records_count']} "
        f"| Deleted Excluded={res['deleted_count']} | Doubtful Cells={rs.flagged_cells_count}"
    )
    console.print(
        f"Re-Verification: Blank={rs.blank_cells_remaining}, Filled={rs.filled_on_reverification}, "
        f"Replaced={rs.replaced_on_reverification}, Inferred Serials={rs.inferred_serials}"
    )
    if rep.pages_involved:
        console.print(f"[bold red]Pages Involved:[/bold red] {rep.pages_involved}")

    table = Table(title=f"Checks & Reconciliation — {pdf_file.name}", border_style="cyan")
    table.add_column("Check / Metric", style="bold")
    table.add_column("Expected", justify="center")
    table.add_column("Extracted", justify="center")
    table.add_column("Status", justify="center")

    sc = rep.summary_counts
    ext = rep.extracted_totals
    for label, exp_v, ext_v, match_key in [
        ("Mother Roll Total", sc.mother_total if sc else None, ext.get("mother_total", 0), "mother_total"),
        ("Additions Total", sc.additions_total if sc else None, ext.get("additions", 0), "additions"),
        ("Deletions Total", sc.deletions_total if sc else None, ext.get("deletions", 0), "deletions"),
        ("Net Male", sc.net_male if sc else None, ext.get("net_male", 0), "net_male"),
        ("Net Female", sc.net_female if sc else None, ext.get("net_female", 0), "net_female"),
        ("Net Third Gender", sc.net_third if sc else None, ext.get("net_third_gender", 0), "net_third_gender"),
        ("Net Total", sc.net_total if sc else None, ext.get("net_total", 0), "net_total"),
    ]:
        ok = rep.match_results.get(match_key)
        st = "[green]PASS[/green]" if ok is True else ("[red]FAIL[/red]" if ok is False else "[yellow]N/A[/yellow]")
        table.add_row(label, str(exp_v if exp_v is not None else "N/A"), str(ext_v), st)

    for cp in rep.checkpoints:
        st = "[green]PASS[/green]" if cp.passed else "[red]FAIL[/red]"
        table.add_row(cp.checkpoint_name, "-", cp.details[:75], st)

    console.print(table)
    console.print(f"[bold green]Saved:[/bold green] {res['output_files']['voters']} & {res['output_files']['verification_report']}\n")
    return res


def main():
    parser = argparse.ArgumentParser(
        description="Convert Indian Electoral Roll PDFs into 7-column voters.xlsx + verification_report.xlsx."
    )
    parser.add_argument("input_path", type=str, help="Path to an Electoral Roll PDF file OR directory of PDFs")
    parser.add_argument("-o", "--output-dir", type=str, default=str(OUTPUT_DIR), help="Directory for output files")
    parser.add_argument("--labels-config", type=str, default=str(LABELS_CONFIG_PATH), help="Path to labels.json config")
    parser.add_argument("--workers", type=int, default=6, help="Parallel worker threads")
    parser.add_argument("--save-debug", action="store_true", help="Save page box debug images")
    parser.add_argument("--debug-dir", type=str, default="debug_images", help="Directory for debug images")
    parser.add_argument("--fail-on-unverified", action="store_true", help="Exit non-zero if NOT VERIFIED")
    args = parser.parse_args()

    in_path = Path(args.input_path)
    if not in_path.exists():
        console.print(f"[bold red]Error: Input path does not exist: {in_path}[/bold red]")
        sys.exit(1)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pipeline = ElectoralRollPipeline(labels_config_path=Path(args.labels_config), max_workers=args.workers)

    pdf_files = sorted(in_path.glob("*.pdf")) if in_path.is_dir() else [in_path]
    if not pdf_files:
        console.print(f"[bold red]No PDF files found in: {in_path}[/bold red]")
        sys.exit(1)

    any_unverified = False
    batch_rows = []
    for pdf_file in pdf_files:
        target_dir = (out_dir / pdf_file.stem) if len(pdf_files) > 1 else out_dir
        try:
            res = process_single_pdf(pipeline, pdf_file, target_dir, save_debug=args.save_debug, debug_dir=Path(args.debug_dir))
            if res["verification_status"] != "VERIFIED":
                any_unverified = True
            rs = res["validation_report"].reverification_summary
            batch_rows.append((pdf_file.name, res["verification_status"], res["valid_records_count"], rs.flagged_cells_count, res["deleted_count"]))
        except Exception as e:
            any_unverified = True
            console.print(f"[bold red]Failed {pdf_file.name}:[/bold red] {e}")
            batch_rows.append((pdf_file.name, f"ERROR: {e}", 0, 0, 0))

    if len(pdf_files) > 1:
        bt = Table(title=f"Batch Processing Summary ({len(pdf_files)} PDFs)", border_style="blue")
        bt.add_column("PDF File")
        bt.add_column("Status")
        bt.add_column("Active Rows", justify="right")
        bt.add_column("Doubtful Cells", justify="right")
        bt.add_column("Deleted", justify="right")
        for row in batch_rows:
            bt.add_row(row[0], str(row[1]), str(row[2]), str(row[3]), str(row[4]))
        console.print(bt)

    if args.fail_on_unverified and any_unverified:
        sys.exit(2)


if __name__ == "__main__":
    main()
