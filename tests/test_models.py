"""Unit tests for Kredobank statement domain models."""

from dataclasses import FrozenInstanceError
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from kredobank_parser.models import Statement, StatementSummary, Transaction

_KYIV_TZ = ZoneInfo("Europe/Kyiv")


def test_transaction_defaults_and_serialization() -> None:
    """Verify that unset details fields leave the default output in raw mode."""
    txn = Transaction(
        date=date(2024, 3, 14),
        doc_number="74829103",
        details="POS payment",
        amount=-41235,
    )
    assert txn.currency == "UAH"
    raw = {
        "date": "2024-03-14",
        "doc_number": "74829103",
        "details": "POS payment",
        "amount": -41235,
        "currency": "UAH",
    }
    assert txn.to_dict() == txn.to_dict(mode="raw") == raw
    assert txn.to_dict(mode="details") == {
        **raw,
        "posted_date": None,
        "operation_at": None,
        "original_amount": None,
        "original_currency": None,
        "operation": None,
        "terminal_id": None,
        "acquirer": None,
        "merchant": None,
        "merchant_ref": None,
        "card_bin": None,
        "card_last4": None,
    }


def test_transaction_details_serialization() -> None:
    """Verify ISO dates, details field order, and the explicit raw override."""
    txn = Transaction(
        date=date(2026, 3, 12),
        doc_number="DEMO-001",
        details="Synthetic card purchase",
        amount=-4321,
        posted_date=date(2026, 3, 14),
        operation_at=datetime(2026, 3, 12, 9, 15, 30, tzinfo=_KYIV_TZ),
        original_amount=123,
        original_currency="PLN",
        operation="POS",
        terminal_id="TEST001",
        acquirer="DEMO ACQUIRER",
        merchant="DEMO SHOP",
        merchant_ref="DEMO_REF",
        card_bin="4242",
        card_last4="8421",
    )
    raw = {
        "date": "2026-03-12",
        "doc_number": "DEMO-001",
        "details": "Synthetic card purchase",
        "amount": -4321,
        "currency": "UAH",
    }
    details = {
        **raw,
        "posted_date": "2026-03-14",
        "operation_at": "2026-03-12T09:15:30+02:00",
        "original_amount": 123,
        "original_currency": "PLN",
        "operation": "POS",
        "terminal_id": "TEST001",
        "acquirer": "DEMO ACQUIRER",
        "merchant": "DEMO SHOP",
        "merchant_ref": "DEMO_REF",
        "card_bin": "4242",
        "card_last4": "8421",
    }
    assert list(txn.to_dict().items()) == list(details.items())
    assert list(txn.to_dict(mode="details").items()) == list(details.items())
    assert list(txn.to_dict(mode="raw").items()) == list(raw.items())


def test_transaction_is_frozen() -> None:
    """Ensure Transaction rejects attribute mutation."""
    txn = Transaction(
        date=date(2024, 3, 14),
        doc_number="74829103",
        details="POS payment",
        amount=-8900,
    )
    with pytest.raises(FrozenInstanceError):
        txn.amount = 0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        txn.posted_date = date(2024, 3, 15)  # type: ignore[misc]
    assert not hasattr(txn, "__dict__")


def test_statement_reconciliation() -> None:
    """Verify income/expense totals and reconciliation on a balanced statement."""
    summary = StatementSummary(
        account_iban="UA541098237654321098765432101",
        currency="UAH",
        period_start=date(2024, 3, 1),
        period_end=date(2024, 3, 31),
        generated_at=datetime(2024, 3, 31, 9, 14, 27, tzinfo=_KYIV_TZ),
        opening_balance=478219,
        closing_balance=513719,
        credit_limit=0,
        debt=0,
        total_expenses=64500,
        total_income=100000,
    )
    txns = (
        Transaction(date=date(2024, 3, 5), doc_number="74829104", details="In", amount=100000),
        Transaction(date=date(2024, 3, 9), doc_number="74829105", details="Out", amount=-64500),
    )
    statement = Statement(transactions=txns, summary=summary)
    assert statement.computed_income == 100000
    assert statement.computed_expenses == 64500
    assert statement.is_balanced() is True
    assert summary.to_dict()["generated_at"] == "2024-03-31T09:14:27+03:00"


def test_statement_unbalanced_and_without_summary() -> None:
    """Verify reconciliation detects mismatches and passes when summary is absent."""
    summary = StatementSummary(
        account_iban="UA541098237654321098765432101",
        currency="UAH",
        period_start=date(2024, 3, 1),
        period_end=date(2024, 3, 31),
        generated_at=None,
        opening_balance=478219,
        closing_balance=478219,
        credit_limit=0,
        debt=0,
        total_expenses=0,
        total_income=0,
    )
    txn = Transaction(date=date(2024, 3, 5), doc_number="74829104", details="Out", amount=-315)
    assert Statement(transactions=(txn,), summary=summary).is_balanced() is False
    assert Statement(transactions=(txn,), summary=None).is_balanced() is True
    assert summary.to_dict()["generated_at"] is None
