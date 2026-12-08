from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row


REQUIRED_TABLES = {
    "district",
    "store",
    "product",
    "period",
    "data_source",
    "price_observation",
    "user_account",
    "role",
    "user_role",
    "import_batch",
    "api_cache",
    "report",
    "audit_log",
}


ISOLATION_LEVELS = {
    "read committed": psycopg.IsolationLevel.READ_COMMITTED,
    "repeatable read": psycopg.IsolationLevel.REPEATABLE_READ,
    "serializable": psycopg.IsolationLevel.SERIALIZABLE,
}
SERIALIZATION_RETRIES = 3


class Database:
    """Small PostgreSQL connection helper; every write uses a transaction."""

    def __init__(self, dsn: str):
        self.dsn = dsn

    @contextmanager
    def transaction(self, isolation: str | None = None) -> Iterator[psycopg.Connection]:
        """Транзакция. isolation: None (READ COMMITTED по умолчанию), 'repeatable read' или 'serializable' (пункт 2.5 SRS)."""
        connection = psycopg.connect(self.dsn, row_factory=dict_row)
        try:
            if isolation is not None:
                connection.isolation_level = ISOLATION_LEVELS[isolation]
            with connection.transaction():
                yield connection
        finally:
            connection.close()

    def check_connection(self) -> None:
        with self.transaction() as connection:
            connection.execute("SELECT 1")

    def missing_tables(self) -> set[str]:
        with self.transaction() as connection:
            rows = connection.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                """
            ).fetchall()
        present = {row["table_name"] for row in rows}
        return REQUIRED_TABLES - present

    def verify_schema(self) -> None:
        missing = self.missing_tables()
        if missing:
            names = ", ".join(sorted(missing))
            raise RuntimeError(
                "В базе не найдены таблицы проекта: "
                f"{names}. Сначала создайте схему по sql/001_initial_schema.sql "
                "или проверьте подключение к нужной базе."
            )