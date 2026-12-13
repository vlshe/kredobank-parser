# kredobank-parser

Parse Kredobank PDF and XLSX account statements with the CLI or Python library.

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
kredobank-parser <input> [-f {json,csv}] [-m {raw,details}] [-c {UAH,USD,EUR}] [-o FILE] [--verify]
```

`input` accepts a `.pdf` or `.xlsx` statement file, or a directory with both formats.
The CLI matches extensions without regard to case. It processes files in filename order and ignores unrelated files in a directory.
The CLI rejects legacy `.xls` files, including those in a directory. Convert them to `.xlsx` or use PDF.

Options:
- `-f`, `--format {json,csv}`: output format (default: `json`).
- `-m`, `--mode {raw,details}`: select the transaction fields (default: `raw`).
- `-c`, `--currency {UAH,USD,EUR}`: override the account currency. The CLI ignores case. The default comes from the header, or uses `UAH` if the header has no supported code.
- `-o`, `--output FILE`: write UTF-8 output to `FILE`. The CLI creates parent directories as necessary. The default is `stdout`.
- `--verify`: check transaction totals and the balance equation (`opening + income - expenses == closing`) against the statement header. A mismatch returns exit code `1`.

### Output Schemas

JSON contains an array of transaction objects. CSV uses the same field names in the order shown below.
If there are no transactions, JSON returns `[]` and CSV returns no output.

`raw` preserves the v0.1.0 schema:

```text
date,doc_number,details,amount,currency
```

- `date`: posting date in `YYYY-MM-DD` format.
- `doc_number`, `details`: document number and transaction description as strings.
- `amount`: signed integer in minor units. A negative amount is an expense.
- `currency`: account currency (`UAH`, `USD`, or `EUR`).

`details` adds fields extracted from card transactions:

```text
date,doc_number,details,amount,currency,posted_date,operation_at,original_amount,original_currency,operation,terminal_id,acquirer,merchant,merchant_ref,card_bin,card_last4
```

- `posted_date`: original posting date in `YYYY-MM-DD` format, including for non-card transactions.
- `operation_at`: ISO 8601 card operation timestamp with an offset. The parser assumes `Europe/Kyiv` local time.
- `original_amount`, `original_currency`: card operation amount as an integer in minor units, and its currency code as a string.
- `operation`, `terminal_id`, `acquirer`, `merchant`, `merchant_ref`, `card_bin`, `card_last4`: strings from the card description. The card fields contain only the digits shown in that description.

The parser uses the card operation date as `date` only if it is on the posting date or up to 31 days before it.
If the timestamp is invalid or outside that range, `date` stays the posting date and `operation_at` is unavailable.
JSON uses `null` for unavailable fields. CSV leaves the corresponding cells empty.

**Use `doc_number` + `posted_date` as the stable deduplication key.** Do not use `date` in `details` mode.
In `raw` mode, `date` is the posting date because `posted_date` is not in the schema.

Exit codes:
- `0`: success. A directory with no statement files emits a warning to `stderr` and an empty result.
- `1`: missing path, unsupported file format, unreadable statement, or `--verify` balance mismatch.

Examples:

```bash
uv run kredobank-parser statement.pdf
uv run kredobank-parser statement.xlsx --verify -m details -f csv -o out/transactions.csv
uv run kredobank-parser statements/ --verify -c UAH
uv run python -m kredobank_parser statement.pdf
```

## Library Usage

```python
from kredobank_parser import parse_file, parse_statement, parse_statement_xlsx

statement = parse_statement("statement.pdf")
assert statement.is_balanced()

detailed = parse_statement_xlsx("statement.xlsx", mode="details")
assert detailed.is_balanced()

transactions = parse_file("statement.xlsx", mode="details")
```

## Development & Release

```bash
make check
make build
```

Publishing uses GitHub Actions OIDC Trusted Publishing ([publish.yml](.github/workflows/publish.yml)):
1. Bump `version` in `pyproject.toml` and merge to `main`.
2. When `v<version>` does not yet exist as a tag, `publish.yml` automatically runs checks, builds `dist/`, publishes to PyPI, and creates the `v<version>` tag and GitHub Release with build artifacts attached.
3. Edits to `pyproject.toml` that do not change `version` are skipped cleanly. Manual `workflow_dispatch` is also supported.
