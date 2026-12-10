"""Автовыгрузка по расписанию (SRS 4.7 REC).

Расписание хранится в таблице export_schedule. Планировщик сервера раз в 30 секунд ищет
наступившие запуски. Каждый запуск создаёт задание в export_job (владелец — автор расписания),
поэтому файл скачивается тем же эндпоинтом, что и ручная выгрузка. Файлы хранятся по каждому
расписанию не дольше числа keep_files (старые удаляются). Время расписания — московское.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import export_jobs
from .export_formats import DELIMITERS, EXPORT_ENCODINGS, FORMATS, normalize_columns
from .paths import project_root
from .repository import Repository

logger = logging.getLogger("komi_prices.export_schedule")
TZ = ZoneInfo("Europe/Moscow")
AUTO_DIR = project_root() / "data" / "exports" / "auto"
CHECK_INTERVAL_SECONDS = 30
MAX_DUE_PER_TICK = 5
FREQUENCIES = ("daily", "weekly")


def next_run(after: datetime, frequency: str, weekday: int, run_time: time) -> datetime:
    """Ближайший запуск строго после момента after (в московском времени)."""
    local = after.astimezone(TZ)
    candidate = datetime.combine(local.date(), run_time, tzinfo=TZ)
    if frequency == "weekly":
        candidate += timedelta(days=(weekday - local.weekday()) % 7)
    if candidate <= local:
        candidate += timedelta(days=7 if frequency == "weekly" else 1)
    return candidate


def validate(values: dict[str, Any]) -> dict[str, Any]:
    """Проверяет параметры расписания и возвращает очищенные значения."""
    name = str(values.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ValueError("Укажите название расписания (до 80 символов).")
    file_format = str(values.get("format") or "csv")
    if file_format not in FORMATS:
        raise ValueError("Формат выгрузки не найден.")
    delimiter = str(values.get("delimiter") or ";")
    if delimiter not in DELIMITERS:
        raise ValueError("Разделитель должен быть «;» или «,».")
    encoding = str(values.get("encoding") or "utf-8-sig")
    if encoding not in EXPORT_ENCODINGS:
        raise ValueError("Кодировка выгрузки: UTF-8 с BOM или Windows-1251.")
    frequency = str(values.get("frequency") or "daily")
    if frequency not in FREQUENCIES:
        raise ValueError("Периодичность: ежедневно или еженедельно.")
    try:
        run_time = datetime.strptime(str(values.get("run_time") or "06:00"), "%H:%M").time()
    except ValueError:
        raise ValueError("Время запуска укажите в формате ЧЧ:ММ.") from None
    try:
        weekday = int(values.get("weekday") or 0)
        period_days = int(values.get("period_days") or 0)
        keep_files = int(values.get("keep_files") or 30)
    except (TypeError, ValueError):
        raise ValueError("Дни, период и число файлов — целые числа.") from None
    if not 0 <= weekday <= 6:
        raise ValueError("День недели: от 0 (понедельник) до 6 (воскресенье).")
    if not 0 <= period_days <= 3650:
        raise ValueError("Период выгрузки: от 0 (все данные) до 3650 дней.")
    if not 1 <= keep_files <= 365:
        raise ValueError("Хранить файлов: от 1 до 365.")
    columns = str(values.get("columns") or "")
    normalize_columns(columns)  # проверка списка колонок
    return {
        "name": name, "file_format": file_format, "columns_list": columns[:300], "delimiter": delimiter,
        "encoding": encoding, "include_related": bool(values.get("related")), "period_days": period_days,
        "frequency": frequency, "weekday": weekday, "run_time": run_time, "enabled": bool(values.get("enabled", True)),
        "keep_files": keep_files,
    }


_COLUMNS = ("schedule_id, name, file_format, columns_list, delimiter, encoding, include_related, period_days, "
            "frequency, weekday, to_char(run_time, 'HH24:MI') AS run_time, enabled, keep_files, next_run_at, "
            "last_run_at, last_status, last_error")


def list_schedules(database, user_id: int) -> list[dict[str, Any]]:
    with database.transaction() as connection:
        rows = connection.execute(
            f"SELECT {_COLUMNS} FROM export_schedule WHERE user_id = %s ORDER BY name, schedule_id",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def save_schedule(database, user_id: int, values: dict[str, Any], schedule_id: int | None) -> int:
    data = validate(values)
    now = datetime.now(TZ)
    next_at = next_run(now, data["frequency"], data["weekday"], data["run_time"])
    params = (data["name"], data["file_format"], data["columns_list"], data["delimiter"], data["encoding"],
              data["include_related"], data["period_days"], data["frequency"], data["weekday"], data["run_time"],
              data["enabled"], data["keep_files"], next_at)
    with database.transaction() as connection:
        if schedule_id is None:
            row = connection.execute(
                """
                INSERT INTO export_schedule (user_id, name, file_format, columns_list, delimiter, encoding,
                    include_related, period_days, frequency, weekday, run_time, enabled, keep_files, next_run_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING schedule_id
                """,
                (user_id, *params),
            ).fetchone()
            return row["schedule_id"]
        row = connection.execute(
            """
            UPDATE export_schedule SET name = %s, file_format = %s, columns_list = %s, delimiter = %s,
                encoding = %s, include_related = %s, period_days = %s, frequency = %s, weekday = %s,
                run_time = %s, enabled = %s, keep_files = %s, next_run_at = %s
            WHERE schedule_id = %s AND user_id = %s
            RETURNING schedule_id
            """,
            (*params, schedule_id, user_id),
        ).fetchone()
        if row is None:
            raise ValueError("Расписание не найдено.")
        return row["schedule_id"]


def delete_schedule(database, user_id: int, schedule_id: int) -> None:
    with database.transaction() as connection:
        row = connection.execute(
            "DELETE FROM export_schedule WHERE schedule_id = %s AND user_id = %s RETURNING schedule_id",
            (schedule_id, user_id),
        ).fetchone()
    if row is None:
        raise ValueError("Расписание не найдено.")


def _prune(directory, keep: int) -> None:
    if not directory.exists():
        return
    files = sorted((p for p in directory.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            logger.warning("Не удалось удалить старый файл автовыгрузки %s", old.name)


def run_schedule(database, row: dict[str, Any]) -> str:
    """Выполняет одну автовыгрузку и записывает результат в расписание. Возвращает статус."""
    repository = Repository(database)
    schedule_id = row["schedule_id"]
    owner = row["user_id"]
    period = int(row["period_days"] or 0)
    filters = {
        "search": "",
        "product_id": None,
        "district_id": None,
        "date_from": (date.today() - timedelta(days=period)) if period else None,
        "date_to": None,
    }
    columns = normalize_columns(row["columns_list"] or "")
    related = bool(row["include_related"]) and row["file_format"] == "csv"
    directory = AUTO_DIR / str(schedule_id)
    job_id = repository.create_export_job(owner, row["file_format"], {
        "columns": list(columns), "filters": {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                                              for k, v in filters.items()},
        "related": related, "delimiter": row["delimiter"], "encoding": row["encoding"],
        "schedule_id": schedule_id,
    })
    export_jobs._run(repository, job_id, row["file_format"], columns, filters, related, row["delimiter"],
                     directory, row["encoding"], False)
    with database.transaction() as connection:
        job = connection.execute("SELECT status::text AS status, error_message FROM export_job WHERE job_id = %s",
                                 (job_id,)).fetchone()
    status = job["status"] if job else "failed"
    error = (job or {}).get("error_message") if status != "done" else None
    with database.transaction() as connection:
        connection.execute(
            "UPDATE export_schedule SET last_run_at = now(), last_status = %s, last_error = %s WHERE schedule_id = %s",
            (status, (error or None) and error[:400], schedule_id),
        )
    _prune(directory, int(row["keep_files"] or 30))
    return status


def run_due(database) -> int:
    """Ставит в очередь наступившие расписания и выполняет их. Возвращает число запусков."""
    now = datetime.now(TZ)
    with database.transaction() as connection:
        due = connection.execute(
            """
            SELECT schedule_id, user_id, file_format, columns_list, delimiter, encoding, include_related,
                   period_days, frequency, weekday, run_time, keep_files
            FROM export_schedule
            WHERE enabled AND next_run_at <= %s
            ORDER BY next_run_at
            LIMIT %s
            FOR UPDATE SKIP LOCKED
            """,
            (now, MAX_DUE_PER_TICK),
        ).fetchall()
        for row in due:  # сразу сдвигаем следующий запуск, чтобы не запустить дважды
            connection.execute(
                "UPDATE export_schedule SET next_run_at = %s WHERE schedule_id = %s",
                (next_run(now, row["frequency"], row["weekday"], row["run_time"]), row["schedule_id"]),
            )
    for row in due:
        try:
            run_schedule(database, dict(row))
        except Exception:
            logger.exception("Автовыгрузка %s завершилась ошибкой", row["schedule_id"])
    return len(due)


def run_now(database, user_id: int, schedule_id: int) -> None:
    """Ручной запуск расписания (кнопка «Выполнить сейчас»). Выполняется в фоне."""
    with database.transaction() as connection:
        row = connection.execute(
            "SELECT * FROM export_schedule WHERE schedule_id = %s AND user_id = %s", (schedule_id, user_id)
        ).fetchone()
    if row is None:
        raise ValueError("Расписание не найдено.")
    threading.Thread(target=run_schedule, args=(database, dict(row)), name=f"auto-export-{schedule_id}",
                     daemon=True).start()


class Scheduler:
    """Фоновый цикл проверки расписаний; запускается и останавливается вместе с API."""

    def __init__(self, database) -> None:
        self.database = database
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="export-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(CHECK_INTERVAL_SECONDS):
            try:
                run_due(self.database)
            except Exception:
                logger.exception("Ошибка планировщика автовыгрузки")
