"""Форматы выгрузки (пункт 1.6 SRS): CSV, JSON, XLSX, PDF; связанные сущности.

Набор колонок задаёт пользователь, но только из списка PRICE_COLUMNS: неизвестные имена отклоняются.
Фильтры применяет репозиторий (list_prices / export_snapshot), здесь только запись файла.
Связанные сущности (товары, магазины, районы, периоды, источники) выгружаются полностью:
CSV — ZIP с отдельным файлом на каждую таблицу, XLSX — отдельные листы, JSON — объект с ключами,
PDF — отдельные таблицы после наблюдений.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from .paths import resource_root

PRICE_COLUMNS: tuple[str, ...] = (
    "price_id",
    "product_id",
    "store_id",
    "period_id",
    "source_id",
    "price_value",
    "observed_at",
    "is_promotional",
)

# Связанные сущности: ключ -> (подпись, колонки)
RELATED_TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "products": ("Товары", ("product_id", "name", "category", "unit", "rosstat_code", "is_active")),
    "stores": ("Магазины", ("store_id", "name", "address", "district_id", "source_id", "latitude", "longitude", "is_active")),
    "districts": ("Районы", ("district_id", "name", "district_type")),
    "periods": ("Периоды", ("period_id", "label", "period_type", "date_from", "date_to")),
    "sources": ("Источники", ("source_id", "name", "source_type")),
}

FORMATS: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}
# Имя файла для скачивания: с связанными сущностями CSV упаковывается в ZIP.
EXTENSION = {"csv": "csv", "json": "json", "xlsx": "xlsx", "pdf": "pdf"}
DELIMITERS = (";", ",")
# Кодировки CSV-выгрузки (SRS 4.7 REC): UTF-8 с BOM открывается в Excel, Windows-1251 — для старых систем.
EXPORT_ENCODINGS = ("utf-8-sig", "cp1251")
PDF_MAX_ROWS = 5000
FONT_REGULAR = "KomiDejaVu"
FONT_BOLD = "KomiDejaVuBold"

_fonts_ready = False


def normalize_columns(requested: str | None) -> tuple[str, ...]:
    """Разбирает «a,b,c». Пустое значение — все колонки. Неизвестная колонка — ValueError."""
    if not requested or not requested.strip():
        return PRICE_COLUMNS
    names = tuple(part.strip() for part in requested.split(",") if part.strip())
    unknown = [name for name in names if name not in PRICE_COLUMNS]
    if unknown:
        raise ValueError("Неизвестные колонки: " + ", ".join(unknown) + ".")
    if len(set(names)) != len(names):
        raise ValueError("Колонки не должны повторяться.")
    if not names:
        return PRICE_COLUMNS
    return names


def _plain(value: Any) -> Any:
    """Значение для JSON и XLSX: даты — ISO-строкой, деньги — числом."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _csv_bytes(columns: tuple[str, ...], rows: list[dict[str, Any]], delimiter: str,
               encoding: str = "utf-8-sig") -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns), delimiter=delimiter, lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _text(row.get(key)) for key in columns})
    # Символы, которых нет в выбранной кодировке (например, коми-буквы в cp1251), заменяются на «?»
    return buffer.getvalue().encode(encoding, errors="replace")


def _register_fonts() -> None:
    global _fonts_ready
    if _fonts_ready:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fonts_dir = resource_root() / "komi_prices" / "fonts"
    pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(fonts_dir / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(fonts_dir / "DejaVuSans-Bold.ttf")))
    _fonts_ready = True


