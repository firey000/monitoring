"""Импорт справочника магазинов из CSV (разделитель «;», кодировка UTF-8).

Колонки: district;name;address;latitude;longitude
- district: название района из справочника (например, Сыктывкар);
- latitude и longitude необязательны (пусто — координаты не заданы);
- строка-дубликат (тот же район, название и адрес без учёта регистра) пропускается.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .repository import Repository

REQUIRED_COLUMNS = ("district", "name", "address", "latitude", "longitude")
MANUAL_SOURCE_NAME = "Учебный импорт CSV"


@dataclass
class StoreCsvResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _coordinate(value: str, limit: float, label: str, line: int) -> float | None:
    text = value.strip().replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        raise ValueError(f"строка {line}: {label} не число") from None
    if not -limit <= number <= limit:
        raise ValueError(f"строка {line}: {label} вне допустимого диапазона")
    return number


def parse_store_csv(path: str | Path, districts: dict[str, int]) -> StoreCsvResult:
    result = StoreCsvResult()
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=";")
        missing = [name for name in REQUIRED_COLUMNS if name not in (reader.fieldnames or [])]
        if missing:
            result.errors.append("В файле нет колонок: " + ", ".join(missing))
            return result
        for line, raw in enumerate(reader, start=2):
            try:
                district_name = (raw["district"] or "").strip()
                district_id = districts.get(district_name)
                if district_id is None:
                    raise ValueError(f"строка {line}: район «{district_name}» не найден в справочнике")
                name = (raw["name"] or "").strip()
                address = (raw["address"] or "").strip()
                if len(name) < 2:
                    raise ValueError(f"строка {line}: название короче 2 символов")
                if not address or len(address) > 300:
                    raise ValueError(f"строка {line}: адрес пустой или длиннее 300 символов")
                if len(name) > 150:
                    raise ValueError(f"строка {line}: название длиннее 150 символов")
                result.rows.append(
                    {
                        "district_id": district_id,
                        "name": name,
                        "address": address,
                        "latitude": _coordinate(raw["latitude"] or "", 90, "широта", line),
                        "longitude": _coordinate(raw["longitude"] or "", 180, "долгота", line),
                    }
                )
            except ValueError as error:
                result.errors.append(str(error))
    return result


def import_store_csv(repository: Repository, user_id: int, path: str | Path) -> dict[str, Any]:
    districts = {row["name"]: row["district_id"] for row in repository.district_catalog()}
    parsed = parse_store_csv(path, districts)
    if parsed.errors and not parsed.rows:
        return {"added": 0, "skipped": 0, "errors": parsed.errors}
    added, skipped = repository.import_manual_stores(user_id, MANUAL_SOURCE_NAME, parsed.rows)
    return {"added": added, "skipped": skipped, "errors": parsed.errors}
