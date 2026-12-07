"""Unit tests for PDF text extraction."""

from pathlib import Path

import pymupdf
import pytest

from kredobank_parser.pdf import extract_text


def test_extract_text_multipage_cyrillic(tmp_path: Path) -> None:
    """Verify UTF-8 Cyrillic text extraction across multiple PDF pages."""
    pdf_path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_htmlbox(
        pymupdf.Rect(36, 36, 560, 800),
        "<p>Акціонерне товариство «Кредобанк»</p><p>12.04.2024</p>",
    )
    page2 = doc.new_page()
    page2.insert_htmlbox(
        pymupdf.Rect(36, 36, 560, 800),
        "<p>Тестове зарахування</p><p>4,321.55</p>",
    )
    doc.save(pdf_path)
    doc.close()

    extracted = extract_text(pdf_path)
    pages = extracted.split("\f")
    assert len(pages) == 2
    assert "Кредобанк" in pages[0]
    assert "12.04.2024" in pages[0]
    assert "Тестове зарахування" in pages[1]
    assert "4,321.55" in pages[1]


def test_extract_text_missing_file(tmp_path: Path) -> None:
    """Ensure missing PDF path raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        extract_text(tmp_path / "missing.pdf")


def test_extract_text_directory_raises(tmp_path: Path) -> None:
    """Ensure directory input raises IsADirectoryError."""
    with pytest.raises(IsADirectoryError):
        extract_text(tmp_path)


def test_extract_text_invalid_pdf_raises(tmp_path: Path) -> None:
    """Ensure corrupt PDF bytes raise PyMuPDF FileDataError."""
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"not a valid pdf")
    with pytest.raises(pymupdf.FileDataError):
        extract_text(bad_pdf)
