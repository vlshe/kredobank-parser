"""Unit tests for the kredobank-parser CLI."""

import csv
import json
from io import StringIO
from pathlib import Path

import pytest

from kredobank_parser.cli import main
from tests.synthetic import (
    SyntheticConfig,
    SyntheticRow,
    build_statement_pdf,
    default_synthetic_rows,
)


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
    """Verify directory input processes PDF files in sorted filename order."""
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
    build_statement_pdf(tmp_path / "01_first.pdf", row_a)

    code = main([str(tmp_path), "--verify"])
    captured = capsys.readouterr()

    assert code == 0
    data = json.loads(captured.out)
    assert [item["doc_number"] for item in data] == ["74829103", "74829999"]


def test_cli_verify_fails_on_unbalanced_statement(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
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
    pdf_path = build_statement_pdf(
        tmp_path / "tampered.pdf",
        rows,
        SyntheticConfig(opening_balance=200000, closing_balance_override=12345),
    )

    code = main([str(pdf_path), "--verify"])
    captured = capsys.readouterr()

    assert code == 1
    assert "balance verification failed" in captured.err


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
    assert "Expected a .pdf file" in capsys.readouterr().err

    corrupt_pdf = tmp_path / "bad.pdf"
    corrupt_pdf.write_bytes(b"corrupt")
    assert main([str(corrupt_pdf)]) == 1
    assert "failed to parse" in capsys.readouterr().err

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert main([str(empty_dir)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert "no PDF files found" in captured.err