def _write_pdf(target: Path, columns, rows, related, title: str, subtitle: str) -> None:
    if len(rows) > PDF_MAX_ROWS:
        raise ValueError(f"PDF выгружается до {PDF_MAX_ROWS} строк. Сузьте фильтр или выберите CSV/XLSX.")
    _register_fonts()
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    page = landscape(A4)
    margin = 12 * mm
    width = page[0] - 2 * margin
    title_style = ParagraphStyle("t", fontName=FONT_BOLD, fontSize=14, leading=18)
    text_style = ParagraphStyle("s", fontName=FONT_REGULAR, fontSize=8, leading=10)
    head_style = ParagraphStyle("h", fontName=FONT_BOLD, fontSize=8, leading=10, textColor=colors.white)

    def table(headers, data):
        cells = [[Paragraph(_xml(h), head_style) for h in headers]]
        cells += [[Paragraph(_xml(_text(c)), text_style) for c in row] for row in data]
        col_width = width / max(len(headers), 1)
        grid = Table(cells, colWidths=[col_width] * len(headers), repeatRows=1)
        grid.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f6feb")),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d1db")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f9")]),
        ]))
        return grid

    story: list = [Paragraph(_xml(title), title_style), Paragraph(_xml(subtitle), text_style), Spacer(1, 4 * mm)]
    headers = [_HEADERS.get(c, c) for c in columns]
    story.append(table(headers, [[row.get(c) for c in columns] for row in rows]))
    for key, (caption, related_columns) in RELATED_TABLES.items():
        items = (related or {}).get(key)
        if items is None:
            continue
        story += [Spacer(1, 6 * mm), Paragraph(_xml(caption), title_style), Spacer(1, 2 * mm)]
        story.append(table([_HEADERS.get(c, c) for c in related_columns],
                           [[row.get(c) for c in related_columns] for row in items]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT_REGULAR, 7)
        canvas.drawRightString(page[0] - margin, 6 * mm, f"Стр. {doc.page}")
        canvas.restoreState()

    document = SimpleDocTemplate(str(target), pagesize=page, leftMargin=margin, rightMargin=margin,
                                 topMargin=margin, bottomMargin=margin, title=title)
    document.build(story, onFirstPage=footer, onLaterPages=footer)


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_HEADERS = {
    "price_id": "ID", "product_id": "ID товара", "store_id": "ID магазина", "period_id": "ID периода",
    "source_id": "ID источника", "price_value": "Цена", "observed_at": "Дата наблюдения",
    "is_promotional": "Акция", "name": "Название", "category": "Категория", "unit": "Ед.",
    "rosstat_code": "Код Росстата", "is_active": "Активен", "address": "Адрес", "district_id": "ID района",
    "latitude": "Широта", "longitude": "Долгота", "district_type": "Тип", "label": "Период",
    "period_type": "Тип периода", "date_from": "С", "date_to": "По", "source_type": "Тип источника",
}


def write_export(
    path: str | Path,
    fmt: str,
    columns: Iterable[str],
    rows: list[dict[str, Any]],
    delimiter: str = ";",
    related: dict[str, list[dict[str, Any]]] | None = None,
    title: str = "Наблюдения цен",
    subtitle: str = "",
    encoding: str = "utf-8-sig",
) -> int:
    """Пишет файл выгрузки. Возвращает число строк наблюдений.

    Для csv с related файл — ZIP (путь должен заканчиваться на .zip).
    """
    if fmt not in FORMATS:
        raise ValueError("Неизвестный формат выгрузки.")
    columns = tuple(columns)
    target = Path(path)
    if fmt == "csv":
        if delimiter not in DELIMITERS:
            raise ValueError("Разделитель должен быть «;» или «,».")
        if encoding not in EXPORT_ENCODINGS:
            raise ValueError("Кодировка выгрузки: UTF-8 с BOM или Windows-1251.")
        if related:
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("price_observations.csv", _csv_bytes(columns, rows, delimiter, encoding))
                for key, (_caption, related_columns) in RELATED_TABLES.items():
                    if key in related:
                        archive.writestr(f"{key}.csv", _csv_bytes(related_columns, related[key], delimiter, encoding))
        else:
            target.write_bytes(_csv_bytes(columns, rows, delimiter, encoding))
    elif fmt == "json":
        if related:
            data: dict[str, Any] = {"price_observations": [{k: _plain(r.get(k)) for k in columns} for r in rows]}
            for key, (_caption, related_columns) in RELATED_TABLES.items():
                if key in related:
                    data[key] = [{k: _plain(r.get(k)) for k in related_columns} for r in related[key]]
        else:
            data = [{key: _plain(row.get(key)) for key in columns} for row in rows]
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    elif fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Наблюдения"
        _fill_sheet(sheet, columns, rows)
        for key, (caption, related_columns) in RELATED_TABLES.items():
            if related and key in related:
                _fill_sheet(workbook.create_sheet(caption), related_columns, related[key])
        for ws in workbook.worksheets:
            for cell in ws[1]:
                cell.font = Font(bold=True)
        workbook.save(target)
    else:
        _write_pdf(target, columns, rows, related, title, subtitle)
    return len(rows)


def _fill_sheet(sheet, columns, rows) -> None:
    sheet.append(list(columns))
    for row in rows:
        sheet.append([_plain(row.get(key)) for key in columns])
    sheet.freeze_panes = "A2"
    for index, name in enumerate(columns, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = max(12, len(name) + 2)
