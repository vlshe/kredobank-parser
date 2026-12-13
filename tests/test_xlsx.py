"""Test Kredobank XLSX statement parsing with synthetic fixtures."""

from datetime import date, datetime
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from openpyxl import Workbook

import kredobank_parser
from kredobank_parser.models import ParseMode
from kredobank_parser.parser import parse_statement_pdf
from kredobank_parser.xlsx import parse_statement_xlsx, parse_xlsx
from tests.synthetic import (
    SyntheticConfig,
    SyntheticRow,
    build_statement_pdf,
    build_statement_xlsx,
    default_synthetic_rows,
)

_KYIV_TZ = ZoneInfo("Europe/Kyiv")
_OLE2_HEADER = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _make_card_description(
    operation: str,
    orig_amount: str,
    orig_currency: str,
    stamp: str,
    merchant: str = "DEMO MARKET",
) -> str:
    """Build a synthetic Kredobank card operation description."""
    return (
        f"Сума {orig_amount} {orig_currency} Дата.{stamp}, "
        f"Код {operation} DEMO001\\DEMO ACQUIRER\\{merchant}\\REF001, "
        "№ 4242 **** 8421"
    )


def test_parse_statement_xlsx_raw_mode(tmp_path: Path) -> None:
    """Parse a synthetic XLSX statement in raw mode and verify balance reconciliation."""
    xlsx_path = build_statement_xlsx(tmp_path / "statement.xlsx")
    statement = parse_statement_xlsx(xlsx_path, mode="raw")

    assert statement.summary is not None
    assert statement.summary.account_iban == "UA541098237654321098765432101"
    assert statement.summary.currency == "UAH"
    assert statement.summary.period_start == date(2024, 3, 1)
    assert statement.summary.period_end == date(2024, 5, 31)
    assert statement.summary.generated_at == datetime(2024, 5, 31, 9, 14, 27, tzinfo=_KYIV_TZ)
    assert statement.summary.opening_balance == 4782190
    assert statement.summary.credit_limit == 0
    assert statement.summary.debt == 0
    assert statement.is_balanced()

    expected_rows = default_synthetic_rows()
    assert len(statement.transactions) == len(expected_rows)
    assert [txn.doc_number for txn in statement.transactions] == [
        row.doc_number for row in expected_rows
    ]
    assert [txn.amount for txn in statement.transactions] == [
        row.amount_minor for row in expected_rows
    ]
    assert all(txn.currency == "UAH" for txn in statement.transactions)
    assert all(txn.posted_date is None for txn in statement.transactions)

    unsplit_path = build_statement_xlsx(
        tmp_path / "statement-unsplit.xlsx",
        split_detail_rows=False,
    )
    assert parse_statement_xlsx(unsplit_path) == statement


def test_split_detail_continuation_joins_with_single_space(tmp_path: Path) -> None:
    """Join a two-row split C:D recipient and purpose description without double spaces."""
    rows = (
        SyntheticRow(
            date_str="10.03.2024",
            doc_number="IB900100",
            detail_lines=("Отримувач: ТОВ Демо Сервіс ",),
            amount_minor=-125000,
            overflow_lines=("Оплата за замовлення № 42",),
        ),
    )
    xlsx_path = build_statement_xlsx(tmp_path / "split.xlsx", rows=rows, split_detail_rows=True)
    statement = parse_statement_xlsx(xlsx_path)

    assert len(statement.transactions) == 1
    details = statement.transactions[0].details
    assert details == "Отримувач: ТОВ Демо Сервіс Оплата за замовлення № 42"
    assert "  " not in details


