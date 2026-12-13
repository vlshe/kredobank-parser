"""Provide constants and conversions shared by statement parsers."""

import logging
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import cast
from zoneinfo import ZoneInfo

from kredobank_parser.models import Currency

__all__ = [
    "CURRENCIES",
    "FOOTER_START",
    "KYIV_TZ",
    "RE_AMOUNT",
    "RE_DATE",
    "RE_GENERATED_AT",
    "RE_IBAN",
    "RE_PERIOD",
    "SUMMARY_AMOUNT_PREFIXES",
    "amount_to_minor",
    "parse_currency",
    "parse_date",
    "parse_generated_at",
    "parse_period",
]

logger = logging.getLogger(__name__)

KYIV_TZ = ZoneInfo("Europe/Kyiv")
CURRENCIES: frozenset[str] = frozenset({"UAH", "USD", "EUR"})
FOOTER_START = "Вклади гарантуються"
SUMMARY_AMOUNT_PREFIXES: tuple[tuple[str, str], ...] = (
    ("Баланс на початок періоду", "opening_balance"),
    ("Баланс на кінець періоду", "closing_balance"),
    ("Кредитний ліміт", "credit_limit"),
    ("Заборгованість", "debt"),
    ("Сума витрат за період", "total_expenses"),
    ("Сума зарахувань за період", "total_income"),
)

RE_DATE = re.compile(r"^(\d{2}\.\d{2}\.\d{4})$")
RE_AMOUNT = re.compile(r"^(-?(?:\d{1,3}(?:,\d{3})*|\d+)\.\d{2})$")
RE_IBAN = re.compile(r"^UA\d{27}$")
RE_PERIOD = re.compile(r"^з\s+(\d{2}\.\d{2}\.\d{4})\s*р?\.?\s+по\s+(\d{2}\.\d{2}\.\d{4})\s*р?\.?$")
RE_GENERATED_AT = re.compile(r"^(\d{2}\.\d{2}\.\d{4})\s*р?\.?\s+(\d{2}:\d{2}:\d{2})$")


def amount_to_minor(value: str | int | float | Decimal) -> int:  # noqa: PYI041
    """Convert an amount to minor units with half-up rounding."""
    if isinstance(value, str):
        dec = Decimal("".join(value.replace(",", "").split()))
    elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        dec = Decimal(str(value))
    else:
        msg = "Expected a string or a number for the amount"
        raise TypeError(msg)
    return int((dec * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_date(value: str | date | datetime) -> date | None:
    """Return the calendar date from a date, timestamp, or DD.MM.YYYY string."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        day, month, year = (int(part) for part in value.split("."))
        parsed = date(year, month, day)
    except ValueError:
        logger.warning("Skipping invalid statement date")
        return None
    return parsed


def parse_period(raw: str | None) -> tuple[date, date] | None:
    """Return the start and end dates from a statement period."""
    if raw is None:
        return None
    match = RE_PERIOD.match(raw)
    if match is None:
        return None
    start = parse_date(match.group(1))
    end = parse_date(match.group(2))
    if start is None or end is None:
        return None
    return (start, end)


def parse_generated_at(raw: str | None) -> datetime | None:
    """Return the statement generation timestamp in the Kyiv time zone."""
    if raw is None:
        return None
    match = RE_GENERATED_AT.match(raw)
    if match is None:
        return None
    parsed_day = parse_date(match.group(1))
    if parsed_day is None:
        return None
    hour, minute, second = (int(part) for part in match.group(2).split(":"))
    return datetime(
        parsed_day.year,
        parsed_day.month,
        parsed_day.day,
        hour,
        minute,
        second,
        tzinfo=KYIV_TZ,
    )


def parse_currency(raw: str | None) -> Currency | None:
    """Return a supported account currency code."""
    if raw is not None and raw in CURRENCIES:
        return cast("Currency", raw)
    return None
