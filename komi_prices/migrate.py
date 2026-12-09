"""Версионные миграции схемы (пункт 2.6 REC): применение, откат, статус.

Файлы: sql/NNN_name.sql — вперёд; sql/down/NNN_down.sql — откат версии NNN.
Каждая миграция выполняется в своей транзакции вместе с записью в schema_migration (версия, имя, контрольная сумма).
Файлы уже применённых версий не меняются: при расхождении контрольной суммы раннер останавливается.
Базы, созданные до появления раннера (есть таблица user_account, но нет schema_migration), получают
базовую отметку для версий до BASELINE_VERSION включительно — схема в них уже соответствует этим файлам.
Одновременный запуск из нескольких процессов блокируется advisory-замком PostgreSQL.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
DOWN_DIR = SQL_DIR / "down"
BASELINE_VERSION = 6
LOCK_KEY = 412_700_001
_NAME = re.compile(r"^(\d{3})_([a-z0-9_]+)\.sql$")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path
    checksum: str


class MigrationError(RuntimeError):
    pass


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def available(sql_dir: Path = SQL_DIR) -> list[Migration]:
    items = []
    for path in sorted(sql_dir.glob("*.sql")):
        match = _NAME.match(path.name)
        if match:
            items.append(Migration(int(match.group(1)), match.group(2), path, _checksum(path)))
    versions = [item.version for item in items]
    if len(versions) != len(set(versions)):
        raise MigrationError("В sql/ две миграции с одинаковым номером.")
    return items


def _ensure_table(connection: psycopg.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migration (
            version INTEGER PRIMARY KEY,
            name VARCHAR(100) NOT NULL,
            checksum CHAR(64) NOT NULL,
            applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


# Признак того, что объекты версии уже есть в схеме. Базовая отметка ставится только при выполнении
# признака: версия без своих объектов (например, после неполного восстановления) применяется заново.
BASELINE_CHECKS = {
    1: "to_regclass('user_account') IS NOT NULL",
    2: "to_regclass('district') IS NOT NULL",
    3: ("EXISTS (SELECT 1 FROM data_source WHERE name = 'OpenStreetMap Nominatim') "
        "AND NOT EXISTS (SELECT 1 FROM data_source WHERE source_type = 'gis' "
        "AND name NOT IN ('OpenStreetMap Nominatim', 'Geoapify Places'))"),
    4: "to_regclass('idx_price_observation_product_observed') IS NOT NULL",
    5: ("EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'user_account' "
        "AND column_name = 'totp_secret')"),
    6: "to_regclass('import_mapping') IS NOT NULL",
}


def _baseline(connection: psycopg.Connection, items: list[Migration]) -> None:
    """Отмечает уже существующую схему (базы до раннера) как применённую до BASELINE_VERSION.

    Версия отмечается только если её признак найден; с первой ненайденной версии отметки
    прекращаются, и все последующие версии применит up().
    """
    count = connection.execute("SELECT count(*) AS n FROM schema_migration").fetchone()["n"]
    if count:
        return
    exists = connection.execute(
        "SELECT to_regclass('user_account') IS NOT NULL AS present"
    ).fetchone()["present"]
    if not exists:
        return
    for item in items:
        if item.version > BASELINE_VERSION:
            break
        check = BASELINE_CHECKS.get(item.version)
        if check is None:
            break
        present = connection.execute(f"SELECT {check} AS ok").fetchone()["ok"]
        if not present:
            break
        connection.execute(
            "INSERT INTO schema_migration (version, name, checksum) VALUES (%s, %s, %s)",
            (item.version, item.name, item.checksum),
        )


def _applied(connection: psycopg.Connection) -> dict[int, str]:
    rows = connection.execute("SELECT version, checksum FROM schema_migration ORDER BY version").fetchall()
    return {row["version"]: row["checksum"].strip() for row in rows}


def status(dsn: str, sql_dir: Path = SQL_DIR) -> list[dict]:
    items = available(sql_dir)
    with psycopg.connect(dsn, row_factory=psycopg.rows.dict_row) as connection:
        _ensure_table(connection)
        applied = _applied(connection)
    return [
        {
            "version": item.version,
            "name": item.name,
            "applied": item.version in applied,
            "changed": item.version in applied and applied[item.version] != item.checksum,
        }
        for item in items
    ]


# Только BEGIN; и COMMIT; верхнего уровня. END; не трогаем: это закрытие тела функции PL/pgSQL.
_TRANSACTION_CONTROL = re.compile(r"^\s*(BEGIN|COMMIT)\s*;\s*$", re.IGNORECASE | re.MULTILINE)


def _strip_transaction_control(script: str) -> str:
    """Убирает BEGIN/COMMIT верхнего уровня из файла миграции: транзакцию держит раннер.

    Файлы 001–004 писались для запуска через psql и содержат собственные BEGIN/COMMIT.
    Внутри транзакции раннера они ломают откат при ошибке (savepoint не существует).
    """
    return _TRANSACTION_CONTROL.sub("", script)


def _run_script(connection: psycopg.Connection, path: Path) -> None:
    connection.execute(_strip_transaction_control(path.read_text(encoding="utf-8")))


def up(dsn: str, sql_dir: Path = SQL_DIR) -> list[int]:
    """Применяет все недостающие миграции по порядку. Возвращает применённые версии."""
    items = available(sql_dir)
    done: list[int] = []
    with psycopg.connect(dsn, row_factory=psycopg.rows.dict_row, autocommit=True) as lock_conn:
        lock_conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            with psycopg.connect(dsn, row_factory=psycopg.rows.dict_row) as connection:
                _ensure_table(connection)
                _baseline(connection, items)
                connection.commit()
                applied = _applied(connection)
                for item in items:
                    if item.version in applied:
                        if applied[item.version] != item.checksum:
                            raise MigrationError(
                                f"Файл миграции {item.name} изменён после применения (версия {item.version})."
                            )
                        continue
                    with connection.transaction():
                        _run_script(connection, item.path)
                        connection.execute(
                            "INSERT INTO schema_migration (version, name, checksum) VALUES (%s, %s, %s)",
                            (item.version, item.name, item.checksum),
                        )
                    done.append(item.version)
        finally:
            lock_conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return done


def down_to(dsn: str, target: int, sql_dir: Path = SQL_DIR) -> list[int]:
    """Откатывает версии больше target, от новой к старой, по скриптам sql/down. Без скрипта — ошибка."""
    items = {item.version: item for item in available(sql_dir)}
    rolled: list[int] = []
    with psycopg.connect(dsn, row_factory=psycopg.rows.dict_row, autocommit=True) as lock_conn:
        lock_conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            with psycopg.connect(dsn, row_factory=psycopg.rows.dict_row) as connection:
                _ensure_table(connection)
                applied = sorted(_applied(connection), reverse=True)
                for version in applied:
                    if version <= target:
                        break
                    name = items[version].name if version in items else str(version)
                    script = DOWN_DIR / f"{version:03d}_down.sql"
                    if not script.exists():
                        raise MigrationError(f"Для версии {version} ({name}) нет скрипта отката {script.name}.")
                    with connection.transaction():
                        _run_script(connection, script)
                        connection.execute("DELETE FROM schema_migration WHERE version = %s", (version,))
                    rolled.append(version)
        finally:
            lock_conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return rolled
