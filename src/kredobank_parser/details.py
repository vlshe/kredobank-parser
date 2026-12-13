"""Extract card operation details from Kredobank transaction descriptions."""

import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime

from kredobank_parser._common import KYIV_TZ, amount_to_minor
from kredobank_parser.models import ParseMode, Statement, Transaction

__all__ = ["CARD_RE", "CardDetails", "apply_parse_mode", "enrich", "parse_card_details"]

logger = logging.getLogger(__name__)

_MAX_POSTING_GAP_DAYS = 31

CARD_RE = re.compile(
    r"""
    Сума\s+(?P<orig_amount>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+
    (?P<orig_currency>[A-Z]{3})\s+
    Дата\.(?P<date>\d{8})\s+(?P<time>\d{6}),\s*
    Код\s+(?P<op>[^\n]+?)\s+
    (?P<terminal_id>\S+)\\(?P<acquirer>[^\\]+)\\(?P<merchant>[^\\]+)\\(?P<merchant_ref>[^,\\]+),
    \s*№\s*(?P<card_bin>\d{4})\s+\*{4}\s+(?P<card_last4>\d{4})
    """,
    re.VERBOSE,
)


@dataclass(frozen=True, slots=True)
class CardDetails:
    """Structured data from a card operation description."""

    operation_at: datetime | None
    original_amount: int
    original_currency: str
    operation: str
    terminal_id: str
    acquirer: str
    merchant: str
    merchant_ref: str
    card_bin: str
    card_last4: str


def parse_card_details(details: str) -> CardDetails | None:
    """Parse card fields without changing the original description."""
    normalized = (
        details.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\xa0", " ")
    )
    match = CARD_RE.search(normalized)
    if match is None:
        return None
    operation_at: datetime | None
    try:
        operation_at = datetime.strptime(
            match.group("date") + match.group("time"), "%m%d%Y%H%M%S"
        ).replace(tzinfo=KYIV_TZ)
    except ValueError:
        logger.warning("Ignoring invalid card operation timestamp")
        operation_at = None

    return CardDetails(
        operation_at=operation_at,
        original_amount=amount_to_minor(match.group("orig_amount")),
        original_currency=match.group("orig_currency"),
        operation=match.group("op").strip(),
        terminal_id=match.group("terminal_id").strip(),
        acquirer=match.group("acquirer").strip(),
        merchant=match.group("merchant").strip(),
        merchant_ref=match.group("merchant_ref").strip(),
        card_bin=match.group("card_bin"),
        card_last4=match.group("card_last4"),
    )


def enrich(txn: Transaction) -> Transaction:
    """Add the posting date and available card fields to a transaction copy."""
    posted_date = txn.date
    card = parse_card_details(txn.details)
    if card is None:
        return replace(txn, posted_date=posted_date)

    effective_date = posted_date
    operation_at = card.operation_at
    if operation_at is not None:
        op_date = operation_at.date()
        gap_days = (posted_date - op_date).days
        if 0 <= gap_days <= _MAX_POSTING_GAP_DAYS:
            effective_date = op_date
        else:
            logger.warning(
                "Ignoring card operation date for document %s: operation date %s, posting date %s",
                txn.doc_number,
                op_date,
                posted_date,
            )
            operation_at = None

    return replace(
        txn,
        date=effective_date,
        posted_date=posted_date,
        operation_at=operation_at,
        original_amount=card.original_amount,
        original_currency=card.original_currency,
        operation=card.operation,
        terminal_id=card.terminal_id,
        acquirer=card.acquirer,
        merchant=card.merchant,
        merchant_ref=card.merchant_ref,
        card_bin=card.card_bin,
        card_last4=card.card_last4,
    )


def apply_parse_mode(statement: Statement, mode: ParseMode) -> Statement:
    """Enrich statement transactions only in details mode."""
    if mode == "raw":
        return statement
    return replace(statement, transactions=tuple(enrich(txn) for txn in statement.transactions))
