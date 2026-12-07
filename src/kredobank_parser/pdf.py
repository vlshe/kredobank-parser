"""PDF text extraction using PyMuPDF."""

from pathlib import Path

import pymupdf


def extract_text(path: Path | str) -> str:
    """Extract plain UTF-8 text from a PDF file with pages separated by form feed."""
    resolved = Path(path).resolve()
    if not resolved.exists():
        msg = f"PDF not found: {resolved}"
        raise FileNotFoundError(msg)
    if resolved.is_dir():
        msg = f"Expected PDF file, got directory: {resolved}"
        raise IsADirectoryError(msg)

    with pymupdf.open(resolved) as doc:
        return "\f".join(str(page.get_text("text")) for page in doc)
