"""Parse Kredobank PDF and XLSX account statements."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

from kredobank_parser._common import (
    CURRENCIES,
    FOOTER_START,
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
from kredobank_parser.models import Currency, ParseMode, Statement, StatementSummary, Transaction
from kredobank_parser.pdf import extract_text
from kredobank_parser.xlsx import parse_statement_xlsx

_TABLE_HEADER_MAX_LOOKAHEAD = 8

_RE_DOC_NUMBER = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._/-]{3,})$")
_RE_FULL_LINE = re.compile(
    r"^(\d{2}\.\d{2}\.\d{4})\s+([A-Za-z0-9][A-Za-z0-9._/-]{3,})\s+(.+?)\s+"
    r"(-?(?:\d{1,3}(?:,\d{3})*|\d+)\.\d{2})$"
)

_SKIP_STARTS: tuple[str, ...] = (
    "Акціонерне товариство",
    "Рух коштів за рахунком",
    "Рахунок",
    "Валюта рахунку",
    "Період",
    "Сформовано",
    "Клієнт",
    "ІПН",
    "Паспорт",
    "Баланс на початок",
    "Баланс на кінець",
    "Кредитний ліміт",
    "Заборгованість",
    "Сума витрат",
    "Сума зарахувань",
    FOOTER_START,
)

_SKIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    RE_IBAN,
    re.compile(r"^з\s+\d{2}\.\d{2}\.\d{4}\b"),
    re.compile(r"^--\s*\d+\s+of\s+\d+\s*--$"),
)

_TABLE_HEADER_TOKENS: frozenset[str] = frozenset(
    {
        "Дата",
        "Номер",
        "документа",
        "Номер документа",
        "Деталі операції",
        "Сума у валюті",
        "рахунку",
        "Сума у валюті рахунку",
    }
)

_SKIP_EXACT = CURRENCIES | _TABLE_HEADER_TOKENS


def _is_doc_number(line: str) -> bool:
    """Check for a document number that is not a date or an amount."""
    if RE_DATE.match(line) or RE_AMOUNT.match(line):
        return False
    return _RE_DOC_NUMBER.match(line) is not None


def _should_skip(line: str) -> bool:
    """Check whether a line is outside the transaction data."""
    if not line or line in _SKIP_EXACT:
        return True
    if any(line.startswith(prefix) for prefix in _SKIP_STARTS):
        return True
    return any(pattern.match(line) is not None for pattern in _SKIP_PATTERNS)


def _find_table_bounds(lines: Sequence[str]) -> tuple[int, int] | None:
    """Find the start of the table header and the first data line."""
    for idx, raw in enumerate(lines):
        if raw.strip() != "Дата":
            continue
        end = idx + 1
        seen_details = False
        while end < len(lines) and end <= idx + _TABLE_HEADER_MAX_LOOKAHEAD:
            cell = lines[end].strip()
            if not cell:
                end += 1
                continue
            if cell == "Деталі операції":
                seen_details = True
            if cell in _TABLE_HEADER_TOKENS:
                end += 1
                continue
            break
        if seen_details:
            return (idx, end)
    return None


def _next_non_empty(lines: Sequence[str], start: int) -> str | None:
    """Return the first non-empty line at or after the start index."""
    for idx in range(start, len(lines)):
        val = lines[idx].strip()
        if val:
            return val
    return None


def _next_amount(lines: Sequence[str], start: int, lookahead: int = 4) -> int | None:
    """Return the first amount in minor units within the search window."""
    limit = min(start + lookahead, len(lines))
    for idx in range(start, limit):
        match = RE_AMOUNT.match(lines[idx].strip())
        if match is not None:
            return amount_to_minor(match.group(1))
    return None


def _match_summary_amount(line: str, lines: Sequence[str], idx: int) -> tuple[str, int] | None:
    """Return a summary field name and its amount when present."""
    for prefix, field_name in SUMMARY_AMOUNT_PREFIXES:
        if line.startswith(prefix):
            amount = _next_amount(lines, idx + 1)
            if amount is not None:
                return (field_name, amount)
            return None
    return None


def _parse_summary(header_lines: Sequence[str]) -> tuple[StatementSummary | None, Currency | None]:
    """Extract the header summary and the account currency."""
    iban: str | None = None
    header_currency: Currency | None = None
    period: tuple[date, date] | None = None
    generated_at: datetime | None = None
    amounts: dict[str, int] = {}

    for idx, raw in enumerate(header_lines):
        line = raw.strip()
        if not line:
            continue
        if line == "Рахунок":
            val = _next_non_empty(header_lines, idx + 1)
            if val is not None and RE_IBAN.match(val):
                iban = val
        elif line == "Валюта рахунку":
            header_currency = parse_currency(_next_non_empty(header_lines, idx + 1))
        elif line == "Період":
            period = parse_period(_next_non_empty(header_lines, idx + 1))
        elif line == "Сформовано":
            generated_at = parse_generated_at(_next_non_empty(header_lines, idx + 1))
        else:
            matched = _match_summary_amount(line, header_lines, idx)
            if matched is not None:
                amounts[matched[0]] = matched[1]

    required_fields = {name for _, name in SUMMARY_AMOUNT_PREFIXES}
    if (
        iban is None
        or header_currency is None
        or period is None
        or not required_fields.issubset(amounts)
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


@dataclass(slots=True)
class _ParserState:
    """Track transaction data while reading pages in order."""

    currency: Currency
    transactions: list[Transaction] = field(default_factory=list)
    cur_date: date | None = None
    cur_doc: str | None = None
    cur_details: list[str] = field(default_factory=list)
    at_page_start: bool = False

    def reset_pending(self) -> None:
        """Clear the pending transaction fields."""
        self.cur_date = None
        self.cur_doc = None
        self.cur_details = []

    def flush(self, amount_str: str) -> None:
        """Append the pending transaction when its date and document number are set."""
        if self.cur_date is None or self.cur_doc is None:
            return
        details = " ".join(self.cur_details).strip() or "Kredobank"
        self.transactions.append(
            Transaction(
                date=self.cur_date,
                doc_number=self.cur_doc,
                details=details,
                amount=amount_to_minor(amount_str),
                currency=self.currency,
            )
        )
        self.reset_pending()
        self.at_page_start = False

    def try_parse_full_line(self, line: str) -> bool:
        """Process a line with all transaction fields if it matches the pattern."""
        full_match = _RE_FULL_LINE.match(line)
        if full_match is None:
            return False
        self.reset_pending()
        self.at_page_start = False
        parsed_date = parse_date(full_match.group(1))
        if parsed_date is not None:
            details = full_match.group(3).strip() or "Kredobank"
            self.transactions.append(
                Transaction(
                    date=parsed_date,
                    doc_number=full_match.group(2),
                    details=details,
                    amount=amount_to_minor(full_match.group(4)),
                    currency=self.currency,
                )
            )
        return True

    def consume_date_line(self, raw_lines: Sequence[str], idx: int, date_str: str) -> int:
        """Start a pending transaction and read its document number if it follows."""
        self.at_page_start = False
        self.cur_date = parse_date(date_str)
        self.cur_doc = None
        self.cur_details = []
        next_idx = idx + 1
        if self.cur_date is None:
            return next_idx
        while next_idx < len(raw_lines) and not raw_lines[next_idx].strip():
            next_idx += 1
        if next_idx < len(raw_lines):
            candidate = raw_lines[next_idx].strip()
            if _is_doc_number(candidate):
                self.cur_doc = candidate
                return next_idx + 1
        return next_idx

    def process_line(self, raw_lines: Sequence[str], idx: int, line: str) -> int:
        """Process a transaction line and return the next line index."""
        amount_match = RE_AMOUNT.match(line)
        if amount_match is not None and self.cur_date is not None and self.cur_doc is not None:
            self.flush(amount_match.group(1))
            return idx + 1

        if self.try_parse_full_line(line):
            return idx + 1

        date_match = RE_DATE.match(line)
        if date_match is not None:
            return self.consume_date_line(raw_lines, idx, date_match.group(1))

        if self.cur_date is not None and self.cur_doc is None and _is_doc_number(line):
            self.cur_doc = line
        elif self.cur_date is not None and self.cur_doc is not None:
            self.cur_details.append(line)
        elif self.at_page_start and self.cur_date is None and self.transactions:
            prev = self.transactions[-1]
            self.transactions[-1] = replace(prev, details=f"{prev.details} {line}".strip())
        return idx + 1

    def process_page(
        self,
        raw_lines: Sequence[str],
        start_idx: int,
        *,
        is_continuation_page: bool,
    ) -> bool:
        """Process a page and report whether it contains the statement footer."""
        self.at_page_start = is_continuation_page
        idx = start_idx
        while idx < len(raw_lines):
            line = raw_lines[idx].strip()
            if not line:
                idx += 1
                continue
            if line.startswith(FOOTER_START):
                return True
            if _should_skip(line):
                idx += 1
                continue
            idx = self.process_line(raw_lines, idx, line)
        return False


def parse_statement_text(
    text: str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> Statement:
    """Parse extracted Kredobank statement text into a structured statement.

    Use details mode to extract card fields after joining the page text.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    pages = [page.split("\n") for page in normalized.split("\f")]

    bounds = _find_table_bounds(pages[0]) if pages else None
    header_lines = pages[0][: bounds[0]] if bounds is not None else pages[0]
    summary, header_currency = _parse_summary(header_lines)
    resolved_currency: Currency = currency or header_currency or "UAH"

    state = _ParserState(currency=resolved_currency)
    for page_idx, raw_lines in enumerate(pages):
        start_idx = bounds[1] if (page_idx == 0 and bounds is not None) else 0
        stopped = state.process_page(
            raw_lines,
            start_idx,
            is_continuation_page=page_idx > 0,
        )
        if stopped:
            break

    statement = Statement(transactions=tuple(state.transactions), summary=summary)
    return apply_parse_mode(statement, mode)