def _card_and_transfer_rows() -> tuple[SyntheticRow, ...]:
    """Return synthetic POS, ATM, foreign-currency, and transfer rows."""
    return (
        SyntheticRow(
            date_str="14.03.2024",
            doc_number="CARD001",
            detail_lines=(
                _make_card_description(
                    "Оплата в POS-терміналі",
                    "450.50",
                    "UAH",
                    "03122024 101500",
                    merchant="DEMO GROCERY",
                ),
            ),
            amount_minor=-45050,
        ),
        SyntheticRow(
            date_str="15.03.2024",
            doc_number="CARD002",
            detail_lines=(
                _make_card_description(
                    "Операція в банкоматі",
                    "1,000.00",
                    "UAH",
                    "03152024 123045",
                    merchant="DEMO ATM 01",
                ),
            ),
            amount_minor=-100000,
        ),
        SyntheticRow(
            date_str="18.03.2024",
            doc_number="CARD003",
            detail_lines=(
                _make_card_description(
                    "Оплата в POS-терміналі",
                    "12.34",
                    "EUR",
                    "03162024 184510",
                    merchant="DEMO EU SHOP",
                ),
            ),
            amount_minor=-52340,
        ),
        SyntheticRow(
            date_str="20.03.2024",
            doc_number="BANK004",
            detail_lines=("Переказ коштів на інший рахунок",),
            amount_minor=250000,
        ),
    )


def test_parse_statement_xlsx_details_mode(tmp_path: Path) -> None:
    """Enrich POS, ATM, foreign currency, and posting-lag rows in details mode."""
    xlsx_path = build_statement_xlsx(tmp_path / "details.xlsx", rows=_card_and_transfer_rows())
    statement = parse_statement_xlsx(xlsx_path, mode="details")
    txns = statement.transactions

    assert len(txns) == 4
    assert statement.is_balanced()

    # POS with two-day posting lag.
    assert txns[0].date == date(2024, 3, 12)
    assert txns[0].posted_date == date(2024, 3, 14)
    assert txns[0].operation == "Оплата в POS-терміналі"
    assert txns[0].original_amount == 45050
    assert txns[0].original_currency == "UAH"
    assert txns[0].merchant == "DEMO GROCERY"
    assert txns[0].card_bin == "4242"
    assert txns[0].card_last4 == "8421"

    # ATM operation on same day.
    assert txns[1].date == date(2024, 3, 15)
    assert txns[1].posted_date == date(2024, 3, 15)
    assert txns[1].operation == "Операція в банкоматі"
    assert txns[1].original_amount == 100000

    # Foreign currency POS keeps account amount in UAH and records EUR original amount.
    assert txns[2].date == date(2024, 3, 16)
    assert txns[2].posted_date == date(2024, 3, 18)
    assert txns[2].amount == -52340
    assert txns[2].currency == "UAH"
    assert txns[2].original_amount == 1234
    assert txns[2].original_currency == "EUR"

    # Non-card transfer receives posted_date with no card fields.
    assert txns[3].date == date(2024, 3, 20)
    assert txns[3].posted_date == date(2024, 3, 20)
    assert txns[3].operation is None
    assert txns[3].merchant is None
    assert txns[3].card_last4 is None


@pytest.mark.parametrize("mode", ["raw", "details"])
def test_pdf_xlsx_statement_parity(tmp_path: Path, mode: ParseMode) -> None:
    """Parse the same card, transfer, and continuation data from both formats."""
    continuation = SyntheticRow(
        date_str="21.03.2024",
        doc_number="BANK005",
        detail_lines=("Отримувач: ТОВ Демо Сервіс",),
        amount_minor=-125000,
        overflow_lines=("Оплата за замовлення № 42",),
    )
    rows = (*_card_and_transfer_rows(), continuation)
    pdf = parse_statement_pdf(build_statement_pdf(tmp_path / "parity.pdf", rows), mode=mode)
    xlsx = parse_statement_xlsx(build_statement_xlsx(tmp_path / "parity.xlsx", rows), mode=mode)

    assert pdf == xlsx
    assert pdf.summary is not None
    assert pdf.is_balanced()
    assert xlsx.is_balanced()
    assert len(pdf.transactions) == len(rows)
    assert pdf.transactions[-1].details == "Отримувач: ТОВ Демо Сервіс Оплата за замовлення № 42"


