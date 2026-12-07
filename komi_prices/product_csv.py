"""Импорт справочника товаров из CSV (разделитель «;», кодировка UTF-8).

Колонки: name;category;unit;rosstat_code
- unit: одно из шт., кг, л, упак.;
- rosstat_code необязателен (код позиции Росстата, уникален);
- товар с той же парой «название + единица» уже есть — строка пропускается.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .repository import Repository

REQUIRED_COLUMNS = ("name", "category", "unit")
ALLOWED_UNITS = ("шт.", "кг", "л", "упак.")


def parse_product_csv(path: str | Path) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        missing = [name for name in REQUIRED_COLUMNS if name not in (reader.fieldnames or [])]
        if missing:
            return rows, ["В файле нет колонок: " + ", ".join(missing)]
        for line, raw in enumerate(reader, start=2):
            name = (raw["name"] or "").strip()
            category = (raw["category"] or "").strip()
            unit = (raw["unit"] or "").strip()
            code = (raw.get("rosstat_code") or "").strip() or None
            if len(name) < 2 or len(name) > 200:
                errors.append(f"строка {line}: название должно быть от 2 до 200 символов")
                continue
            if not category or len(category) > 100:
                errors.append(f"строка {line}: категория пустая или длиннее 100 символов")
                continue
            if unit not in ALLOWED_UNITS:
                errors.append(f"строка {line}: единица «{unit}» не из списка {', '.join(ALLOWED_UNITS)}")
                continue
            rows.append({"name": name, "category": category, "unit": unit, "rosstat_code": code})
    return rows, errors


def import_product_csv(repository: Repository, user_id: int, path: str | Path) -> dict[str, Any]:
    rows, errors = parse_product_csv(path)
    if errors and not rows:
        return {"added": 0, "skipped": 0, "errors": errors}
    added, skipped = repository.import_products(user_id, rows)
    return {"added": added, "skipped": skipped, "errors": errors}
