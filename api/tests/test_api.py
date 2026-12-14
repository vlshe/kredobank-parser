"""Verify the HTTP API with synthetic statements."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import gettempdir
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from api import kredobank
from api.main import app
from kredobank_parser import Statement, StatementSummary, Transaction

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from kredobank_parser.models import ParseMode

pytestmark = pytest.mark.anyio
PARSE_URL = "/v1/kredobank/parse"
SYNTHETIC_IBAN = "UA" + "0" * 27
type Row = tuple[str, str, str | None, float]


@pytest.fixture
def anyio_backend() -> str:
    """Run HTTP tests with the asyncio backend."""
    return "asyncio"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Provide a test client for one test."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as test_client:
        yield test_client


def _card_details(currency: str, amount: str, stamp: str = "01102025 101500") -> str:
    return (
        f"Сума {amount} {currency} Дата.{stamp}, "
        "Код DEMO TERM\\DEMO ACQUIRER\\DEMO SHOP\\REF, № 0000 **** 0000"
    )


def _build_xlsx(*rows: Row, closing_balance: float = 94.5) -> bytes:
    workbook = Workbook()
    sheet = workbook.worksheets[0]
    sheet.append(("Рахунок", SYNTHETIC_IBAN))
    sheet.append(("Валюта рахунку", "UAH"))
    sheet.append(("Період", "з 01.01.2025 по 31.01.2025"))
    sheet.append(("Баланс на початок періоду", 100))
    sheet.append(("Баланс на кінець періоду", closing_balance))
    sheet.append(("Кредитний ліміт", 0))
    sheet.append(("Заборгованість", 0))
    sheet.append(("Сума витрат за період", -sum(row[3] for row in rows if row[3] < 0)))
    sheet.append(("Сума зарахувань за період", sum(row[3] for row in rows if row[3] > 0)))
    sheet.append(("Дата", "Номер документа", "Деталі операції", "Сума у валюті рахунку"))
    for row in rows:
        sheet.append(row)
    with BytesIO() as buffer:
        workbook.save(buffer)
        workbook.close()
        return buffer.getvalue()


async def test_healthz(client: AsyncClient) -> None:
    """Return the status of the API."""
    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_parse_synthetic_xlsx(client: AsyncClient) -> None:
    """Return the statement summary and normalized transaction details."""
    foreign_debit = _card_details("EUR", "1.23")
    same_currency = _card_details("UAH", "1.00")
    foreign_credit = _card_details("EUR", "0.87")
    body = _build_xlsx(
        ("12.01.2025", "DEMO-1", foreign_debit, -5),
        ("13.01.2025", "DEMO-2", same_currency, 1),
        ("14.01.2025", "DEMO-3", None, -2.5),
        ("15.01.2025", "DEMO-4", foreign_credit, 1),
    )

    response = await client.post(
        f"{PARSE_URL}?format=xlsx",
        content=body,
        headers={"Content-Type": "application/octet-stream"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "content_sha256": sha256(body).hexdigest(),
        "summary": {
            "account_iban": SYNTHETIC_IBAN,
            "currency": "UAH",
            "period_start": "2025-01-01",
            "period_end": "2025-01-31",
            "opening_balance": 10000,
            "closing_balance": 9450,
        },
        "transactions": [
            {
                "external_id": "2025-01-12:DEMO-1",
                "transaction_date": "2025-01-10",
                "booked_at": "2025-01-10T10:15:00+02:00",
                "amount_minor": -500,
                "original_amount_minor": -123,
                "original_currency": "EUR",
                "description": foreign_debit,
                "payee": "DEMO SHOP",
            },
            {
                "external_id": "2025-01-13:DEMO-2",
                "transaction_date": "2025-01-10",
                "booked_at": "2025-01-10T10:15:00+02:00",
                "amount_minor": 100,
                "original_amount_minor": None,
                "original_currency": None,
                "description": same_currency,
                "payee": "DEMO SHOP",
            },
            {
                "external_id": "2025-01-14:DEMO-3",
                "transaction_date": "2025-01-14",
                "booked_at": None,
                "amount_minor": -250,
                "original_amount_minor": None,
                "original_currency": None,
                "description": "Kredobank",
                "payee": None,
            },
            {
                "external_id": "2025-01-15:DEMO-4",
                "transaction_date": "2025-01-10",
                "booked_at": "2025-01-10T10:15:00+02:00",
                "amount_minor": 100,
                "original_amount_minor": 87,
                "original_currency": "EUR",
                "description": foreign_credit,
                "payee": "DEMO SHOP",
            },
        ],
    }


async def test_pdf_normalizes_blank_document_numbers(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Allow blank PDF document numbers and remove the upload after parsing."""
    body = b"%PDF synthetic statement"
    parsed_files: list[Path] = []
    day = date(2025, 1, 1)
    row = Transaction(date=day, posted_date=day, doc_number="", details=" ", amount=-500)
    summary = StatementSummary(
        account_iban=f" ua {SYNTHETIC_IBAN[2:]} ",
        currency="UAH",
        period_start=day,
        period_end=day,
        generated_at=None,
        opening_balance=10000,
        closing_balance=9000,
        credit_limit=0,
        debt=0,
        total_expenses=1000,
        total_income=0,
    )

    def parse_statement(path: str, *, mode: ParseMode) -> Statement:
        upload = Path(path)
        assert upload.suffix == ".pdf"
        assert upload.parent == Path(gettempdir())
        assert upload.read_bytes() == body
        assert mode == "details"
        parsed_files.append(upload)
        return Statement((row, row), summary)

    monkeypatch.setattr(kredobank, "parse_statement", parse_statement)

    response = await client.post(f"{PARSE_URL}?format=pdf", content=body)

    assert response.status_code == 200
    result = response.json()
    assert result["summary"]["account_iban"] == SYNTHETIC_IBAN
    assert [row["external_id"] for row in result["transactions"]] == [None, None]
    assert all(row["description"] == "Kredobank" for row in result["transactions"])
    assert len(parsed_files) == 1
    assert not parsed_files[0].exists()