def test_public_package_exports() -> None:
    """Expose the PDF, XLSX, and format-agnostic APIs from the package."""
    assert kredobank_parser.__all__ == [
        "CardDetails",
        "Currency",
        "OutputFormat",
        "ParseMode",
        "Statement",
        "StatementSummary",
        "Transaction",
        "extract_text",
        "parse_card_details",
        "parse_file",
        "parse_pdf",
        "parse_statement",
        "parse_statement_pdf",
        "parse_statement_text",
        "parse_statement_xlsx",
        "parse_text",
        "parse_xlsx",
    ]
    assert all(hasattr(kredobank_parser, name) for name in kredobank_parser.__all__)


@pytest.mark.parametrize("suffix", [".PDF", ".XLSX"])
def test_parse_file_and_statement_dispatch(tmp_path: Path, suffix: str) -> None:
    """Dispatch on a case-insensitive suffix and pass the requested mode and currency."""
    build_statement = build_statement_pdf if suffix == ".PDF" else build_statement_xlsx
    path = build_statement(tmp_path / f"statement{suffix}", rows=_card_and_transfer_rows())

    statement = kredobank_parser.parse_statement(str(path), currency="EUR", mode="details")
    transactions = kredobank_parser.parse_file(path, currency="EUR", mode="details")

    assert isinstance(transactions, list)
    assert transactions == list(statement.transactions)
    assert len(transactions) == 4
    assert transactions[0].date == date(2024, 3, 12)
    assert transactions[0].posted_date == date(2024, 3, 14)
    assert transactions[0].currency == "EUR"
    assert statement.is_balanced()


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("statement.XLS", r"Legacy \.xls format is unsupported; convert to \.xlsx or use PDF\."),
        ("statement.txt", r"Unsupported statement format: \.txt"),
        ("statement", "Unsupported statement format: statement"),
    ],
)
def test_dispatch_rejects_unsupported_formats(tmp_path: Path, name: str, message: str) -> None:
    """Reject unsupported files in both format-agnostic entry points."""
    path = tmp_path / name
    path.write_bytes(b"synthetic placeholder")

    with pytest.raises(ValueError, match=message):
        kredobank_parser.parse_statement(path)
    with pytest.raises(ValueError, match=message):
        kredobank_parser.parse_file(path)


def test_dispatch_checks_path_before_suffix(tmp_path: Path) -> None:
    """Distinguish a missing file and a directory from an unsupported file format."""
    with pytest.raises(FileNotFoundError):
        kredobank_parser.parse_statement(tmp_path / "missing")
    with pytest.raises(IsADirectoryError):
        kredobank_parser.parse_statement(tmp_path)


def test_parse_xlsx_convenience_wrapper(tmp_path: Path) -> None:
    """Return a list of transactions matching parse_statement_xlsx."""
    xlsx_path = build_statement_xlsx(tmp_path / "wrapper.xlsx")
    statement = parse_statement_xlsx(xlsx_path, mode="details")
    txns = parse_xlsx(xlsx_path, mode="details")

    assert isinstance(txns, list)
    assert txns == list(statement.transactions)


def test_currency_override_preserves_summary_currency(tmp_path: Path) -> None:
    """Apply a currency override to transactions without changing summary.currency."""
    xlsx_path = build_statement_xlsx(
        tmp_path / "currency.xlsx",
        config=SyntheticConfig(currency="UAH"),
    )
    statement = parse_statement_xlsx(xlsx_path, currency="USD")

    assert statement.summary is not None
    assert statement.summary.currency == "UAH"
    assert statement.transactions
    assert all(txn.currency == "USD" for txn in statement.transactions)


