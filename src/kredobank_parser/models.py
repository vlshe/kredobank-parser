"""Domain models for parsed Kredobank account statements."""

import datetime as dt
from dataclasses import dataclass
from typing import Literal

__all__ = ["Currency", "OutputFormat", "ParseMode", "Statement", "StatementSummary", "Transaction"]

type Currency = Literal["UAH", "USD", "EUR"]
type OutputFormat = Literal["json", "csv"]
type ParseMode = Literal["raw", "details"]


@dataclass(frozen=True, slots=True)
class Transaction:
    """Single transaction entry from a Kredobank statement."""

    date: dt.date
    doc_number: str
    details: str
    amount: int
    currency: Currency = "UAH"
    posted_date: dt.date | None = None
    operation_at: dt.datetime | None = None
    original_amount: int | None = None
    original_currency: str | None = None
    operation: str | None = None
    terminal_id: str | None = None
    acquirer: str | None = None
    merchant: str | None = None
    merchant_ref: str | None = None
    card_bin: str | None = None
    card_last4: str | None = None

    def to_dict(self, *, mode: ParseMode | None = None) -> dict[str, str | int | None]:
        """Serialize the transaction using the requested or inferred mode."""
        effective_mode = (
            mode if mode is not None else ("raw" if self.posted_date is None else "details")
        )
        output: dict[str, str | int | None] = {
            "date": self.date.isoformat(),
            "doc_number": self.doc_number,
            "details": self.details,
            "amount": self.amount,
            "currency": self.currency,
        }
        if effective_mode == "details":
            output.update(
                {
                    "posted_date": self.posted_date.isoformat() if self.posted_date else None,
                    "operation_at": self.operation_at.isoformat() if self.operation_at else None,
                    "original_amount": self.original_amount,
                    "original_currency": self.original_currency,
                    "operation": self.operation,
                    "terminal_id": self.terminal_id,
                    "acquirer": self.acquirer,
                    "merchant": self.merchant,
                    "merchant_ref": self.merchant_ref,
                    "card_bin": self.card_bin,
                    "card_last4": self.card_last4,
                },
            )
        return output


@dataclass(frozen=True, slots=True)
class StatementSummary:
    """Non-PII metadata and balance totals from a statement header."""

    account_iban: str
    currency: Currency
    period_start: dt.date
    period_end: dt.date
    generated_at: dt.datetime | None
    opening_balance: int
    closing_balance: int
    credit_limit: int
    debt: int
    total_expenses: int
    total_income: int

    def to_dict(self) -> dict[str, str | int | None]:
        """Serialize the statement summary to a JSON-ready dictionary."""
        return {
            "account_iban": self.account_iban,
            "currency": self.currency,
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "generated_at": self.generated_at.isoformat() if self.generated_at else None,
            "opening_balance": self.opening_balance,
            "closing_balance": self.closing_balance,
            "credit_limit": self.credit_limit,
            "debt": self.debt,
            "total_expenses": self.total_expenses,
            "total_income": self.total_income,
        }


@dataclass(frozen=True, slots=True)
class Statement:
    """Parsed Kredobank statement with transactions and optional header summary."""

    transactions: tuple[Transaction, ...]
    summary: StatementSummary | None = None

    @property
    def computed_income(self) -> int:
        """Return total credited amount in minor units across all transactions."""
        return sum(t.amount for t in self.transactions if t.amount > 0)

    @property
    def computed_expenses(self) -> int:
        """Return total debited magnitude in minor units across all transactions."""
        return sum(-t.amount for t in self.transactions if t.amount < 0)

    def is_balanced(self) -> bool:
        """Return whether parsed transactions reconcile against header totals."""
        if self.summary is None:
            return True
        return (
            self.computed_income == self.summary.total_income
            and self.computed_expenses == self.summary.total_expenses
            and self.summary.opening_balance + self.computed_income - self.computed_expenses
            == self.summary.closing_balance
        )
