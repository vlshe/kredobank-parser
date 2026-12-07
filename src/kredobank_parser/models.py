"""Domain models for parsed Kredobank account statements."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

type Currency = Literal["UAH", "USD", "EUR"]
type OutputFormat = Literal["json", "csv"]


@dataclass(frozen=True, slots=True)
class Transaction:
    """Single transaction entry from a Kredobank statement."""

    date: date
    doc_number: str
    details: str
    amount: int
    currency: Currency = "UAH"

    def to_dict(self) -> dict[str, str | int]:
        """Serialize the transaction to a JSON/CSV-ready dictionary."""
        return {
            "date": self.date.isoformat(),
            "doc_number": self.doc_number,
            "details": self.details,
            "amount": self.amount,
            "currency": self.currency,
        }


@dataclass(frozen=True, slots=True)
class StatementSummary:
    """Non-PII metadata and balance totals from a statement header."""

    account_iban: str
    currency: Currency
    period_start: date
    period_end: date
    generated_at: datetime | None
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