def test_native_excel_dates_and_numeric_doc_numbers(tmp_path: Path) -> None:
    """Parse native date and datetime cells, numeric document numbers, and empty details."""
    path = tmp_path / "native-types.xlsx"
    wb = Workbook()
    ws = wb.worksheets[0]
    ws.title = "Sheet1"

    ws["A2"] = "Дата"
    ws["B2"] = "Номер\nдокумента"
    ws["C2"] = "Деталі операції"
    ws["E2"] = "Сума у валюті\nрахунку"

    ws["A4"] = date(2024, 3, 4)
    ws["B4"] = 74829103
    ws["C4"] = "Оплата\r\nпослуг"
    ws["E4"] = -412.35

    ws["A6"] = datetime(2024, 3, 7, 14, 30, 0, tzinfo=_KYIV_TZ).replace(tzinfo=None)
    ws["B6"] = 74830419.0
    ws["C6"] = "Зарахування\nкоштів"
    ws["E6"] = "2,450.00"

    ws["A8"] = "12.03.2024"
    ws["B8"] = "00012345"
    ws["C8"] = None
    ws["E8"] = 100

    ws["A10"] = "Вклади гарантуються відповідно до чинного законодавства."
    wb.save(path)
    wb.close()

    statement = parse_statement_xlsx(path)
    assert statement.summary is None
    assert len(statement.transactions) == 3

    first, second, third = statement.transactions
    assert (first.date, first.doc_number, first.details, first.amount) == (
        date(2024, 3, 4),
        "74829103",
        "Оплата послуг",
        -41235,
    )
    assert (second.date, second.doc_number, second.details, second.amount) == (
        date(2024, 3, 7),
        "74830419",
        "Зарахування коштів",
        245000,
    )
    assert (third.date, third.doc_number, third.details, third.amount) == (
        date(2024, 3, 12),
        "00012345",
        "Kredobank",
        10000,
    )


def test_legacy_xls_extension_rejected(tmp_path: Path) -> None:
    """Reject a .xls file with a clear conversion message."""
    xls_path = tmp_path / "statement.xls"
    xls_path.write_bytes(b"placeholder")

    with pytest.raises(ValueError, match=r"unsupported.*convert to \.xlsx or use PDF"):
        parse_statement_xlsx(xls_path)


def test_renamed_ole2_xls_rejected(tmp_path: Path) -> None:
    """Reject an OLE2 binary .xls file renamed to .xlsx."""
    fake_xlsx = tmp_path / "renamed.xlsx"
    fake_xlsx.write_bytes(_OLE2_HEADER + b"\x00" * 64)

    with pytest.raises(ValueError, match=r"unsupported.*convert to \.xlsx or use PDF"):
        parse_statement_xlsx(fake_xlsx)


def test_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    """Raise FileNotFoundError when the XLSX file does not exist."""
    with pytest.raises(FileNotFoundError):
        parse_statement_xlsx(tmp_path / "missing.xlsx")


def test_directory_raises_is_a_directory(tmp_path: Path) -> None:
    """Raise IsADirectoryError when the input path is a directory."""
    with pytest.raises(IsADirectoryError):
        parse_statement_xlsx(tmp_path)


def test_corrupt_zip_raises_value_error(tmp_path: Path) -> None:
    """Raise ValueError when an .xlsx file contains invalid non-zip bytes."""
    corrupt = tmp_path / "corrupt.xlsx"
    corrupt.write_bytes(b"not a zip archive")

    with pytest.raises(ValueError, match="Invalid XLSX statement"):
        parse_statement_xlsx(corrupt)


def test_zip_missing_workbook_xml_raises_value_error(tmp_path: Path) -> None:
    """Raise ValueError when a zip archive lacks XLSX workbook entries."""
    bad_zip = tmp_path / "empty.xlsx"
    with ZipFile(bad_zip, "w") as archive:
        archive.writestr("dummy.txt", "hello")

    with pytest.raises(ValueError, match="Invalid XLSX statement"):
        parse_statement_xlsx(bad_zip)


