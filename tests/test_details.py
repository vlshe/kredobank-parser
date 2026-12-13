"""Test card enrichment and shared statement conversions with synthetic data."""

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from kredobank_parser._common import (
    amount_to_minor,
    parse_currency,
    parse_date,
    parse_generated_at,
    parse_period,
)
from kredobank_parser.details import CardDetails, apply_parse_mode, enrich, parse_card_details
from kredobank_parser.models import Statement, Transaction

_MERCHANT = 'DEMO  SHOP "NORTH_WING"'


def _description(
    operation: str = "Оплата в POS-терміналі",
    amount: str = "1,234.565 UAH",
    stamp: str = "03122026 091530",
) -> str:
    """Build a synthetic card description with statement line breaks."""
    return (
        f"Synthetic prefix\r\nСума\xa0{amount}\rДата.{stamp},\n"
        f"Код  {operation} DEMO001\\ DEMO ACQUIRER \\ {_MERCHANT} \\ DEMO_REF ,"
        " №\n4242 ****\n8421"
    )


@pytest.mark.parametrize(
    ("operation", "original", "original_currency", "original_amount"),
    [
        pytest.param("Оплата в POS-терміналі", "1,234.565 EUR", "EUR", 123457, id="pos-eur"),
        pytest.param("Оплата в POS-терміналі", "12.34 PLN", "PLN", 1234, id="pos-pln"),
        pytest.param("Операція в банкоматі", "70 UAH", "UAH", 7000, id="atm"),
        pytest.param("Переказ з картки на картку", "25.00 UAH", "UAH", 2500, id="transfer"),
    ],
)
def test_parse_card_operations(
    operation: str,
    original: str,
    original_currency: str,
    original_amount: int,
) -> None:
    """Extract fields without collapsing merchant spaces or changing the account amount."""
    description = _description(operation, original)
    expected = CardDetails(
        operation_at=datetime(2026, 3, 12, 9, 15, 30, tzinfo=ZoneInfo("Europe/Kyiv")),
        original_amount=original_amount,
        original_currency=original_currency,
        operation=operation,
        terminal_id="DEMO001",
        acquirer="DEMO ACQUIRER",
        merchant=_MERCHANT,
        merchant_ref="DEMO_REF",
        card_bin="4242",
        card_last4="8421",
    )
    assert parse_card_details(description) == expected

    txn = Transaction(date(2026, 3, 14), "DEMO-001", description, -4321, "USD")
    result = enrich(txn)
    assert result.original_amount == original_amount
    assert result.original_currency == original_currency
    assert (result.doc_number, result.details, result.amount, result.currency) == (
        txn.doc_number,
        txn.details,
        txn.amount,
        txn.currency,
    )


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("03122026 091530", "2026-03-12T09:15:30+02:00"),
        ("07122026 091530", "2026-07-12T09:15:30+03:00"),
    ],
)
def test_card_timestamp_uses_month_first_and_kyiv_offset(stamp: str, expected: str) -> None:
    """Interpret the month before the day and use the local seasonal offset."""
    card = parse_card_details(_description(stamp=stamp))
    assert card is not None
    assert card.operation_at is not None
    assert card.operation_at.isoformat() == expected


@pytest.mark.parametrize("gap_days", [0, 31, 32, -1])
def test_enrich_checks_posting_gap(gap_days: int, caplog: pytest.LogCaptureFixture) -> None:
    """Accept operation dates from zero to 31 days before the posting date."""
    op_date = date(2026, 3, 12)
    posted_date = op_date + timedelta(days=gap_days)
    txn = Transaction(posted_date, "DEMO-001", _description(), -4321)
    result = enrich(txn)

    assert result.posted_date == posted_date
    assert result.merchant == _MERCHANT
    if gap_days in {0, 31}:
        assert result.date == op_date
        assert result.operation_at is not None
        assert result.operation_at.date() == op_date
        assert not caplog.records
    else:
        assert result.date == posted_date
        assert result.operation_at is None
        _assert_safe_warning(caplog, txn.details)
        assert txn.doc_number in caplog.text
        assert op_date.isoformat() in caplog.text
        assert posted_date.isoformat() in caplog.text


