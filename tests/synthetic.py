"""Synthetic anonymized Kredobank statement generators for tests."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path

import pymupdf
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from kredobank_parser.models import Currency


@dataclass(frozen=True, slots=True)
class SyntheticRow:
    """Synthetic transaction row used to generate anonymized statements."""

    date_str: str
    doc_number: str
    detail_lines: tuple[str, ...]
    amount_minor: int
    overflow_lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SyntheticConfig:
    """Header and pagination parameters for generated synthetic statements."""

    iban: str = "UA541098237654321098765432101"
    currency: Currency = "UAH"
    period_start: str = "01.03.2024"
    period_end: str = "31.05.2024"
    generated_at: str = "31.05.2024р. 09:14:27"
    opening_balance: int = 4782190
    closing_balance_override: int | None = None
    page_break_after: int = 3


def format_minor(amount_minor: int) -> str:
    """Format an integer minor-unit amount into a Kredobank display string."""
    sign = "-" if amount_minor < 0 else ""
    whole, frac = divmod(abs(amount_minor), 100)
    return f"{sign}{whole:,}.{frac:02d}"


def default_synthetic_rows() -> tuple[SyntheticRow, ...]:
    """Return a representative set of fully synthetic statement rows."""
    return (
        SyntheticRow(
            date_str="04.03.2024",
            doc_number="74829103",
            detail_lines=(
                "Оплата товарів у магазині DEMO MARKET, термінал T0012345,",
                "картка 4242 ****",
                "8421",
            ),
            amount_minor=-41235,
        ),
        SyntheticRow(
            date_str="07.03.2024",
            doc_number="74830419",
            detail_lines=(
                "Зарахування коштів за рахунком-фактурою № 104",
                "за лютий 2024 року",
            ),
            amount_minor=2450000,
        ),
        SyntheticRow(
            date_str="12.03.2024",
            doc_number="74891204",
            detail_lines=(
                "Оплата за договором надання консультаційних послуг № 88-Т",
                "(акт виконаних робіт за лютий 2024 року,",
            ),
            amount_minor=9321780,
            overflow_lines=("розрахунковий документ підтверджено)",),
        ),
        SyntheticRow(
            date_str="12.03.2024",
            doc_number="IB58391042",
            detail_lines=("Переказ коштів на інший рахунок",),
            amount_minor=-3500000,
        ),
        SyntheticRow(
            date_str="12.03.2024",
            doc_number="IB58391099",
            detail_lines=("Комісія за обслуговування операції",),
            amount_minor=-17500,
        ),
        SyntheticRow(
            date_str="25.03.2024",
            doc_number="75104821",
            detail_lines=(
                "Оплата комунальних послуг, тариф 12.50, квитанція № 4410",
                "(час: 11:34:05)",
            ),
            amount_minor=2548000,
        ),
        SyntheticRow(
            date_str="02.04.2024",
            doc_number="614829305.1",
            detail_lines=("Поповнення рахунку готівкою",),
            amount_minor=1800000,
        ),
        SyntheticRow(
            date_str="15.04.2024",
            doc_number="75938410",
            detail_lines=(
                "Оплата послуг доставки, відділення вул. Сонячна,",
                "14 м. Полтава",
            ),
            amount_minor=-2200000,
        ),
        SyntheticRow(
            date_str="27.05.2024",
            doc_number="76810294",
            detail_lines=(
                "Повернення коштів за замовлення № 8841, SHOP-",
                "DEMO UA, картка 4242****8421, сума 7400 UAH, дата",
                "27.05.2024 16:08:41",
            ),
            amount_minor=740000,
        ),
    )


def build_statement_pages(
    rows: Sequence[SyntheticRow] | None = None,
    config: SyntheticConfig | None = None,
) -> list[list[str]]:
    """Build page-grouped text lines mimicking a multi-page Kredobank statement."""
    cfg = SyntheticConfig() if config is None else config
    row_list = list(default_synthetic_rows() if rows is None else rows)
    total_income = sum(r.amount_minor for r in row_list if r.amount_minor > 0)
    total_expenses = sum(-r.amount_minor for r in row_list if r.amount_minor < 0)
    closing_balance = (
        cfg.opening_balance + total_income - total_expenses
        if cfg.closing_balance_override is None
        else cfg.closing_balance_override
    )

    page1: list[str] = [
        "Акціонерне товариство «Кредобанк»",
        "01001, Київ, вул. Тестова, 1",
        "Рух коштів за рахунком",
        "Рахунок",
        cfg.iban,
        "Валюта рахунку",
        cfg.currency,
        "Період",
        f"з {cfg.period_start} р. по {cfg.period_end} р.",
        "Сформовано",
        cfg.generated_at,
        "Клієнт",
        "Тестовий Клієнт Іванович",
        "ІПН",
        "1111111111",
        "Паспорт",
        "Тестовий документ серії АА,",
        "AA 111111, 0001, 01.01.2020",
        "Баланс на початок періоду (з врахуванням суми",
        "кредитного ліміту):",
        format_minor(cfg.opening_balance),
        "Баланс на кінець періоду (з врахуванням суми",
        "кредитного ліміту):",
        format_minor(closing_balance),
        f"Кредитний ліміт (станом на {cfg.period_end}):",
        "0.00",
        f"Заборгованість (станом на {cfg.period_end}):",
        "0.00",
        "Сума витрат за період:",
        format_minor(total_expenses),
        "Сума зарахувань за період:",
        format_minor(total_income),
        "Дата",
        "Номер",
        "документа",
        "Деталі операції",
        "Сума у валюті",
        "рахунку",
    ]

    pages: list[list[str]] = [page1]
    current_page = page1

    for idx, row in enumerate(row_list):
        current_page.append(row.date_str)
        current_page.append(row.doc_number)
        current_page.extend(row.detail_lines)
        current_page.append(format_minor(row.amount_minor))

        if row.overflow_lines:
            next_page: list[str] = list(row.overflow_lines)
            pages.append(next_page)
            current_page = next_page
        elif (
            cfg.page_break_after > 0 and idx + 1 == cfg.page_break_after and idx + 1 < len(row_list)
        ):
            next_page = []
            pages.append(next_page)
            current_page = next_page

    current_page.extend(
        [
            "Вклади гарантуються відповідно до чинного законодавства.",
            "Додаткова інформація на офіційному сайті банку.",
        ]
    )
    return pages


def build_statement_text(
    rows: Sequence[SyntheticRow] | None = None,
    config: SyntheticConfig | None = None,
) -> str:
    """Render a synthetic multi-page Kredobank statement as form-feed-delimited text."""
    pages = build_statement_pages(rows, config)
    return "\f".join("\n".join(page) for page in pages)


def build_statement_pdf(
    path: Path,
    rows: Sequence[SyntheticRow] | None = None,
    config: SyntheticConfig | None = None,
) -> Path:
    """Render a synthetic multi-page Kredobank statement to a PDF file."""
    pages = build_statement_pages(rows, config)
    doc = pymupdf.open()
    for page_lines in pages:
        page = doc.new_page(width=595, height=1600)
        body = "".join(f"<div>{escape(line)}</div>" for line in page_lines)
        html = f'<div style="font-size: 9px; line-height: 1.15;">{body}</div>'
        page.insert_htmlbox(pymupdf.Rect(24, 24, 571, 1576), html)
    doc.save(path)
    doc.close()
    return path


def _minor_to_float(amount_minor: int) -> float:
    """Convert integer minor units to a float through exact Decimal division."""
    return float(Decimal(amount_minor) / 100)


def _write_header_row(
    ws: Worksheet,
    row_idx: int,
    label: str,
    value: str | float,
) -> None:
    """Write a merged A:C label and D:E value row in the statement header."""
    ws[f"A{row_idx}"] = label
    ws.merge_cells(f"A{row_idx}:C{row_idx}")
    ws[f"D{row_idx}"] = value
    ws.merge_cells(f"D{row_idx}:E{row_idx}")


def _write_xlsx_header(
    ws: Worksheet,
    cfg: SyntheticConfig,
    closing_balance: int,
    total_expenses: int,
    total_income: int,
) -> None:
    """Populate the synthetic Kredobank statement header and table header rows."""
    ws["A1"] = "Акціонерне товариство «Кредобанк»"
    ws.merge_cells("A1:E1")
    ws["A2"] = "01001, Київ, вул. Тестова, 1"
    ws.merge_cells("A2:E2")
    ws["A4"] = "Рух коштів за рахунком"
    ws.merge_cells("A4:E4")

    header_entries: tuple[tuple[int, str, str | float], ...] = (
        (6, "Рахунок", cfg.iban),
        (7, "Валюта рахунку", cfg.currency),
        (8, "Період", f"з {cfg.period_start} р. по {cfg.period_end} р."),
        (9, "Сформовано", cfg.generated_at),
        (11, "Клієнт", "Тестовий Клієнт Іванович"),
        (12, "ІПН", "1111111111"),
        (13, "Паспорт", "Тестовий документ серії АА, AA 111111, 0001, 01.01.2020"),
        (
            15,
            "Баланс на початок періоду (з врахуванням суми кредитного ліміту):",
            _minor_to_float(cfg.opening_balance),
        ),
        (
            16,
            "Баланс на кінець періоду (з врахуванням суми кредитного ліміту):",
            _minor_to_float(closing_balance),
        ),
        (17, f"Кредитний ліміт (станом на {cfg.period_end}):", 0.0),
        (18, f"Заборгованість (станом на {cfg.period_end}):", 0.0),
        (20, "Сума витрат за період:", _minor_to_float(total_expenses)),
        (21, "Сума зарахувань за період:", _minor_to_float(total_income)),
    )
    for row_idx, label, value in header_entries:
        _write_header_row(ws, row_idx, label, value)

    ws["A23"] = "Дата"
    ws.merge_cells("A23:A26")
    ws["B23"] = "Номер документа"
    ws.merge_cells("B23:B26")
    ws["C23"] = "Деталі операції"
    ws.merge_cells("C23:D26")
    ws["E23"] = "Сума у валюті рахунку"
    ws.merge_cells("E23:E26")


def build_statement_xlsx(
    path: Path,
    rows: Sequence[SyntheticRow] | None = None,
    config: SyntheticConfig | None = None,
    *,
    split_detail_rows: bool = True,
) -> Path:
    """Render an anonymized Kredobank statement to an XLSX workbook."""
    cfg = SyntheticConfig() if config is None else config
    row_list = list(default_synthetic_rows() if rows is None else rows)
    total_income = sum(r.amount_minor for r in row_list if r.amount_minor > 0)
    total_expenses = sum(-r.amount_minor for r in row_list if r.amount_minor < 0)
    closing_balance = (
        cfg.opening_balance + total_income - total_expenses
        if cfg.closing_balance_override is None
        else cfg.closing_balance_override
    )

    wb = Workbook()
    try:
        ws = wb.worksheets[0]
        ws.title = "Sheet1"
        _write_xlsx_header(ws, cfg, closing_balance, total_expenses, total_income)

        row_idx = 27
        for row in row_list:
            next_row = row_idx + 1
            ws[f"A{row_idx}"] = row.date_str
            ws.merge_cells(f"A{row_idx}:A{next_row}")
            ws[f"B{row_idx}"] = row.doc_number
            ws.merge_cells(f"B{row_idx}:B{next_row}")
            ws[f"E{row_idx}"] = _minor_to_float(row.amount_minor)
            ws.merge_cells(f"E{row_idx}:E{next_row}")

            if split_detail_rows and row.overflow_lines:
                ws[f"C{row_idx}"] = " ".join(row.detail_lines)
                ws.merge_cells(f"C{row_idx}:D{row_idx}")
                ws[f"C{next_row}"] = " ".join(row.overflow_lines)
                ws.merge_cells(f"C{next_row}:D{next_row}")
            else:
                ws[f"C{row_idx}"] = " ".join((*row.detail_lines, *row.overflow_lines))
                ws.merge_cells(f"C{row_idx}:D{next_row}")

            row_idx += 2

        ws[f"A{row_idx}"] = "Вклади гарантуються відповідно до чинного законодавства."
        ws.merge_cells(f"A{row_idx}:E{row_idx}")
        wb.save(path)
    finally:
        wb.close()

    return path
