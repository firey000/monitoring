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


def parse_price_csv_stream(
    stream: TextIO,
    mapping: dict[str, str] | None = None,
    delimiter: str | None = None,
) -> CsvParseResult:
    """Разбирает CSV наблюдений.

    mapping — сопоставление «колонка приложения → колонка файла» (мастер импорта, пункт 1.5 SRS).
    Без mapping имена колонок файла должны совпадать с именами приложения.
    delimiter — «;» или «,»; если не задан, определяется автоматически.
    """
    if delimiter is None:
        sample = stream.read(4096)
        stream.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,")
        except csv.Error:
            dialect = csv.excel
    else:
        if delimiter not in (";", ","):
            return CsvParseResult((), ("Разделитель должен быть «;» или «,».",), 0)

        class _Dialect(csv.excel):
            pass

        _Dialect.delimiter = delimiter
        dialect = _Dialect

    reader = csv.DictReader(stream, dialect=dialect)
    if not reader.fieldnames:
        return CsvParseResult((), ("В файле отсутствует строка заголовков.",), 0)

    names = [name.strip().lstrip("\ufeff") for name in reader.fieldnames]
    if mapping is not None:
        problems = _mapping_problems(mapping, names)
        if problems:
            return CsvParseResult((), tuple(problems), 0)
        renames = {file_column: canonical for canonical, file_column in mapping.items()}
        names = [renames.get(name, name) for name in names]
    reader.fieldnames = names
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


def _mapping_problems(mapping: dict[str, str], file_columns: list[str]) -> list[str]:
    """Проверка сопоставления до разбора строк: все нужные поля указаны, колонки есть в файле."""
    problems: list[str] = []
    unknown = sorted(set(mapping) - REQUIRED_COLUMNS)
    if unknown:
        problems.append("Неизвестные поля в сопоставлении: " + ", ".join(unknown) + ".")
    absent = sorted(REQUIRED_COLUMNS - {k for k, v in mapping.items() if v})
    if absent:
        problems.append("Не сопоставлены обязательные поля: " + ", ".join(absent) + ".")
    chosen = [v for v in mapping.values() if v]
    if len(set(chosen)) != len(chosen):
        problems.append("Одна колонка файла сопоставлена с двумя полями.")
    not_in_file = sorted({v for v in chosen if v not in file_columns})
    if not_in_file:
        problems.append("Колонки не найдены в файле: " + ", ".join(not_in_file) + ".")
    return problems


def parse_price_csv(
    path: str | Path,
    mapping: dict[str, str] | None = None,
    delimiter: str | None = None,
) -> CsvParseResult:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        return parse_price_csv_stream(stream, mapping=mapping, delimiter=delimiter)