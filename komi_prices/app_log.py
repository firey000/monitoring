"""Журнал работы API: файл с уровнями и ротацией, чтение записей для экрана логов.

Файл `api.log` пишется в папку API_LOG_DIR (по умолчанию `logs/` рядом с проектом).
Ротация: при достижении 5 МБ файл переименовывается в api.log.1 ... api.log.5,
старые копии удаляются.
"""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOG_NAME = "komi_prices"
LOG_FILE_NAME = "api.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 5
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

_LINE = re.compile(
    r"^(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:,\d+)?) "
    r"(?P<level>[A-Z]+) (?P<logger>\S+) (?P<message>.*)$"
)
_HANDLER_MARK = "_komi_file_handler"


def configure_logging(directory: Path, level: str = "INFO") -> Path:
    """Настраивает логгер komi_prices: файл с ротацией и вывод в консоль. Повторный вызов безопасен."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / LOG_FILE_NAME
    logger = logging.getLogger(LOG_NAME)
    logger.setLevel(_level_value(level))
    if not any(getattr(h, _HANDLER_MARK, False) for h in logger.handlers):
        file_handler = RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter(FORMAT, TIME_FORMAT))
        setattr(file_handler, _HANDLER_MARK, True)
        logger.addHandler(file_handler)
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(FORMAT, TIME_FORMAT))
        logger.addHandler(console)
    return path


def mask_login(value: str | None) -> str:
    """Маскирует логин в журнале: видны первый символ и длина, остальное заменяется звёздочками.

    Пример: «administrator» → «a***». Пустое значение и переводы строк тоже обрабатываются.
    """
    text = (value or "").replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return "-"
    return f"{text[0]}***"


def _level_value(level: str) -> int:
    value = logging.getLevelName(level.upper())
    return value if isinstance(value, int) else logging.INFO


def read_entries(
    path: Path,
    level: str | None = None,
    query: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Возвращает записи журнала от новых к старым с фильтрами по уровню и тексту.

    Строки без отметки времени (продолжение трассировки) присоединяются к предыдущей записи.
    Читаются только текущий файл и ближайшие копии, пока не набран лимит.
    """
    wanted_level = level.upper() if level and level.upper() in LEVELS else None
    needle = query.strip().lower() if query and query.strip() else None
    entries: list[dict[str, Any]] = []
    for candidate in [path] + [path.with_name(f"{path.name}.{i}") for i in range(1, BACKUP_COUNT + 1)]:
        if not candidate.exists():
            continue
        lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
        parsed = _parse(lines)
        for entry in reversed(parsed):
            if wanted_level and entry["level"] != wanted_level:
                continue
            if needle and needle not in f"{entry['message']} {entry['logger']}".lower():
                continue
            entries.append(entry)
            if len(entries) >= limit:
                return entries
    return entries


def _parse(lines: list[str]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for line in lines:
        match = _LINE.match(line)
        if match:
            result.append({
                "time": match["time"][:19],
                "level": match["level"],
                "logger": match["logger"],
                "message": match["message"],
            })
        elif result:
            result[-1]["message"] += "\n" + line
    return result
