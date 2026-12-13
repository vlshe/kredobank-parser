"""Unit tests for Kredobank statement text and PDF parsing."""

import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kredobank_parser.models import Transaction
from kredobank_parser.parser import (
    parse_pdf,
    parse_statement_pdf,
    parse_statement_text,
    parse_text,
)
from tests.synthetic import (
    SyntheticConfig,
    SyntheticRow,
    build_statement_pdf,
    build_statement_text,
    default_synthetic_rows,
)

_KYIV_TZ = ZoneInfo("Europe/Kyiv")
_CARD_DETAIL_LINES = (
    r"Сума 12.34 EUR Дата.03102024 091530, Код  Оплата в POS-терміналі DEMO-T1\DEMO ACQUIRER\DEMO",
    r"MARKET\DEMO-REF, №",
    "4242 ****",
    "8421",
)
_CARD_DETAILS = " ".join(_CARD_DETAIL_LINES)


def _assert_card_fields(txn: Transaction) -> None:
    """Check all card fields other than the operation timestamp."""
    assert txn.original_amount == 1234
    assert txn.original_currency == "EUR"
    assert txn.operation == "Оплата в POS-терміналі"
    assert txn.terminal_id == "DEMO-T1"
    assert txn.acquirer == "DEMO ACQUIRER"
    assert txn.merchant == "DEMO MARKET"
    assert txn.merchant_ref == "DEMO-REF"
    assert txn.card_bin == "4242"
    assert txn.card_last4 == "8421"


def test_parse_synthetic_multipage_statement_text() -> None:
    """Verify full multi-page statement parsing, stitching, and reconciliation."""
    rows = default_synthetic_rows()
    text = build_statement_text(rows)
    statement = parse_statement_text(text)

    assert statement.summary is not None
    assert statement.summary.account_iban == "UA541098237654321098765432101"
    assert statement.summary.currency == "UAH"
    assert statement.summary.period_start == date(2024, 3, 1)
    assert statement.summary.period_end == date(2024, 5, 31)
    assert statement.summary.generated_at == datetime(2024, 5, 31, 9, 14, 27, tzinfo=_KYIV_TZ)
    assert statement.is_balanced() is True

    txns = statement.transactions
    assert len(txns) == len(rows)
    assert [t.doc_number for t in txns] == [r.doc_number for r in rows]
    assert [t.amount for t in txns] == [r.amount_minor for r in rows]

    assert txns[0].details.endswith("8421")
    assert txns[0].amount == -41235

    assert txns[2].doc_number == "74891204"
    assert txns[2].details.endswith("розрахунковий документ підтверджено)")
    assert txns[2].amount == 9321780

    assert txns[3].doc_number == "IB58391042"
    assert txns[3].amount == -3500000
    assert txns[4].doc_number == "IB58391099"
    assert txns[4].amount == -17500
    assert txns[6].doc_number == "614829305.1"
    assert txns[6].amount == 1800000

    assert all("офіційному сайті банку" not in t.details for t in txns)
    assert all("Тестовий Клієнт" not in t.details for t in txns)


def test_parse_synthetic_multipage_pdf(tmp_path: Path) -> None:
    """Verify end-to-end PDF parsing, currency auto-detection, and override."""
    rows = default_synthetic_rows()
    pdf_path = build_statement_pdf(
        tmp_path / "statement.pdf",
        rows,
        SyntheticConfig(currency="EUR"),
    )

    statement = parse_statement_pdf(pdf_path)
    assert statement.summary is not None
    assert statement.summary.currency == "EUR"
    assert statement.is_balanced() is True
    assert len(statement.transactions) == len(rows)
    assert all(t.currency == "EUR" for t in statement.transactions)
    assert statement.transactions[2].details.endswith("розрахунковий документ підтверджено)")

    overridden = parse_pdf(pdf_path, currency="USD")
    assert all(t.currency == "USD" for t in overridden)


def test_parse_single_line_and_clears_stale_state() -> None:
    """Verify single-line transaction parsing clears incomplete multi-line state."""
    text = """
09.04.2024
8192045
orphan detail without amount
14.04.2024 8192310 Надходження одним рядком 42,715.80
15.04.2024 IB409182 Service charge -1275.00
"""
    txns = parse_text(text)
    assert len(txns) == 2
    assert txns[0].date == date(2024, 4, 14)
    assert txns[0].doc_number == "8192310"
    assert txns[0].amount == 4271580
    assert "orphan" not in txns[0].details
    assert txns[1].doc_number == "IB409182"
    assert txns[1].amount == -127500


def test_parse_generalized_skip_rules_and_preserved_details() -> None:
    """Verify arbitrary IBAN, period, and page markers skip without dropping details."""
    text = """
Рух коштів за рахунком
Рахунок
UA824719301234567890123456789
Валюта рахунку
USD
Період
з 14.04.2024 р. по 29.04.2024 р.
-- 4 of 12 --
18.04.2024
8294102
Дата угоди 11.04.2024 згідно договору
Оплата послуг контрагента 619482
-1340.25
-- 5 of 12 --
"""
    txns = parse_text(text)
    assert len(txns) == 1
    assert txns[0].currency == "USD"
    assert "Дата угоди" in txns[0].details
    assert "контрагента" in txns[0].details
    assert "619482" in txns[0].details
    assert txns[0].amount == -134025