def test_unsupported_extension_raises_value_error(tmp_path: Path) -> None:
    """Raise ValueError when openpyxl rejects an unsupported file extension."""
    txt_file = tmp_path / "statement.txt"
    txt_file.write_text("plain text", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid XLSX statement"):
        parse_statement_xlsx(txt_file)


def test_missing_table_header_raises_value_error(tmp_path: Path) -> None:
    """Raise ValueError when the worksheet has no Kredobank table header."""
    path = tmp_path / "no-header.xlsx"
    wb = Workbook()
    ws = wb.worksheets[0]
    ws["A1"] = "Невідома таблиця"
    wb.save(path)
    wb.close()

    with pytest.raises(ValueError, match="Missing Kredobank statement table header"):
        parse_statement_xlsx(path)


@pytest.mark.parametrize(
    ("cell_date", "cell_doc", "cell_amount", "expected_pattern"),
    [
        pytest.param("04.03.2024", "74829103", None, r"amount at row 5", id="missing-amount"),
        pytest.param("04.03.2024", "74829103", "not-a-num", r"amount at row 5", id="bad-amount"),
        pytest.param("04.03.2024", "74829103", True, r"amount at row 5", id="bool-amount"),
        pytest.param("99.99.2024", "74829103", -10.0, r"date at row 5", id="invalid-date"),
        pytest.param("2024-03-04", "74829103", -10.0, r"date at row 5", id="wrong-date-format"),
        pytest.param("04.03.2024", None, -10.0, r"document number at row 5", id="missing-doc"),
        pytest.param("04.03.2024", True, -10.0, r"document number at row 5", id="bool-doc"),
    ],
)
def test_malformed_transaction_row_mentions_row_number(
    tmp_path: Path,
    cell_date: str | float | None,
    cell_doc: str | float | None,
    cell_amount: str | float | None,
    expected_pattern: str,
) -> None:
    """Raise ValueError with the failing row number for malformed transaction rows."""
    path = tmp_path / "malformed.xlsx"
    wb = Workbook()
    ws = wb.worksheets[0]
    ws["A3"] = "Дата"
    ws["B3"] = "Номер документа"
    ws["C3"] = "Деталі операції"
    ws["E3"] = "Сума у валюті рахунку"

    ws["A5"] = cell_date
    ws["B5"] = cell_doc
    ws["C5"] = "Оплата послуг"
    ws["E5"] = cell_amount

    wb.save(path)
    wb.close()

    with pytest.raises(ValueError, match=expected_pattern):
        parse_statement_xlsx(path)


def test_dynamic_header_rows_and_column_positions(tmp_path: Path) -> None:
    """Detect shifted header labels, fallback value columns, and dynamic table columns."""
    path = tmp_path / "shifted.xlsx"
    wb = Workbook()
    ws = wb.worksheets[0]

    # Place header values in column B (fallback when column D is empty) at non-default rows.
    ws["A1"] = "Рахунок"
    ws["B1"] = "UA541098237654321098765432101"
    ws["A2"] = "Валюта рахунку"
    ws["B2"] = "EUR"
    ws["A3"] = "Період"
    ws["B3"] = "з 01.04.2024 р. по 30.04.2024 р."
    ws["A4"] = "Сформовано"
    ws["B4"] = datetime(2024, 4, 30, 12, 0, 0, tzinfo=_KYIV_TZ).replace(tzinfo=None)
    ws["A5"] = "Баланс на початок періоду:"
    ws["B5"] = 100.0
    ws["A6"] = "Баланс на кінець періоду:"
    ws["B6"] = 125.0
    ws["A7"] = "Кредитний ліміт:"
    ws["B7"] = 0.0
    ws["A8"] = "Заборгованість:"
    ws["B8"] = 0.0
    ws["A9"] = "Сума витрат за період:"
    ws["B9"] = 0.0
    ws["A10"] = "Сума зарахувань за період:"
    ws["B10"] = 25.0

    # Shifted table columns (B, C, D, F).
    ws["B12"] = "Дата"
    ws["C12"] = "Номер документа"
    ws["D12"] = "Деталі операції"
    ws["F12"] = "Сума у валюті рахунку"

    ws["B14"] = "05.04.2024"
    ws["C14"] = "EUR0001"
    ws["D14"] = "Зарахування у валюті"
    ws["F14"] = 25.0

    wb.save(path)
    wb.close()

    statement = parse_statement_xlsx(path)
    assert statement.summary is not None
    assert statement.summary.currency == "EUR"
    assert statement.summary.generated_at == datetime(2024, 4, 30, 12, 0, 0, tzinfo=_KYIV_TZ)
    assert statement.is_balanced()
    assert len(statement.transactions) == 1
    assert statement.transactions[0].currency == "EUR"
    assert statement.transactions[0].amount == 2500
