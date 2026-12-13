"""Unit tests for the kredobank-parser CLI."""

import csv
import json
from hashlib import sha256
from io import StringIO
from pathlib import Path

import pytest

from kredobank_parser.cli import main
from tests.synthetic import (
    SyntheticConfig,
    SyntheticRow,
    build_statement_pdf,
    build_statement_xlsx,
    default_synthetic_rows,
)


@pytest.mark.parametrize(
    ("format_args", "expected_digest", "empty_output"),
    [
        pytest.param(
            [],
            "668f654ab564e21fabca493ad7065e7686065cd63b04a8f5558e722f2fefd4b7",
            b"[]\n",
            id="default-json",
        ),
        pytest.param(
            ["--format", "csv"],
            "5171551e2f483814592e82a9b62fcefc31f5dc5f272c20baa4249a1bd6c2146c",
            b"",
            id="csv",
        ),
    ],
)
def test_cli_raw_v010_baseline(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
    format_args: list[str],
    expected_digest: str,
    empty_output: bytes,
) -> None:
    """Verify the v0.1.0 output bytes, including fields, spacing, and line endings."""
    pdf_path = build_statement_pdf(tmp_path / "statement.pdf", default_synthetic_rows())
    empty_pdf_path = build_statement_pdf(tmp_path / "empty.pdf", ())

    for mode_args in ([], ["--mode", "raw"]):
        assert main([str(pdf_path), *format_args, *mode_args]) == 0
        captured = capsysbinary.readouterr()
        assert sha256(captured.out).hexdigest() == expected_digest
        assert captured.err == b""

        assert main([str(empty_pdf_path), *format_args, *mode_args]) == 0
        captured = capsysbinary.readouterr()
        assert captured.out == empty_output
        assert captured.err == b""


def test_cli_json_stdout_and_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify JSON stdout output and successful --verify check."""
    rows = default_synthetic_rows()
    pdf_path = build_statement_pdf(tmp_path / "statement.pdf", rows)

    code = main([str(pdf_path), "--verify"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    data = json.loads(captured.out)
    assert len(data) == len(rows)
    assert data[0]["doc_number"] == "74829103"
    assert data[0]["amount"] == -41235
    assert data[3]["doc_number"] == "IB58391042"


def test_cli_csv_and_output_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify CSV output file creation and currency override."""
    rows = default_synthetic_rows()[:2]
    pdf_path = build_statement_pdf(tmp_path / "statement.pdf", rows)
    out_file = tmp_path / "nested" / "transactions.csv"

    code = main([str(pdf_path), "--format", "csv", "--currency", "eur", "--output", str(out_file)])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.out == ""
    assert out_file.exists()

    parsed_rows = list(csv.DictReader(StringIO(out_file.read_text(encoding="utf-8"))))
    assert len(parsed_rows) == 2
    assert parsed_rows[0]["currency"] == "EUR"
    assert parsed_rows[0]["amount"] == "-41235"


def test_cli_directory_deterministic_order(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Process both formats in filename order and ignore unrelated files."""
    row_a = (
        SyntheticRow(
            date_str="04.03.2024",
            doc_number="74829103",
            detail_lines=("First file",),
            amount_minor=-12345,
        ),
    )
    row_b = (
        SyntheticRow(
            date_str="05.03.2024",
            doc_number="74829999",
            detail_lines=("Second file",),
            amount_minor=54321,
        ),
    )
    build_statement_pdf(tmp_path / "02_second.pdf", row_b)
    build_statement_xlsx(tmp_path / "01_first.XLSX", row_a)
    (tmp_path / "00_notes.txt").write_text("Synthetic notes", encoding="utf-8")

    code = main([str(tmp_path), "--verify"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    data = json.loads(captured.out)
    assert [item["doc_number"] for item in data] == ["74829103", "74829999"]


@pytest.mark.parametrize("output_format", ["json", "csv"])
@pytest.mark.parametrize("mode", ["raw", "details"])
def test_cli_xlsx_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
    mode: str,
) -> None:
    """Verify a balanced XLSX and serialize the requested mode and format."""
    details = (
        "Сума 12.34 EUR Дата.03122024 101500, "
        "Код POS DEMO001\\DEMO ACQUIRER\\DEMO MARKET\\REF001, № 4242 **** 8421"
    )
    rows = (SyntheticRow("14.03.2024", "DEMO001", (details,), -52340),)
    xlsx_path = build_statement_xlsx(tmp_path / "statement.xlsx", rows)

    assert main([str(xlsx_path), "-f", output_format, "-m", mode, "--verify"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""

    expected: dict[str, str | int | None] = {
        "date": "2024-03-14",
        "doc_number": "DEMO001",
        "details": details,
        "amount": -52340,
        "currency": "UAH",
    }
    if mode == "details":
        expected.update(
            date="2024-03-12",
            posted_date="2024-03-14",
            operation_at="2024-03-12T10:15:00+02:00",
            original_amount=1234,
            original_currency="EUR",
            operation="POS",
            terminal_id="DEMO001",
            acquirer="DEMO ACQUIRER",
            merchant="DEMO MARKET",
            merchant_ref="REF001",
            card_bin="4242",
            card_last4="8421",
        )
    if output_format == "json":
        assert json.loads(captured.out) == [expected]
    else:
        reader = csv.DictReader(StringIO(captured.out))
        assert reader.fieldnames == list(expected)
        assert list(reader) == [{key: str(value) for key, value in expected.items()}]


@pytest.mark.parametrize("suffix", [".pdf", ".xlsx"])
def test_cli_verify_fails_on_unbalanced_statement(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    suffix: str,
) -> None:
    """Verify --verify returns exit code 1 when summary totals mismatch."""
    rows = (
        SyntheticRow(
            date_str="04.03.2024",
            doc_number="74829103",
            detail_lines=("POS payment",),
            amount_minor=-51200,
        ),
    )
    build_statement = build_statement_pdf if suffix == ".pdf" else build_statement_xlsx
    path = build_statement(
        tmp_path / f"tampered{suffix}",
        rows,
        SyntheticConfig(opening_balance=200000, closing_balance_override=12345),
    )

    code = main([str(path), "--verify"])
    captured = capsys.readouterr()

    assert code == 1
    assert captured.out == ""
    assert "balance verification failed" in captured.err


@pytest.mark.parametrize("use_directory", [False, True], ids=["file", "directory"])
def test_cli_rejects_legacy_xls(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    use_directory: bool,
) -> None:
    """Reject a legacy XLS with conversion guidance before producing any output."""
    legacy = tmp_path / "legacy.XLS"
    legacy.write_bytes(b"synthetic placeholder")
    build_statement_xlsx(tmp_path / "statement.xlsx")

    assert main([str(tmp_path if use_directory else legacy)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Legacy .xls format is unsupported; convert to .xlsx or use PDF" in captured.err
    if use_directory:
        assert legacy.name in captured.err


def test_cli_error_cases_and_empty_directory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI error handling for invalid paths and empty directories."""
    assert main([str(tmp_path / "missing.pdf")]) == 1
    assert "Path not found" in capsys.readouterr().err

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    assert main([str(txt_file)]) == 1
    assert "Expected a .pdf or .xlsx file" in capsys.readouterr().err

    corrupt_pdf = tmp_path / "bad.pdf"
    corrupt_pdf.write_bytes(b"corrupt")
    assert main([str(corrupt_pdf)]) == 1
    assert "failed to parse" in capsys.readouterr().err

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert main([str(empty_dir)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert "no statement files found" in captured.err