@pytest.mark.parametrize("stamp", ["13322025 091530", "03122026 250000"])
def test_invalid_card_timestamp_leaves_other_fields(
    stamp: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep the card data without the timestamp when the date or time is invalid."""
    description = _description(stamp=stamp)
    card = parse_card_details(description)
    assert card == CardDetails(
        operation_at=None,
        original_amount=123457,
        original_currency="UAH",
        operation="Оплата в POS-терміналі",
        terminal_id="DEMO001",
        acquirer="DEMO ACQUIRER",
        merchant=_MERCHANT,
        merchant_ref="DEMO_REF",
        card_bin="4242",
        card_last4="8421",
    )
    _assert_safe_warning(caplog, description)

    caplog.clear()
    posted_date = date(2026, 3, 14)
    result = enrich(Transaction(posted_date, "DEMO-001", description, -4321))
    assert result.date == result.posted_date == posted_date
    assert result.operation_at is None
    assert result.original_amount == 123457
    _assert_safe_warning(caplog, description)


def _assert_safe_warning(caplog: pytest.LogCaptureFixture, description: str) -> None:
    """Check that a warning does not expose synthetic private values."""
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    for private_value in (_MERCHANT, "4242", "8421", "Synthetic prefix", description):
        assert private_value not in record.getMessage()


def test_enrich_non_card_description() -> None:
    """Set the posting date without adding card fields to a non-card transaction."""
    txn = Transaction(date(2026, 3, 14), "DEMO-001", "Synthetic bank transfer", 100)
    assert parse_card_details(txn.details) is None
    assert enrich(txn) == Transaction(
        txn.date, txn.doc_number, txn.details, txn.amount, txn.currency, posted_date=txn.date
    )


def test_apply_parse_mode() -> None:
    """Return the original statement in raw mode and enrich all rows in details mode."""
    posted_date = date(2026, 3, 14)
    rows = (
        Transaction(posted_date, "DEMO-001", _description(), -4321),
        Transaction(posted_date, "DEMO-002", "Synthetic bank transfer", 100),
    )
    statement = Statement(rows)
    assert apply_parse_mode(statement, "raw") is statement

    result = apply_parse_mode(statement, "details")
    assert result.summary is statement.summary
    assert [txn.doc_number for txn in result.transactions] == ["DEMO-001", "DEMO-002"]
    assert [txn.posted_date for txn in result.transactions] == [posted_date, posted_date]
    assert [txn.date for txn in result.transactions] == [date(2026, 3, 12), posted_date]
    assert all(txn.posted_date is None for txn in statement.transactions)


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (" \xa01,234.565 \t", 123457),
        ("1\xa0234.56", 123456),
        (2, 200),
        (1.005, 101),
        (Decimal("-1.005"), -101),
    ],
)
def test_amount_to_minor(amount: str | float | Decimal, expected: int) -> None:
    """Convert strings and numbers with decimal half-up rounding."""
    assert amount_to_minor(amount) == expected


def test_amount_to_minor_rejects_bool() -> None:
    """Reject a Boolean rather than treating it as an integer amount."""
    with pytest.raises(TypeError):
        amount_to_minor(value=True)


def test_parse_date_inputs(caplog: pytest.LogCaptureFixture) -> None:
    """Accept date values and warn without exposing an invalid input string."""
    expected = date(2026, 3, 12)
    assert parse_date("12.03.2026") == expected
    assert parse_date(expected) is expected
    assert parse_date(datetime(2026, 3, 12, 9, 15, tzinfo=ZoneInfo("Europe/Kyiv"))) == expected
    assert parse_date("Synthetic invalid date") is None
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "Synthetic invalid date" not in caplog.text


def test_parse_summary_fields() -> None:
    """Parse known summary formats and return no value for missing or unmatched fields."""
    assert parse_period("з 01.03.2026 р. по 31.03.2026 р.") == (
        date(2026, 3, 1),
        date(2026, 3, 31),
    )
    assert parse_period("з 01.03.2026 р. по 32.03.2026 р.") is None
    generated = parse_generated_at("31.03.2026р. 09:14:27")
    assert generated is not None
    assert generated.isoformat() == "2026-03-31T09:14:27+03:00"
    assert parse_generated_at("32.03.2026р. 09:14:27") is None
    assert parse_period(None) is None
    assert parse_generated_at(None) is None
    assert parse_currency(None) is None
    assert parse_period("bad") is None
    assert parse_generated_at("bad") is None
    assert parse_currency("PLN") is None
    assert [parse_currency(raw) for raw in ("UAH", "USD", "EUR")] == ["UAH", "USD", "EUR"]
