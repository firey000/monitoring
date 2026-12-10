"""Фоновые выгрузки с прогрессом (пункт 1.6 SRS).

Задание создаётся в таблице export_job, выполняется в отдельном потоке сервера и отчитывается в процентах:
выборка пакетами (до 80%), подготовка связанных сущностей и запись файла, затем 100%.
Файлы лежат в data/exports и хранятся FILE_TTL; после этого скачать файл нельзя, а запись задания остаётся.
Текст ошибки для пользователя не содержит подробностей сервера; подробности пишутся в лог.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .export_formats import EXTENSION, FORMATS, PDF_MAX_ROWS, write_export
from .paths import project_root

logger = logging.getLogger("komi_prices.export_jobs")

EXPORT_DIR = project_root() / "data" / "exports"
FILE_TTL = timedelta(hours=24)
MAX_JOB_ROWS = 100_000


def _cleanup(directory: Path) -> None:
    if not directory.exists():
        return
    cutoff = time.time() - FILE_TTL.total_seconds()
    for item in directory.iterdir():
        try:
            if item.is_file() and item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            logger.warning("Не удалось удалить старую выгрузку %s", item.name)


def submit(repository, user_id: int, file_format: str, columns: tuple[str, ...], filters: dict[str, Any],
           related: bool, delimiter: str, export_dir: Path | None = None, encoding: str = "utf-8-sig") -> int:
    """Ставит выгрузку в очередь и возвращает номер задания."""
    if file_format not in FORMATS:
        raise ValueError("Формат выгрузки не найден.")
    directory = export_dir or EXPORT_DIR
    job_id = repository.create_export_job(user_id, file_format, {
        "columns": list(columns),
        "filters": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in filters.items()},
        "related": related,
        "delimiter": delimiter,
        "encoding": encoding,
    })
    thread = threading.Thread(
        target=_run,
        args=(repository, job_id, file_format, columns, filters, related, delimiter, directory, encoding, True),
        name=f"export-job-{job_id}",
        daemon=True,
    )
    thread.start()
    return job_id


def _run(repository, job_id: int, file_format: str, columns: tuple[str, ...], filters: dict[str, Any],
         related: bool, delimiter: str, directory: Path, encoding: str = "utf-8-sig",
         cleanup: bool = True) -> None:
    try:
        repository.update_export_job(job_id, status="running", progress=1)

        def progress(done: int, total: int) -> None:
            value = 1 + int(79 * done / max(total, 1))
            repository.update_export_job(job_id, progress=min(80, value))

        rows, related_tables = repository.export_snapshot(
            filters, related=related, progress=progress, max_rows=MAX_JOB_ROWS
        )
        if file_format == "pdf" and len(rows) > PDF_MAX_ROWS:
            raise ValueError(f"PDF выгружается до {PDF_MAX_ROWS} строк. Сузьте период или выберите XLSX/CSV.")
        repository.update_export_job(job_id, progress=85)

        directory.mkdir(parents=True, exist_ok=True)
        if cleanup:
            _cleanup(directory)
        extension = "zip" if file_format == "csv" and related else EXTENSION[file_format]
        target = directory / f"job_{job_id}.{extension}"
        subtitle = f"Сформировано: {datetime.now():%d.%m.%Y %H:%M}"
        count = write_export(target, file_format, columns, rows, delimiter=delimiter,
                             related=related_tables, subtitle=subtitle, encoding=encoding)
        repository.update_export_job(
            job_id,
            status="done",
            progress=100,
            file_path=str(target),
            file_name=f"price_observations.{extension}",
            row_count=count,
            finished_at=datetime.now(),
        )
    except ValueError as error:
        repository.update_export_job(job_id, status="failed", error_message=str(error)[:400],
                                     finished_at=datetime.now())
    except Exception:
        logger.exception("Export job %s failed", job_id)
        repository.update_export_job(job_id, status="failed",
                                     error_message="Не удалось создать выгрузку. Подробности в журнале сервера.",
                                     finished_at=datetime.now())
