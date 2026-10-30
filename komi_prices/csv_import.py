from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO


REQUIRED_COLUMNS = {
    "product_id",
    "store_id",
    "period_id",
    "source_id",
    "price_value",
    "observed_at",
    "is_promotional",
}


@dataclass(frozen=True)
class PriceCsvRow:
    line_number: int
    product_id: int
    store_id: int
    period_id: int
    source_id: int
    price_value: Decimal
    observed_at: datetime
    is_promotional: bool


@dataclass(frozen=True)
class CsvParseResult:
    rows: tuple[PriceCsvRow, ...]
    errors: tuple[str, ...]
    total_rows: int


def _parse_bool(value: str) -> bool:
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes", "да"}:
        return True
    if normalized in {"false", "0", "no", "нет", ""}:
        return False
    raise ValueError("is_promotional должен быть true/false, 1/0 или да/нет")


def _parse_timestamp(value: str) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def parse_price_csv_stream(stream: TextIO) -> CsvParseResult:
    sample = stream.read(4096)
    stream.seek(0)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(stream, dialect=dialect)
    if not reader.fieldnames:
        return CsvParseResult((), ("В файле отсутствует строка заголовков.",), 0)

    reader.fieldnames = [name.strip().lstrip("\ufeff") for name in reader.fieldnames]
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        names = ", ".join(sorted(missing))
        return CsvParseResult(
            (),
            (f"Не хватает обязательных колонок: {names}.",),
            0,
        )

    rows: list[PriceCsvRow] = []
    errors: list[str] = []
    total_rows = 0

    for line_number, raw in enumerate(reader, start=2):
        if not raw or not any((value or "").strip() for value in raw.values()):
            continue
        total_rows += 1
        try:
            ids = {
                field: int((raw.get(field) or "").strip())
                for field in ("product_id", "store_id", "period_id", "source_id")
            }
            if any(value <= 0 for value in ids.values()):
                raise ValueError("идентификаторы должны быть положительными числами")

            price_text = (raw.get("price_value") or "").strip().replace(",", ".")
            price_value = Decimal(price_text)
            if not price_value.is_finite() or price_value < 0:
                raise ValueError("price_value должен быть числом не меньше нуля")

            rows.append(
                PriceCsvRow(
                    line_number=line_number,
                    **ids,
                    price_value=price_value,
                    observed_at=_parse_timestamp(raw.get("observed_at") or ""),
                    is_promotional=_parse_bool(raw.get("is_promotional") or ""),
                )
            )
        except (ValueError, InvalidOperation, OverflowError) as error:
            errors.append(f"Строка {line_number}: {error}.")

    return CsvParseResult(tuple(rows), tuple(errors), total_rows)


def parse_price_csv(path: str | Path) -> CsvParseResult:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        return parse_price_csv_stream(stream)