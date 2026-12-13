"""Parse Kredobank XLSX account statements into structured statements."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zipfile import BadZipFile

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.worksheet import Worksheet

from kredobank_parser._common import (
    FOOTER_START,
    KYIV_TZ,
    RE_AMOUNT,
    RE_DATE,
    RE_IBAN,
    SUMMARY_AMOUNT_PREFIXES,
    amount_to_minor,
    parse_currency,
    parse_date,
    parse_generated_at,
    parse_period,
)
from kredobank_parser.details import apply_parse_mode
from kredobank_parser.models import (
    Currency,
    ParseMode,
    Statement,
    StatementSummary,
    Transaction,
)

__all__ = ["parse_statement_xlsx", "parse_xlsx"]

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_OLE2_MAGIC_LEN = len(_OLE2_MAGIC)
_LEGACY_XLS_ERROR = "Legacy .xls format is unsupported; convert to .xlsx or use PDF."
_HEADER_VALUE_COL = 3
_REQUIRED_SUMMARY_FIELDS = frozenset(name for _, name in SUMMARY_AMOUNT_PREFIXES)

_COL_DATE = "Дата"
_COL_DOC = "Номер документа"
_COL_DETAILS = "Деталі операції"
_COL_AMOUNT = "Сума у валюті рахунку"


@dataclass(frozen=True, slots=True)
class _TableColumns:
    """Store zero-based column indices for the statement transaction table."""

    date_col: int
    doc_col: int
    details_col: int
    amount_col: int


def _validate_path(path: Path | str) -> Path:
    """Validate that the input path points to a readable non-legacy XLSX file."""
    resolved = Path(path).resolve()
    if not resolved.exists():
        msg = f"XLSX file not found: {resolved}"
        raise FileNotFoundError(msg)
    if resolved.is_dir():
        msg = f"Expected an XLSX file, got a directory: {resolved}"
        raise IsADirectoryError(msg)
    if resolved.suffix.lower() == ".xls":
        raise ValueError(_LEGACY_XLS_ERROR)
    with resolved.open("rb") as handle:
        magic = handle.read(_OLE2_MAGIC_LEN)
    if magic == _OLE2_MAGIC:
        raise ValueError(_LEGACY_XLS_ERROR)
    return resolved


def _is_empty(value: object) -> bool:
    """Return True when a cell value is None or blank text."""
    return value is None or (isinstance(value, str) and not value.strip())


def _cell_at(row: Sequence[object], index: int) -> object:
    """Return the cell value at the index or None if the row is shorter."""
    if index < len(row):
        return row[index]
    return None


def _collapse_spaces(value: object) -> str:
    """Return a single-space-normalized string for a text cell, or an empty string."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())