def parse_statement_pdf(
    path: Path | str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> Statement:
    """Extract and parse a Kredobank PDF statement file."""
    return parse_statement_text(extract_text(path), currency=currency, mode=mode)


def parse_statement(
    path: Path | str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> Statement:
    """Parse a Kredobank PDF or XLSX statement based on its file suffix."""
    resolved = Path(path).resolve()
    if not resolved.exists():
        msg = f"Statement file not found: {resolved}"
        raise FileNotFoundError(msg)
    if resolved.is_dir():
        msg = f"Expected a statement file, got a directory: {resolved}"
        raise IsADirectoryError(msg)

    suffix = resolved.suffix.lower()
    if suffix == ".pdf":
        return parse_statement_pdf(resolved, currency=currency, mode=mode)
    if suffix == ".xlsx":
        return parse_statement_xlsx(resolved, currency=currency, mode=mode)
    if suffix == ".xls":
        msg = "Legacy .xls format is unsupported; convert to .xlsx or use PDF."
        raise ValueError(msg)
    msg = f"Unsupported statement format: {resolved.suffix or resolved.name}"
    raise ValueError(msg)


def parse_file(
    path: Path | str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> list[Transaction]:
    """Return the transactions from a Kredobank PDF or XLSX statement."""
    return list(parse_statement(path, currency=currency, mode=mode).transactions)


def parse_text(
    text: str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> list[Transaction]:
    """Parse extracted Kredobank statement text and return its transactions."""
    return list(parse_statement_text(text, currency=currency, mode=mode).transactions)


def parse_pdf(
    path: Path | str, *, currency: Currency | None = None, mode: ParseMode = "raw"
) -> list[Transaction]:
    """Extract and parse a Kredobank PDF statement file into a list of transactions."""
    return list(parse_statement_pdf(path, currency=currency, mode=mode).transactions)