def test_parse_invalid_date_and_empty_input() -> None:
    """Ensure empty inputs, invalid dates, and truncated EOF rows do not fail."""
    assert parse_text("") == []
    assert parse_text("Рух коштів за рахунком\nUAH") == []

    bad_date_text = """
31.02.2024
83019241
Invalid calendar day
-100.00
05.05.2024
83019242
Valid row
-230.40
06.05.2024
83019243
Truncated trailing row at EOF
"""
    txns = parse_text(bad_date_text)
    assert len(txns) == 1
    assert txns[0].date == date(2024, 5, 5)
    assert txns[0].amount == -23040


def test_parse_unbalanced_statement_detected() -> None:
    """Ensure mismatched summary closing balance marks statement unbalanced."""
    rows = (
        SyntheticRow(
            date_str="04.03.2024",
            doc_number="74829103",
            detail_lines=("POS payment",),
            amount_minor=-51200,
        ),
    )
    text = build_statement_text(
        rows,
        SyntheticConfig(opening_balance=200000, closing_balance_override=99999),
    )
    statement = parse_statement_text(text)
    assert statement.summary is not None
    assert statement.is_balanced() is False


def test_parse_text_details_mode() -> None:
    """Use the operation date for a card payment without changing the ledger amount."""
    text = build_statement_text(
        (
            SyntheticRow("12.03.2024", "DEMO-DOC", (_CARD_DETAILS,), -4321),
            SyntheticRow("13.03.2024", "DEMO-BANK", ("Synthetic bank transfer",), 5000),
        ),
    )

    statement = parse_statement_text(text, mode="details")
    card, transfer = statement.transactions
    _assert_card_fields(card)
    assert card.date == date(2024, 3, 10)
    assert card.posted_date == date(2024, 3, 12)
    assert card.operation_at == datetime(2024, 3, 10, 9, 15, 30, tzinfo=_KYIV_TZ)
    assert card.doc_number == "DEMO-DOC"
    assert card.details == _CARD_DETAILS
    assert card.amount == -4321
    assert card.currency == "UAH"
    assert transfer == Transaction(
        date(2024, 3, 13),
        "DEMO-BANK",
        "Synthetic bank transfer",
        5000,
        posted_date=date(2024, 3, 13),
    )
    assert statement.summary is not None
    assert statement.is_balanced() is True
    assert parse_text(text, mode="details") == [card, transfer]

    raw_statement = parse_statement_text(text)
    assert raw_statement == parse_statement_text(text, mode="raw")
    assert raw_statement.transactions[0] == Transaction(
        date(2024, 3, 12),
        "DEMO-DOC",
        _CARD_DETAILS,
        -4321,
    )


@pytest.mark.parametrize(
    "spill_to_next_page",
    [pytest.param(False, id="wrapped"), pytest.param(True, id="page-overflow")],
)
def test_parse_pdf_details_mode(tmp_path: Path, *, spill_to_next_page: bool) -> None:
    """Extract card fields after joining lines within and across PDF pages."""
    detail_lines = _CARD_DETAIL_LINES[:2] if spill_to_next_page else _CARD_DETAIL_LINES
    overflow_lines = _CARD_DETAIL_LINES[2:] if spill_to_next_page else ()
    rows = (SyntheticRow("12.03.2024", "DEMO-DOC", detail_lines, -4321, overflow_lines),)
    pdf_path = build_statement_pdf(tmp_path / "statement.pdf", rows)

    statement = parse_statement_pdf(pdf_path, mode="details")
    (card,) = statement.transactions
    _assert_card_fields(card)
    assert card.date == date(2024, 3, 10)
    assert card.posted_date == date(2024, 3, 12)
    assert card.operation_at == datetime(2024, 3, 10, 9, 15, 30, tzinfo=_KYIV_TZ)
    assert card.doc_number == "DEMO-DOC"
    assert card.amount == -4321
    assert statement.summary is not None
    assert statement.is_balanced() is True
    assert parse_pdf(pdf_path, mode="details") == [card]


@pytest.mark.parametrize(
    "operation_date",
    [
        pytest.param("02302024", id="invalid-date"),
        pytest.param("03132024", id="future-date"),
        pytest.param("02092024", id="32-day-gap"),
    ],
)
def test_parse_details_rejects_card_operation_date(
    operation_date: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep the card fields and warn without logging the card details."""
    details = _CARD_DETAILS.replace("03102024", operation_date)
    rows = (SyntheticRow("12.03.2024", "DEMO-DOC", (details,), -4321),)

    (card,) = parse_text(build_statement_text(rows), mode="details")
    _assert_card_fields(card)
    assert card.date == card.posted_date == date(2024, 3, 12)
    assert card.operation_at is None
    assert card.details == details
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    for private_value in (details, "4242", "8421", "DEMO-T1", "DEMO MARKET", "DEMO-REF"):
        assert private_value not in caplog.text