@pytest.mark.parametrize(
    ("file_format", "body"),
    [
        ("xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy"),
        ("xlsx", b"%PDF other format"),
        ("pdf", b"PK other format"),
        ("pdf", b""),
    ],
)
async def test_rejects_bad_magic(client: AsyncClient, file_format: str, body: bytes) -> None:
    """Reject a body that does not start with the expected file signature."""
    response = await client.post(PARSE_URL, params={"format": file_format}, content=body)

    assert response.status_code == 422
    assert response.json() == {"error": "invalid_magic_bytes"}


@pytest.mark.parametrize("params", [{"format": "csv"}, {"format": "xls"}, {}])
async def test_rejects_unsupported_format(client: AsyncClient, params: dict[str, str]) -> None:
    """Reject missing or unsupported file formats."""
    response = await client.post(PARSE_URL, params=params, content=b"PK")

    assert response.status_code == 422
    assert response.json() == {"error": "unsupported_format"}


async def test_rejects_missing_summary_before_checking_balance(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject a statement without a summary before it checks the balance."""
    statement = Mock(spec=Statement, summary=None)
    statement.is_balanced.side_effect = AssertionError("Balance check ran without a summary")
    monkeypatch.setattr(kredobank, "parse_statement", lambda _path, **_kwargs: statement)

    response = await client.post(f"{PARSE_URL}?format=xlsx", content=b"PK")

    assert response.status_code == 422
    assert response.json() == {"error": "missing_summary"}


@pytest.mark.parametrize(
    ("rows", "closing_balance", "error"),
    [
        ([("12.01.2025", "DEMO-1", "DEMO", -5)], 96, "unbalanced_statement"),
        ([("12.01.2025", "DEMO-1", "DEMO", 0)], 100, "zero_amount_transaction"),
        ([("12.01.2025", "DEMO-1", "DEMO", -5)] * 2, 90, "duplicate_external_id"),
    ],
)
async def test_rejects_invalid_statements(
    client: AsyncClient, rows: list[Row], closing_balance: float, error: str
) -> None:
    """Reject statements that do not pass transaction or balance checks."""
    body = _build_xlsx(*rows, closing_balance=closing_balance)

    response = await client.post(f"{PARSE_URL}?format=xlsx", content=body)

    assert response.status_code == 422
    assert response.json() == {"error": error}


@pytest.mark.parametrize("exception_type", [ValueError, TypeError, OSError, RuntimeError])
async def test_parser_errors_do_not_expose_statement_data(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exception_type: type[Exception],
) -> None:
    """Hide parser error details and remove the upload after a failure."""
    parsed_files: list[Path] = []
    sensitive_detail = f"synthetic private data {SYNTHETIC_IBAN}"

    def fail_parsing(path: str, *, mode: ParseMode) -> Statement:
        assert mode == "details"
        parsed_files.append(Path(path))
        raise exception_type(sensitive_detail)

    monkeypatch.setattr(kredobank, "parse_statement", fail_parsing)

    response = await client.post(f"{PARSE_URL}?format=xlsx", content=b"PK")

    assert response.status_code == 422
    assert response.json() == {
        "error": "parse_error",
        "detail": "Unable to parse the statement.",
    }
    assert sensitive_detail not in caplog.text
    assert len(parsed_files) == 1
    assert not parsed_files[0].exists()


async def test_suppresses_upstream_document_number_logs(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Do not log document numbers from parser warnings."""
    details = _card_details("EUR", "1.23", stamp="02012025 101500")
    body = _build_xlsx(("12.01.2025", "PRIVATE-DEMO-DOC", details, -5), closing_balance=95)

    response = await client.post(f"{PARSE_URL}?format=xlsx", content=body)

    assert response.status_code == 200
    assert response.json()["transactions"][0]["booked_at"] is None
    assert "PRIVATE-DEMO-DOC" not in caplog.text


async def test_malformed_pdf_does_not_log_parser_diagnostics(
    client: AsyncClient, capfd: pytest.CaptureFixture[str]
) -> None:
    """Suppress native parser diagnostics for a malformed PDF."""
    response = await client.post(f"{PARSE_URL}?format=pdf", content=b"%PDF-1.7\ninvalid\n")

    assert response.status_code == 422
    assert response.json()["error"] == "parse_error"
    assert capfd.readouterr() == ("", "")


async def test_rejects_oversized_payload_without_content_length(client: AsyncClient) -> None:
    """Reject a body that exceeds the limit without a Content-Length header."""

    async def body() -> AsyncIterator[bytes]:
        yield b"PK"
        for _ in range(10):
            yield b"\0" * (1024 * 1024)

    response = await client.post(f"{PARSE_URL}?format=xlsx", content=body())

    assert response.status_code == 413
    assert response.json() == {"error": "payload_too_large"}
