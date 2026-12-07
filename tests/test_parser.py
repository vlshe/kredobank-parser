"""Unit tests for Kredobank statement text and PDF parsing."""

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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
