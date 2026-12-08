"""Форматы выгрузки наблюдений цен: CSV, JSON, XLSX (пункт 1.6 SRS).

Набор колонок задаёт пользователь, но только из списка PRICE_COLUMNS: неизвестные имена отклоняются.
Фильтры применяет репозиторий (list_prices), здесь только запись файла.
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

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

FORMATS: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

DELIMITERS = (";", ",")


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


def write_export(
    path: str | Path,
    fmt: str,
    columns: Iterable[str],
    rows: list[dict[str, Any]],
    delimiter: str = ";",
) -> int:
    """Пишет файл выгрузки. Возвращает число строк данных."""
    if fmt not in FORMATS:
        raise ValueError("Неизвестный формат выгрузки.")
    columns = tuple(columns)
    target = Path(path)
    if fmt == "csv":
        if delimiter not in DELIMITERS:
            raise ValueError("Разделитель должен быть «;» или «,».")
        with target.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(columns), delimiter=delimiter)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: _text(row.get(key)) for key in columns})
    elif fmt == "json":
        data = [{key: _plain(row.get(key)) for key in columns} for row in rows]
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Наблюдения"
        sheet.append(list(columns))
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in rows:
            sheet.append([_plain(row.get(key)) for key in columns])
        sheet.freeze_panes = "A2"
        for index, name in enumerate(columns, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = max(12, len(name) + 2)
        workbook.save(target)
    return len(rows)
