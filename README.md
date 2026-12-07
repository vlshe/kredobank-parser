# kredobank-parser

Kredobank PDF account statement parser and CLI (`uv`, `pymupdf`, `ruff`, `mypy --strict`).

## Installation

```bash
uv tool install kredobank-parser
```

Or with `pip`:

```bash
pip install kredobank-parser
```

Local development setup:

```bash
uv sync
```

## CLI Reference

```text
kredobank-parser <input> [-f {json,csv}] [-c {UAH,USD,EUR}] [-o FILE] [--verify]
```

Arguments:
- `input`: PDF statement file or directory of `*.pdf` files (processed in sorted filename order).

Options:
- `-f`, `--format {json,csv}`: output format (default: `json`).
- `-c`, `--currency {UAH,USD,EUR}`: override currency code, case-insensitive (default: auto-detected from header, fallback `UAH`).
- `-o`, `--output FILE`: write UTF-8 output to `FILE`, creating parent directories (default: `stdout`).
- `--verify`: reconcile parsed totals against statement header balances (`opening + income - expenses == closing`) and fail on mismatch.

Output schema:
- Fields: `date` (`YYYY-MM-DD`), `doc_number` (`str`), `details` (`str`), `amount` (`int` in minor units; negative = expense), `currency` (`UAH` | `USD` | `EUR`).
- JSON: array of transaction objects (`[]` if empty).
- CSV: header `date,doc_number,details,amount,currency` (empty string if no transactions).

Exit codes:
- `0`: success (empty directory emits a warning to `stderr` and empty output).
- `1`: missing path, non-PDF file, unreadable PDF, or `--verify` reconciliation mismatch.

Examples:

```bash
uv run kredobank-parser statement.pdf
uv run kredobank-parser statement.pdf --verify -f csv -o out/transactions.csv
uv run kredobank-parser statements/ --verify -c UAH
uv run python -m kredobank_parser statement.pdf
```

## Library Usage

```python
from kredobank_parser import parse_pdf, parse_statement_pdf

statement = parse_statement_pdf("statement.pdf")
assert statement.is_balanced()

transactions = parse_pdf("statement.pdf")
```

## Development & Release

```bash
make check
make build
```

Publishing uses GitHub Actions OIDC Trusted Publishing ([publish.yml](.github/workflows/publish.yml)):
1. Bump `version` in `pyproject.toml` and merge to `main`.
2. When `v<version>` does not yet exist as a tag, `publish.yml` automatically runs checks, builds `dist/`, publishes to PyPI, and creates the `v<version>` tag and GitHub Release with build artifacts attached.
3. Edits to `pyproject.toml` that do not change `version` are skipped cleanly. Manual `workflow_dispatch` supports publishing to `testpypi` or `pypi`.