def _normalize_details(value: object) -> str:
    """Normalize line breaks to spaces and trim outer whitespace from a details cell."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").strip()


def _header_value(row: Sequence[object]) -> object:
    """Return the value from column D or the first non-empty cell after column A."""
    col_d = _cell_at(row, _HEADER_VALUE_COL)
    if not _is_empty(col_d):
        return col_d
    for cell in row[1:]:
        if not _is_empty(cell):
            return cell
    return None


def _parse_amount_cell(value: object) -> int | None:
    """Parse a numeric or formatted string amount cell into integer minor units."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        if (isinstance(value, float) and not math.isfinite(value)) or (
            isinstance(value, Decimal) and not value.is_finite()
        ):
            return None
        return amount_to_minor(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if RE_AMOUNT.match(cleaned) is not None:
            return amount_to_minor(cleaned)
    return None


def _parse_generated_cell(value: object) -> datetime | None:
    """Parse the statement generation timestamp from a datetime or text cell."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=KYIV_TZ)
        return value.astimezone(KYIV_TZ)
    if isinstance(value, str):
        return parse_generated_at(_collapse_spaces(value))
    return None


def _parse_date_cell(value: object) -> date | None:
    """Parse a transaction date from a native date, datetime, or DD.MM.YYYY string."""
    if isinstance(value, (date, datetime)):
        return parse_date(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if RE_DATE.match(cleaned) is None:
            return None
        return parse_date(cleaned)
    return None


def _parse_doc_number_cell(value: object) -> str | None:
    """Parse a document number while preserving string formatting and leading zeros."""
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return str(int(value))
    return None


def _find_table_header(rows: Sequence[tuple[object, ...]]) -> tuple[int, _TableColumns]:
    """Find the transaction table header row index and dynamic column indices."""
    for idx, row in enumerate(rows):
        date_col: int | None = None
        doc_col: int | None = None
        details_col: int | None = None
        amount_col: int | None = None
        for col_idx, cell in enumerate(row):
            label = _collapse_spaces(cell)
            if label == _COL_DATE:
                date_col = col_idx
            elif label == _COL_DOC:
                doc_col = col_idx
            elif label == _COL_DETAILS:
                details_col = col_idx
            elif label == _COL_AMOUNT:
                amount_col = col_idx
        if (
            date_col is not None
            and doc_col is not None
            and details_col is not None
            and amount_col is not None
        ):
            return (
                idx,
                _TableColumns(
                    date_col=date_col,
                    doc_col=doc_col,
                    details_col=details_col,
                    amount_col=amount_col,
                ),
            )
    msg = "Missing Kredobank statement table header"
    raise ValueError(msg)


def _match_summary_amount(label: str, value: object) -> tuple[str, int] | None:
    """Match a header label against summary balance prefixes and parse its amount."""
    for prefix, field_name in SUMMARY_AMOUNT_PREFIXES:
        if label.startswith(prefix):
            amount = _parse_amount_cell(value)
            if amount is not None:
                return (field_name, amount)
            return None
    return None


def _parse_summary(
    header_rows: Sequence[tuple[object, ...]],
) -> tuple[StatementSummary | None, Currency | None]:
    """Extract non-PII statement header metadata and summary balances."""
    iban: str | None = None
    header_currency: Currency | None = None
    period: tuple[date, date] | None = None
    generated_at: datetime | None = None
    amounts: dict[str, int] = {}

    for row in header_rows:
        label = _collapse_spaces(_cell_at(row, 0))
        if not label:
            continue
        key = label.rstrip(":").strip()
        value = _header_value(row)
        if key == "Рахунок":
            text = _collapse_spaces(value)
            if RE_IBAN.match(text):
                iban = text
        elif key == "Валюта рахунку":
            header_currency = parse_currency(_collapse_spaces(value) or None)
        elif key == "Період":
            period = parse_period(_collapse_spaces(value) or None)
        elif key == "Сформовано":
            generated_at = _parse_generated_cell(value)
        else:
            matched = _match_summary_amount(label, value)
            if matched is not None:
                amounts[matched[0]] = matched[1]

    if (
        iban is None
        or header_currency is None
        or period is None
        or not _REQUIRED_SUMMARY_FIELDS.issubset(amounts)
    ):
        return (None, header_currency)

    return (
        StatementSummary(
            account_iban=iban,
            currency=header_currency,
            period_start=period[0],
            period_end=period[1],
            generated_at=generated_at,
            opening_balance=amounts["opening_balance"],
            closing_balance=amounts["closing_balance"],
            credit_limit=amounts["credit_limit"],
            debt=amounts["debt"],
            total_expenses=amounts["total_expenses"],
            total_income=amounts["total_income"],
        ),
        header_currency,
    )


def _parse_transactions(
    rows: Sequence[tuple[object, ...]],
    start_index: int,
    cols: _TableColumns,
    currency: Currency,
) -> list[Transaction]:
    """Parse transaction rows after the table header until the statement footer."""
    transactions: list[Transaction] = []

    for offset, row in enumerate(rows[start_index:]):
        row_num = start_index + offset + 1
        if _collapse_spaces(_cell_at(row, 0)).startswith(FOOTER_START):
            break

        date_val = _cell_at(row, cols.date_col)
        doc_val = _cell_at(row, cols.doc_col)
        details_val = _cell_at(row, cols.details_col)
        amount_val = _cell_at(row, cols.amount_col)

        date_empty = _is_empty(date_val)
        doc_empty = _is_empty(doc_val)
        details_empty = _is_empty(details_val)
        amount_empty = _is_empty(amount_val)

        if date_empty and doc_empty and details_empty and amount_empty:
            continue

        # Handle two-row recipient transfers where C:D splits across two rows.
        if date_empty and doc_empty and amount_empty and not details_empty and transactions:
            continuation = _normalize_details(details_val)
            prev = transactions[-1]
            transactions[-1] = replace(prev, details=f"{prev.details} {continuation}".strip())
            continue

        parsed_date = _parse_date_cell(date_val)
        if parsed_date is None:
            msg = f"Invalid transaction date at row {row_num}"
            raise ValueError(msg)

        doc_number = _parse_doc_number_cell(doc_val)
        if doc_number is None:
            msg = f"Missing document number at row {row_num}"
            raise ValueError(msg)

        details = _normalize_details(details_val) or "Kredobank"

        amount = _parse_amount_cell(amount_val)
        if amount is None:
            msg = f"Invalid or missing amount at row {row_num}"
            raise ValueError(msg)

        transactions.append(
            Transaction(
                date=parsed_date,
                doc_number=doc_number,
                details=details,
                amount=amount,
                currency=currency,
            )
        )

    return transactions


def _parse_worksheet(
    worksheet: Worksheet,
    *,
    currency: Currency | None,
) -> Statement:
    """Parse a Kredobank statement worksheet into a raw Statement."""
    rows = list(worksheet.iter_rows(values_only=True))
    header_idx, cols = _find_table_header(rows)
    summary, header_currency = _parse_summary(rows[:header_idx])
    resolved_currency: Currency = currency or header_currency or "UAH"
    transactions = _parse_transactions(rows, header_idx + 1, cols, resolved_currency)
    return Statement(transactions=tuple(transactions), summary=summary)


def parse_statement_xlsx(
    path: Path | str,
    *,
    currency: Currency | None = None,
    mode: ParseMode = "raw",
) -> Statement:
    """Parse a Kredobank XLSX account statement into a structured Statement."""
    resolved = _validate_path(path)
    try:
        workbook = openpyxl.load_workbook(resolved, data_only=True)
    except (InvalidFileException, BadZipFile, KeyError) as exc:
        msg = f"Invalid XLSX statement: {exc}"
        raise ValueError(msg) from exc

    try:
        if not workbook.worksheets:
            msg = "Workbook contains no worksheets"
            raise ValueError(msg)
        statement = _parse_worksheet(workbook.worksheets[0], currency=currency)
    finally:
        workbook.close()

    return apply_parse_mode(statement, mode)


def parse_xlsx(
    path: Path | str,
    *,
    currency: Currency | None = None,
    mode: ParseMode = "raw",
) -> list[Transaction]:
    """Parse a Kredobank XLSX account statement into a list of transactions."""
    return list(parse_statement_xlsx(path, currency=currency, mode=mode).transactions)
