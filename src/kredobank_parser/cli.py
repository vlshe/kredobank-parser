"""Command-line interface for parsing Kredobank PDF statements."""

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from typing import cast

from kredobank_parser.models import Currency, OutputFormat, Statement, Transaction
from kredobank_parser.parser import parse_statement_pdf

_CSV_FIELDS: tuple[str, ...] = ("date", "doc_number", "details", "amount", "currency")


def collect_pdf_paths(path: Path) -> list[Path]:
    """Return sorted PDF file paths from a single PDF file or directory."""
    resolved = path.resolve()
    if not resolved.exists():
        msg = f"Path not found: {resolved}"
        raise FileNotFoundError(msg)
    if resolved.is_file():
        if resolved.suffix.lower() != ".pdf":
            msg = f"Expected a .pdf file: {resolved}"
            raise ValueError(msg)
        return [resolved]
    if resolved.is_dir():
        return sorted(
            item for item in resolved.iterdir() if item.is_file() and item.suffix.lower() == ".pdf"
        )
    msg = f"Unsupported input path: {resolved}"
    raise ValueError(msg)


def format_transactions(
    transactions: Sequence[Transaction],
    output_format: OutputFormat,
) -> str:
    """Format parsed transactions as JSON or CSV text."""
    if output_format == "json":
        return json.dumps(
            [txn.to_dict() for txn in transactions],
            ensure_ascii=False,
            indent=2,
        )
    if not transactions:
        return ""
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for txn in transactions:
        writer.writerow(txn.to_dict())
    return buffer.getvalue()


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="kredobank-parser",
        description="Parse Kredobank PDF account statement(s) into JSON or CSV.",
    )
    parser.add_argument(
        "input",
        type=Path,
        help="Path to a Kredobank PDF statement or directory containing PDFs.",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="output_format",
        choices=("json", "csv"),
        default="json",
        help="Output format (default: json).",
    )
    parser.add_argument(
        "-c",
        "--currency",
        type=str.upper,
        choices=("UAH", "USD", "EUR"),
        default=None,
        help="Override statement currency (default: auto-detected from header, fallback UAH).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write output to file path instead of stdout.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify parsed totals against statement header balances and fail on mismatch.",
    )
    return parser


def _write_output(rendered: str, output_path: Path | None) -> None:
    content = rendered if (not rendered or rendered.endswith("\n")) else f"{rendered}\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
        return
    sys.stdout.write(content)


def _load_statement(pdf_path: Path, *, currency: Currency | None) -> Statement | None:
    try:
        return parse_statement_pdf(pdf_path, currency=currency)
    except (OSError, RuntimeError, ValueError) as exc:
        sys.stderr.write(f"error: failed to parse {pdf_path.name}: {exc}\n")
        return None


def main(argv: Sequence[str] | None = None) -> int:
    """Run the Kredobank statement parser CLI and return an exit status code."""
    args = build_parser().parse_args(argv)
    input_path: Path = args.input
    output_format = cast("OutputFormat", args.output_format)
    currency = cast("Currency | None", args.currency)
    output_path: Path | None = args.output
    verify: bool = bool(args.verify)

    try:
        pdf_paths = collect_pdf_paths(input_path)
    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    if not pdf_paths:
        sys.stderr.write(f"warning: no PDF files found in {input_path}\n")
        _write_output(format_transactions((), output_format), output_path)
        return 0

    all_transactions: list[Transaction] = []
    for pdf_path in pdf_paths:
        statement = _load_statement(pdf_path, currency=currency)
        if statement is None:
            return 1
        if verify and not statement.is_balanced():
            sys.stderr.write(
                f"error: balance verification failed for {pdf_path.name} "
                f"(income={statement.computed_income}, expenses={statement.computed_expenses})\n"
            )
            return 1
        all_transactions.extend(statement.transactions)

    _write_output(format_transactions(all_transactions, output_format), output_path)
    return 0
