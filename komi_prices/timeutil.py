"""Сегодняшняя дата по Москве. На Windows без пакета tzdata ZoneInfo недоступен,
поэтому есть запасной вариант: Москва с 2014 года живёт без перехода на летнее время (UTC+3)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

MOSCOW_OFFSET = timedelta(hours=3)


def moscow_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Europe/Moscow"))
    except Exception:
        return datetime.now(timezone.utc) + MOSCOW_OFFSET


def moscow_today() -> date:
    return moscow_now().date()
