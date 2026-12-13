"""Command-line interface for parsing Kredobank PDF and XLSX statements."""

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from typing import cast

from kredobank_parser.models import Currency, OutputFormat, ParseMode, Statement, Transaction
from kredobank_parser.parser import parse_statement

_INPUT_SUFFIXES = {".pdf", ".xlsx"}
_LEGACY_XLS_GUIDANCE = "Legacy .xls format is unsupported; convert to .xlsx or use PDF"

_RAW_CSV_FIELDS = ("date", "doc_number", "details", "amount", "currency")
_DETAILS_CSV_FIELDS = (
    *_RAW_CSV_FIELDS,
    "posted_date",
    "operation_at",
    "original_amount",
    "original_currency",
    "operation",
    "terminal_id",
    "acquirer",
    "merchant",
    "merchant_ref",
    "card_bin",
    "card_last4",
)


def collect_input_paths(path: Path) -> list[Path]:
    """Return PDF and XLSX file paths in sorted filename order."""
    resolved = path.resolve()
    if not resolved.exists():
        msg = f"Path not found: {resolved}"
        raise FileNotFoundError(msg)
    if resolved.is_file():
        suffix = resolved.suffix.lower()
        if suffix == ".xls":
            msg = f"{_LEGACY_XLS_GUIDANCE}."
            raise ValueError(msg)
        if suffix not in _INPUT_SUFFIXES:
            msg = f"Expected a .pdf or .xlsx file: {resolved}"
            raise ValueError(msg)
        return [resolved]
    if resolved.is_dir():
        paths: list[Path] = []
        for item in sorted(resolved.iterdir()):
            if not item.is_file():
                continue
            suffix = item.suffix.lower()
            if suffix == ".xls":
                msg = f"{_LEGACY_XLS_GUIDANCE}: {item.name}"
                raise ValueError(msg)
            if suffix in _INPUT_SUFFIXES:
                paths.append(item)
        return paths
    msg = f"Unsupported input path: {resolved}"
    raise ValueError(msg)


def format_transactions(
    transactions: Sequence[Transaction],
    output_format: OutputFormat,
    *,
    mode: ParseMode = "raw",
) -> str:
    """Format parsed transactions as JSON or CSV text."""
    if output_format == "json":
        return json.dumps(
            [txn.to_dict(mode=mode) for txn in transactions],
            ensure_ascii=False,
            indent=2,
        )
    if not transactions:
        return ""
    buffer = StringIO()
    fields = _RAW_CSV_FIELDS if mode == "raw" else _DETAILS_CSV_FIELDS
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for txn in transactions:
        writer.writerow(txn.to_dict(mode=mode))
    return buffer.getvalue()


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="kredobank-parser",
        description="Parse Kredobank PDF and XLSX account statements into JSON or CSV.",
    )
    parser.add_argument(
        "input",
        type=Path,
        help="Path to a PDF or XLSX statement file or a directory of statement files.",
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
        "-m",
        "--mode",
        choices=("raw", "details"),
        default="raw",
        help="Transaction mode: raw fields or additional card details (default: raw).",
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
    """Write output to a file or stdout with a final newline if it is not empty."""
    content = rendered if (not rendered or rendered.endswith("\n")) else f"{rendered}\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
        return
    sys.stdout.write(content)


def _load_statement(
    input_path: Path, *, currency: Currency | None, mode: ParseMode
) -> Statement | None:
    """Parse a statement or report the error to stderr."""
    try:
        return parse_statement(input_path, currency=currency, mode=mode)
    except (OSError, RuntimeError, ValueError) as exc:
        sys.stderr.write(f"error: failed to parse {input_path.name}: {exc}\n")
        return None


def main(argv: Sequence[str] | None = None) -> int:
    """Run the Kredobank statement parser CLI and return an exit status code."""
    args = build_parser().parse_args(argv)
    input_path: Path = args.input
    output_format = cast("OutputFormat", args.output_format)
    mode = cast("ParseMode", args.mode)
    currency = cast("Currency | None", args.currency)
    output_path: Path | None = args.output
    verify: bool = bool(args.verify)

    try:
        input_paths = collect_input_paths(input_path)
    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    if not input_paths:
        sys.stderr.write(f"warning: no statement files found in {input_path}\n")
        _write_output(format_transactions((), output_format, mode=mode), output_path)
        return 0

    all_transactions: list[Transaction] = []
    for statement_path in input_paths:
        statement = _load_statement(statement_path, currency=currency, mode=mode)
        if statement is None:
            return 1
        if verify and not statement.is_balanced():
            sys.stderr.write(
                f"error: balance verification failed for {statement_path.name} "
                f"(income={statement.computed_income}, expenses={statement.computed_expenses})\n"
            )
            return 1
        all_transactions.extend(statement.transactions)

    _write_output(format_transactions(all_transactions, output_format, mode=mode), output_path)
    return 0
