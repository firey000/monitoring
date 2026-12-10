from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .csv_import import CsvParseResult, PriceCsvRow, parse_price_csv, read_csv_text
from .database import SERIALIZATION_RETRIES, Database
from .models import PERMISSION_KEYS, PROTECTED_ADMIN_PERMISSIONS, ROLE_NAMES


def _write_audit(
    connection: psycopg.Connection,
    user_id: int,
    entity_name: str,
    entity_id: int | None,
    action: str,
    old_data: dict[str, Any] | None = None,
    new_data: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO audit_log
            (user_id, entity_name, entity_id, action_type, old_data, new_data)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            user_id,
            entity_name,
            entity_id,
            action,
            Jsonb(old_data, dumps=lambda value: json.dumps(value, default=str))
            if old_data is not None
            else None,
            Jsonb(new_data, dumps=lambda value: json.dumps(value, default=str))
            if new_data is not None
            else None,
        ),
    )


MONTH_NAMES = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)
PERIOD_MONTHS_BACK = 12
PERIOD_MONTHS_AHEAD = 2


def _default_periods(today: date) -> list[tuple[str, date, date, str]]:
    """Месяцы и недели (с понедельника) от PERIOD_MONTHS_BACK назад до PERIOD_MONTHS_AHEAD вперёд."""
    base = today.year * 12 + (today.month - 1)
    first_month = base - PERIOD_MONTHS_BACK
    last_month = base + PERIOD_MONTHS_AHEAD
    periods: list[tuple[str, date, date, str]] = []
    for index in range(first_month, last_month + 1):
        year, month = divmod(index, 12)
        month += 1
        last_day = calendar.monthrange(year, month)[1]
        periods.append(
            ("month", date(year, month, 1), date(year, month, last_day),
             f"{MONTH_NAMES[month - 1]} {year}")
        )
    first_year, first_zero_month = divmod(first_month, 12)
    horizon_start = date(first_year, first_zero_month + 1, 1)
    year, month = divmod(last_month, 12)
    horizon_end = date(year, month + 1, calendar.monthrange(year, month + 1)[1])
    monday = horizon_start - timedelta(days=horizon_start.weekday())
    while monday <= horizon_end:
        sunday = monday + timedelta(days=6)
        periods.append(("week", monday, sunday, f"Неделя {monday:%d.%m}–{sunday:%d.%m.%Y}"))
        monday += timedelta(days=7)
    return periods


def _ensure_default_periods(connection: psycopg.Connection, today: date) -> None:
    """Добавляет недостающие периоды. Недели, которые пересекаются с уже заведёнными, не создаются."""
    existing_weeks = [
        (row["date_from"], row["date_to"])
        for row in connection.execute(
            "SELECT date_from, date_to FROM period WHERE period_type = 'week'"
        ).fetchall()
    ]
    rows = []
    for period_type, date_from, date_to, label in _default_periods(today):
        if period_type == "week" and any(
            date_from <= old_to and date_to >= old_from for old_from, old_to in existing_weeks
        ):
            continue
        rows.append((period_type, date_from, date_to, label))
    if rows:
        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO period (period_type, date_from, date_to, label)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                rows,
            )


PRICE_SELECT = """
    observation.price_id,
    observation.product_id,
    observation.store_id,
    observation.period_id,
    observation.source_id,
    observation.price_value,
    observation.currency,
    observation.is_promotional,
    observation.observed_at,
    product.name AS product_name,
    store.name AS store_name,
    district.name AS district_name,
    data_source.name AS source_name,
    period.label AS period_label
"""
PRICE_FROM = """
FROM price_observation AS observation
JOIN product ON product.product_id = observation.product_id
JOIN store ON store.store_id = observation.store_id
JOIN district ON district.district_id = store.district_id
JOIN data_source ON data_source.source_id = observation.source_id
JOIN period ON period.period_id = observation.period_id
"""


def _price_conditions(
    search: str = "",
    product_id: int | None = None,
    district_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    published_only: bool = False,
) -> tuple[list[str], list[Any]]:
    """Условия фильтра наблюдений цен; общие для списка, выгрузки и предпросмотра."""
    conditions: list[str] = []
    parameters: list[Any] = []
    if search.strip():
        conditions.append("(product.name ILIKE %s OR store.name ILIKE %s OR district.name ILIKE %s)")
        term = f"%{search.strip()}%"
        parameters.extend((term, term, term))
    if product_id:
        conditions.append("observation.product_id = %s")
        parameters.append(product_id)
    if district_id:
        conditions.append("store.district_id = %s")
        parameters.append(district_id)
    if published_only:
        # Снятые с публикации районы (SRS 4.3) не попадают в выгрузки.
        conditions.append("district.is_published")
    if date_from:
        conditions.append("period.date_to >= %s")
        parameters.append(date_from)
    if date_to:
        conditions.append("period.date_from <= %s")
        parameters.append(date_to)
    return conditions, parameters


# Допустимые единицы товара (то же ограничение CHECK в sql/001). Проверяется до записи, чтобы сообщение было понятным.
PRODUCT_UNITS = ("шт.", "кг", "л", "упак.")


class DuplicateRecordError(ValueError):
    """Такая запись уже есть. Проверка выполняется до записи, чтобы сообщение было понятным (SRS 3.3 REC)."""


def _check_product_duplicate(connection, values: dict[str, Any], product_id: int | None) -> None:
    row = connection.execute(
        "SELECT product_id FROM product WHERE name = %s AND unit = %s AND product_id <> %s LIMIT 1",
        (values["name"], values["unit"], product_id or 0),
    ).fetchone()
    if row is not None:
        raise DuplicateRecordError("Товар с таким названием и единицей измерения уже есть. Измените название или единицу.")


def _check_store_duplicate(connection, values: dict[str, Any], store_id: int | None) -> None:
    # Как при импорте: район, название и адрес без учёта регистра
    row = connection.execute(
        """
        SELECT store_id FROM store
        WHERE district_id = %s AND lower(name) = lower(%s) AND lower(address) = lower(%s) AND store_id <> %s
        LIMIT 1
        """,
        (values["district_id"], values["name"].strip(), values["address"].strip(), store_id or 0),
    ).fetchone()
    if row is not None:
        raise DuplicateRecordError("Магазин с таким названием и адресом в этом районе уже есть.")


def _check_price_duplicate(connection, values: dict[str, Any], price_id: int | None) -> None:
    row = connection.execute(
        """
        SELECT price_id FROM price_observation
        WHERE product_id = %s AND store_id = %s AND period_id = %s AND source_id = %s AND observed_at = %s
          AND price_id <> %s
        LIMIT 1
        """,
        (values["product_id"], values["store_id"], values["period_id"], values["source_id"],
         values["observed_at"], price_id or 0),
    ).fetchone()
    if row is not None:
        raise DuplicateRecordError(
            "Такое ценовое наблюдение уже есть: тот же товар, магазин, источник и дата/время."
        )


class Repository:
    def __init__(self, database: Database):
        self.database = database

    def dashboard(self) -> dict[str, int]:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT
                    (SELECT count(*) FROM product WHERE is_active) AS products,
                    (SELECT count(*) FROM store WHERE is_active) AS stores,
                    (SELECT count(*) FROM price_observation) AS observations,
                    (SELECT count(*) FROM import_batch) AS imports,
                    (SELECT count(*) FROM district) AS districts
                """
            ).fetchone()
        return dict(row)

    # ---- запросы к внешним API, кеш, статистика дашборда (пункты 1.7, 1.8, 4.5, 4.6 SRS) ----

    def record_external_request(
        self, service: str, operation: str, outcome: str, duration_ms: int,
        http_code: int | None = None, message: str = "",
    ) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO external_request_log
                    (service, operation, outcome, http_code, duration_ms, message)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (service, operation, outcome, http_code, max(0, int(duration_ms)), (message or "")[:300]),
            )

    def external_request_summary(self, hours: int = 24) -> dict[str, int]:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT count(*) AS requests,
                       count(*) FILTER (WHERE outcome <> 'ok') AS errors,
                       count(*) FILTER (WHERE outcome = 'rate_limited') AS rate_limited,
                       count(*) FILTER (WHERE outcome = 'timeout') AS timeouts
                FROM external_request_log
                WHERE created_at >= CURRENT_TIMESTAMP - make_interval(hours => %s)
                """,
                (hours,),
            ).fetchone()
        return dict(row)

    def external_request_log(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT request_id, service, operation, outcome, http_code, duration_ms,
                       message, created_at
                FROM external_request_log
                ORDER BY created_at DESC, request_id DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()

    def cache_overview(self) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT count(*) AS entries,
                       count(*) FILTER (WHERE expires_at <= CURRENT_TIMESTAMP) AS expired,
                       coalesce(sum(pg_column_size(response_body)), 0) AS size_bytes,
                       min(received_at) AS oldest_at,
                       max(received_at) AS newest_at
                FROM api_cache
                """
            ).fetchone()
        return dict(row)

    def cache_entries(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT c.cache_id, c.source_id, s.name AS source_name,
                       left(c.request_key, 40) AS request_short,
                       c.status, c.received_at, c.expires_at,
                       pg_column_size(c.response_body) AS size_bytes,
                       greatest(0, floor(extract(epoch FROM c.expires_at - CURRENT_TIMESTAMP)))::bigint
                           AS ttl_seconds
                FROM api_cache AS c
                JOIN data_source AS s ON s.source_id = c.source_id
                ORDER BY c.received_at DESC, c.cache_id DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()

    def invalidate_cache(self, cache_id: int | None = None, source_id: int | None = None) -> int:
        """Выборочная инвалидация: одна запись, все записи источника или весь кеш (пункт 4.5 SRS)."""
        with self.database.transaction() as connection:
            if cache_id is not None:
                cursor = connection.execute("DELETE FROM api_cache WHERE cache_id = %s", (cache_id,))
            elif source_id is not None:
                cursor = connection.execute("DELETE FROM api_cache WHERE source_id = %s", (source_id,))
            else:
                cursor = connection.execute("DELETE FROM api_cache")
            return cursor.rowcount

    def purge_expired_cache(self) -> int:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "DELETE FROM api_cache WHERE expires_at <= CURRENT_TIMESTAMP"
            )
            return cursor.rowcount

    def has_permission(self, roles: list[str], permission: str) -> bool:
        """Есть ли право хотя бы у одной из ролей (таблица role_permission, пункт 1.2 SRS)."""
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT 1 AS found
                FROM role_permission AS grant_row
                JOIN role ON role.role_id = grant_row.role_id
                WHERE role.name = ANY(%s) AND grant_row.permission = %s
                LIMIT 1
                """,
                (list(roles), permission),
            ).fetchone()
        return row is not None

    def permissions_for(self, roles: list[str]) -> list[str]:
        with self.database.transaction() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT grant_row.permission AS permission
                FROM role_permission AS grant_row
                JOIN role ON role.role_id = grant_row.role_id
                WHERE role.name = ANY(%s)
                ORDER BY grant_row.permission
                """,
                (list(roles),),
            ).fetchall()
        return [row["permission"] for row in rows]

    def role_permission_matrix(self) -> dict[str, Any]:
        """Матрица «роль → права» для экрана администратора."""
        with self.database.transaction() as connection:
            role_rows = connection.execute(
                "SELECT name FROM role ORDER BY role_id"
            ).fetchall()
            grant_rows = connection.execute(
                """
                SELECT role.name AS role, grant_row.permission AS permission
                FROM role_permission AS grant_row
                JOIN role ON role.role_id = grant_row.role_id
                """
            ).fetchall()
        allowed: dict[str, list[str]] = {row["name"]: [] for row in role_rows}
        for row in grant_rows:
            allowed.setdefault(row["role"], []).append(row["permission"])
        return {
            "roles": [row["name"] for row in role_rows],
            "permissions": list(PERMISSION_KEYS),
            "allowed": {name: sorted(items) for name, items in allowed.items()},
        }

    def save_role_permissions(self, actor_id: int, role_name: str, permissions: list[str]) -> dict[str, Any]:
        """Заменяет набор прав роли. У администратора нельзя снять управляющие права (защита от блокировки)."""
        if role_name not in ROLE_NAMES:
            raise ValueError("Неизвестная роль.")
        unknown = sorted(set(permissions) - set(PERMISSION_KEYS))
        if unknown:
            raise ValueError("Неизвестные права: " + ", ".join(unknown))
        wanted = sorted(set(permissions))
        if role_name == "administrator":
            missing = sorted(PROTECTED_ADMIN_PERMISSIONS - set(wanted))
            if missing:
                raise ValueError("У администратора нельзя снять права: " + ", ".join(missing))
        with self.database.transaction() as connection:
            role_row = connection.execute(
                "SELECT role_id FROM role WHERE name = %s", (role_name,)
            ).fetchone()
            if role_row is None:
                raise ValueError("Неизвестная роль.")
            role_id = role_row["role_id"]
            old = [
                row["permission"]
                for row in connection.execute(
                    "SELECT permission FROM role_permission WHERE role_id = %s ORDER BY permission",
                    (role_id,),
                ).fetchall()
            ]
            connection.execute("DELETE FROM role_permission WHERE role_id = %s", (role_id,))
            for permission in wanted:
                connection.execute(
                    "INSERT INTO role_permission (role_id, permission) VALUES (%s, %s)",
                    (role_id, permission),
                )
            _write_audit(
                connection, actor_id, "role_permission", role_id, "update",
                {"role": role_name, "permissions": old},
                {"role": role_name, "permissions": wanted},
            )
        return {"role": role_name, "permissions": wanted}

    def dashboard_stats(self) -> dict[str, Any]:
        """Счётчики и ряды за 14 дней для дашборда (пункт 4.6 SRS)."""
        with self.database.transaction() as connection:
            totals = connection.execute(
                """
                SELECT (SELECT count(*) FROM price_observation) AS observations,
                       (SELECT count(*) FROM import_batch) AS imports,
                       (SELECT count(*) FROM user_account WHERE is_active) AS users,
                       (SELECT count(*) FROM product WHERE is_active) AS products,
                       (SELECT count(*) FROM store WHERE is_active) AS stores
                """
            ).fetchone()
            series = connection.execute(
                """
                SELECT d::date AS day,
                       (SELECT count(*) FROM import_batch b
                         WHERE b.started_at::date = d::date) AS imports,
                       (SELECT count(*) FROM external_request_log e
                         WHERE e.created_at::date = d::date AND e.outcome <> 'ok') AS api_errors
                FROM generate_series(CURRENT_DATE - 13, CURRENT_DATE, interval '1 day') AS d
                ORDER BY d
                """
            ).fetchall()
        result = dict(totals)
        result["api_errors_24h"] = self.external_request_summary(24)["errors"]
        result["series"] = [dict(row) for row in series]
        return result

    def products(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT product_id, name, category, unit, is_active
                FROM product
                WHERE is_active
                ORDER BY name
                """
            ).fetchall()

    def product_catalog(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT product_id, name, category, unit, rosstat_code, is_active
                FROM product
                ORDER BY is_active DESC, name
                """
            ).fetchall()

    def save_product(
        self, user_id: int, values: dict[str, Any], product_id: int | None = None
    ) -> int:
        with self.database.transaction() as connection:
            _check_product_duplicate(connection, values, product_id)
            if product_id is None:
                row = connection.execute(
                    """
                    INSERT INTO product (name, category, unit, rosstat_code)
                    VALUES (%s, %s, %s, %s)
                    RETURNING product_id
                    """,
                    (
                        values["name"],
                        values["category"],
                        values["unit"],
                        values.get("rosstat_code") or None,
                    ),
                ).fetchone()
                new_id = row["product_id"]
                _write_audit(
                    connection, user_id, "product", new_id, "insert", new_data=values
                )
                return new_id

            old = connection.execute(
                """
                SELECT name, category, unit, rosstat_code, is_active
                FROM product WHERE product_id = %s FOR UPDATE
                """,
                (product_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Товар не найден.")
            connection.execute(
                """
                UPDATE product
                SET name = %s, category = %s, unit = %s, rosstat_code = %s
                WHERE product_id = %s
                """,
                (
                    values["name"],
                    values["category"],
                    values["unit"],
                    values.get("rosstat_code") or None,
                    product_id,
                ),
            )
            _write_audit(
                connection,
                user_id,
                "product",
                product_id,
                "update",
                dict(old),
                values,
            )
            return product_id

    def set_product_active(self, user_id: int, product_id: int, active: bool) -> None:
        with self.database.transaction() as connection:
            old = connection.execute(
                "SELECT name, is_active FROM product WHERE product_id = %s FOR UPDATE",
                (product_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Товар не найден.")
            connection.execute(
                "UPDATE product SET is_active = %s WHERE product_id = %s",
                (active, product_id),
            )
            _write_audit(
                connection,
                user_id,
                "product",
                product_id,
                "update",
                dict(old),
                {"is_active": active},
            )

    def districts(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                "SELECT district_id, name FROM district ORDER BY name"
            ).fetchall()

    def stores(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT store_id, name, address, district_id
                FROM store
                WHERE is_active
                ORDER BY name
                """
            ).fetchall()

    def store_catalog(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT store.store_id, store.name, store.address,
                       store.district_id, district.name AS district_name,
                       store.source_id, source.name AS source_name,
                       store.latitude, store.longitude, store.external_id,
                       store.is_active
                FROM store
                JOIN district ON district.district_id = store.district_id
                JOIN data_source AS source ON source.source_id = store.source_id
                ORDER BY store.is_active DESC, store.name
                """
            ).fetchall()

    def save_store(
        self, user_id: int, values: dict[str, Any], store_id: int | None = None
    ) -> int:
        with self.database.transaction() as connection:
            _check_store_duplicate(connection, values, store_id)
            if store_id is None:
                row = connection.execute(
                    """
                    INSERT INTO store
                        (district_id, source_id, name, address, latitude,
                         longitude, external_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING store_id
                    """,
                    (
                        values["district_id"],
                        values["source_id"],
                        values["name"],
                        values["address"],
                        values.get("latitude"),
                        values.get("longitude"),
                        values.get("external_id") or None,
                    ),
                ).fetchone()
                new_id = row["store_id"]
                _write_audit(
                    connection, user_id, "store", new_id, "insert", new_data=values
                )
                return new_id

            old = connection.execute(
                """
                SELECT district_id, source_id, name, address, latitude,
                       longitude, external_id, is_active
                FROM store WHERE store_id = %s FOR UPDATE
                """,
                (store_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Магазин не найден.")
            connection.execute(
                """
                UPDATE store
                SET district_id = %s, source_id = %s, name = %s, address = %s,
                    latitude = %s, longitude = %s, external_id = %s
                WHERE store_id = %s
                """,
                (
                    values["district_id"],
                    values["source_id"],
                    values["name"],
                    values["address"],
                    values.get("latitude"),
                    values.get("longitude"),
                    values.get("external_id") or None,
                    store_id,
                ),
            )
            _write_audit(
                connection,
                user_id,
                "store",
                store_id,
                "update",
                dict(old),
                values,
            )
            return store_id

    def set_store_active(self, user_id: int, store_id: int, active: bool) -> None:
        with self.database.transaction() as connection:
            old = connection.execute(
                "SELECT name, is_active FROM store WHERE store_id = %s FOR UPDATE",
                (store_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Магазин не найден.")
            connection.execute(
                "UPDATE store SET is_active = %s WHERE store_id = %s",
                (active, store_id),
            )
            _write_audit(
                connection,
                user_id,
                "store",
                store_id,
                "update",
                dict(old),
                {"is_active": active},
            )

    def update_store_coordinates(
        self,
        user_id: int,
        store_id: int,
        latitude: float,
        longitude: float,
    ) -> None:
        with self.database.transaction() as connection:
            old = connection.execute(
                """
                SELECT name, address, latitude, longitude
                FROM store WHERE store_id = %s FOR UPDATE
                """,
                (store_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Магазин не найден.")
            connection.execute(
                """
                UPDATE store SET latitude = %s, longitude = %s
                WHERE store_id = %s
                """,
                (latitude, longitude, store_id),
            )
            _write_audit(
                connection,
                user_id,
                "store",
                store_id,
                "update",
                old_data=dict(old),
                new_data={
                    "name": old["name"],
                    "address": old["address"],
                    "latitude": latitude,
                    "longitude": longitude,
                },
            )

    def district_catalog(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT district_id, name, district_type, code, is_published
                FROM district ORDER BY name
                """
            ).fetchall()

    def set_district_published(self, actor_id: int, district_id: int, published: bool) -> None:
        """Публикация района (SRS 4.3): снятый с публикации район не попадает в выгрузки цен."""
        with self.database.transaction() as connection:
            row = connection.execute(
                "UPDATE district SET is_published = %s WHERE district_id = %s RETURNING name",
                (published, district_id),
            ).fetchone()
            if row is None:
                raise ValueError("Район не найден.")
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'district', %s, 'update', %s)
                """,
                (actor_id, district_id, Jsonb({"is_published": published, "name": row["name"]})),
            )

    def save_district(
        self, user_id: int, values: dict[str, Any], district_id: int | None = None
    ) -> int:
        with self.database.transaction() as connection:
            if district_id is None:
                row = connection.execute(
                    """
                    INSERT INTO district (name, district_type, code)
                    VALUES (%s, %s, %s)
                    RETURNING district_id
                    """,
                    (values["name"], values["district_type"], values.get("code") or None),
                ).fetchone()
                new_id = row["district_id"]
                _write_audit(
                    connection, user_id, "district", new_id, "insert", new_data=values
                )
                return new_id

            old = connection.execute(
                """
                SELECT name, district_type, code FROM district
                WHERE district_id = %s FOR UPDATE
                """,
                (district_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Район не найден.")
            connection.execute(
                """
                UPDATE district SET name = %s, district_type = %s, code = %s
                WHERE district_id = %s
                """,
                (
                    values["name"],
                    values["district_type"],
                    # код района меняется только если он передан; иначе сохраняем прежний
                    (values["code"] or None) if "code" in values else old["code"],
                    district_id,
                ),
            )
            _write_audit(
                connection,
                user_id,
                "district",
                district_id,
                "update",
                dict(old),
                values,
            )
            return district_id

    def periods(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            today = datetime.now(ZoneInfo("Europe/Moscow")).date()
            _ensure_default_periods(connection, today)
            return connection.execute(
                """
                SELECT period_id, period_type, date_from, date_to, label
                FROM period
                ORDER BY date_from DESC, period_id DESC
                """
            ).fetchall()

    def sources(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT source_id, name, source_type
                FROM data_source
                WHERE is_active
                ORDER BY name
                """
            ).fetchall()

    def ensure_search_source(self) -> int:
        """Источник для магазинов, найденных через OpenStreetMap Nominatim."""
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO data_source (name, source_type, base_url, is_active)
                VALUES (
                    'OpenStreetMap Nominatim',
                    'gis',
                    'https://nominatim.openstreetmap.org',
                    TRUE
                )
                ON CONFLICT (name) DO UPDATE
                SET is_active = TRUE
                RETURNING source_id
                """
            ).fetchone()
            return int(row["source_id"])

    def ensure_external_source(self, name: str, base_url: str) -> int:
        """Регистрирует внешний источник (геосервис) или включает ранее созданный."""
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO data_source (name, source_type, base_url, is_active)
                VALUES (%s, 'gis', %s, TRUE)
                ON CONFLICT (name) DO UPDATE
                SET base_url = EXCLUDED.base_url,
                    is_active = TRUE
                RETURNING source_id
                """,
                (name, base_url),
            ).fetchone()
            return int(row["source_id"])

    def import_external_stores(
        self, user_id: int, source_name: str, base_url: str, rows: list[dict[str, Any]]
    ) -> tuple[int, int]:
        """Вставляет магазины внешнего источника. Уже известные (тот же external_id) пропускаются.

        Возвращает (добавлено, пропущено). Один вызов — одна запись аудита (на город).
        """
        source_id = self.ensure_external_source(source_name, base_url)
        inserted = 0
        with self.database.transaction() as connection:
            for row in rows:
                result = connection.execute(
                    """
                    INSERT INTO store
                        (district_id, source_id, name, address, latitude, longitude, external_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (source_id, external_id) DO NOTHING
                    RETURNING store_id
                    """,
                    (
                        row["district_id"], source_id, row["name"], row["address"],
                        row["latitude"], row["longitude"], row["external_id"],
                    ),
                ).fetchone()
                if result is not None:
                    inserted += 1
            skipped = len(rows) - inserted
            _write_audit(
                connection, user_id, "store", None, "insert",
                new_data={"source": source_name, "added": inserted, "skipped": skipped},
            )
        return inserted, skipped

    def import_manual_stores(
        self, user_id: int, source_name: str, rows: list[dict[str, Any]]
    ) -> tuple[int, int]:
        """Добавляет магазины из CSV. Дубликаты (район, название, адрес без учёта регистра) пропускаются."""
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO data_source (name, source_type, base_url)
                VALUES (%s, 'manual', NULL)
                ON CONFLICT (name) DO NOTHING
                """,
                (source_name,),
            )
            source = connection.execute(
                "SELECT source_id FROM data_source WHERE name = %s", (source_name,)
            ).fetchone()
            inserted = 0
            for row in rows:
                result = connection.execute(
                    """
                    INSERT INTO store (district_id, source_id, name, address, latitude, longitude)
                    SELECT %s, %s, %s, %s, %s, %s
                    WHERE NOT EXISTS (
                        SELECT 1 FROM store
                        WHERE district_id = %s AND lower(name) = lower(%s) AND lower(address) = lower(%s)
                    )
                    RETURNING store_id
                    """,
                    (
                        row["district_id"], source["source_id"], row["name"], row["address"],
                        row["latitude"], row["longitude"],
                        row["district_id"], row["name"], row["address"],
                    ),
                ).fetchone()
                if result is not None:
                    inserted += 1
            skipped = len(rows) - inserted
            _write_audit(
                connection, user_id, "store", None, "insert",
                new_data={"source": source_name, "added": inserted, "skipped": skipped, "file": "csv"},
            )
        return inserted, skipped

    def import_products(self, user_id: int, rows: list[dict[str, Any]]) -> tuple[int, int]:
        """Добавляет товары. Пара «название + единица» (или код Росстата) уже есть — строка пропускается."""
        inserted = 0
        with self.database.transaction() as connection:
            for row in rows:
                result = connection.execute(
                    """
                    INSERT INTO product (name, category, unit, rosstat_code)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    RETURNING product_id
                    """,
                    (row["name"], row["category"], row["unit"], row["rosstat_code"]),
                ).fetchone()
                if result is not None:
                    inserted += 1
            skipped = len(rows) - inserted
            _write_audit(
                connection, user_id, "product", None, "insert",
                new_data={"added": inserted, "skipped": skipped, "file": "csv"},
            )
        return inserted, skipped

    def set_user_role(self, actor_id: int, target_id: int, role_name: str) -> None:
        """Заменяет единственную роль пользователя. Последнего администратора понизить нельзя."""
        allowed = ("administrator", "operator", "analyst", "viewer")
        if role_name not in allowed:
            raise ValueError("Неизвестная роль.")
        with self.database.transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM user_account WHERE user_id = %s FOR UPDATE", (target_id,)
            ).fetchone() is None:
                raise ValueError("Пользователь не найден.")
            old_roles = [
                row["name"]
                for row in connection.execute(
                    """
                    SELECT role.name
                    FROM user_role AS assignment
                    JOIN role ON role.role_id = assignment.role_id
                    WHERE assignment.user_id = %s
                    """,
                    (target_id,),
                ).fetchall()
            ]
            if "administrator" in old_roles and role_name != "administrator":
                remaining = connection.execute(
                    """
                    SELECT count(*) AS count
                    FROM user_account AS account
                    JOIN user_role AS assignment ON assignment.user_id = account.user_id
                    JOIN role ON role.role_id = assignment.role_id
                    WHERE account.is_active AND role.name = 'administrator'
                      AND account.user_id <> %s
                    """,
                    (target_id,),
                ).fetchone()["count"]
                if remaining == 0:
                    raise ValueError("Нельзя понизить последнего активного администратора.")
            connection.execute("DELETE FROM user_role WHERE user_id = %s", (target_id,))
            connection.execute(
                """
                INSERT INTO user_role (user_id, role_id)
                SELECT %s, role_id FROM role WHERE name = %s
                """,
                (target_id, role_name),
            )
            _write_audit(
                connection, actor_id, "user_role", target_id, "update",
                {"roles": old_roles}, {"roles": [role_name]},
            )

    def get_api_cache(
        self, source_id: int, request_key: str
    ) -> dict[str, Any] | None:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT response_body, received_at
                FROM api_cache
                WHERE source_id = %s
                  AND request_key = %s
                  AND status = 'success'
                  AND expires_at > CURRENT_TIMESTAMP
                ORDER BY received_at DESC
                LIMIT 1
                """,
                (source_id, request_key),
            ).fetchone()

    def store_api_cache(
        self,
        source_id: int,
        request_key: str,
        response_body: dict[str, Any],
        ttl_seconds: int,
    ) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                """
                DELETE FROM api_cache
                WHERE source_id = %s AND request_key = %s
                """,
                (source_id, request_key),
            )
            connection.execute(
                """
                INSERT INTO api_cache
                    (source_id, request_key, response_body, received_at,
                     expires_at, status)
                VALUES (
                    %s, %s, %s, CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP + make_interval(secs => %s), 'success'
                )
                """,
                (source_id, request_key, Jsonb(response_body), ttl_seconds),
            )

    def list_prices(
        self,
        search: str = "",
        product_id: int | None = None,
        district_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 500,
        published_only: bool = False,
    ) -> list[dict[str, Any]]:
        conditions, parameters = _price_conditions(
            search, product_id, district_id, date_from, date_to, published_only
        )
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        parameters.append(limit)
        query = f"""
            SELECT {PRICE_SELECT}
            {PRICE_FROM}
            {where}
            ORDER BY observation.observed_at DESC, observation.price_id DESC
            LIMIT %s
        """
        with self.database.transaction() as connection:
            return connection.execute(query, parameters).fetchall()

    def export_snapshot(
        self,
        filters: dict[str, Any],
        related: bool = False,
        progress: Any = None,
        max_rows: int = 100_000,
        batch_size: int = 2000,
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]] | None]:
        """Наблюдения по фильтру и (по желанию) связанные сущности — в одном снимке REPEATABLE READ (пункт 2.5).

        Строки читаются пакетами по price_id; progress(done, total) вызывается после каждого пакета.
        """
        filters = {**filters, "published_only": True}  # выгрузка — только опубликованные районы
        conditions, parameters = _price_conditions(**filters)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self.database.transaction(isolation="repeatable read") as connection:
            total = connection.execute(
                f"SELECT count(*) AS n {PRICE_FROM} {where}", parameters
            ).fetchone()["n"]
            if total > max_rows:
                raise ValueError(f"Выгрузка ограничена {max_rows} строками. Сейчас по фильтру: {total}. Сузьте период.")
            rows: list[dict[str, Any]] = []
            last_id: int | None = None
            while True:
                batch_conditions = conditions + (["observation.price_id < %s"] if last_id else [])
                batch_where = f"WHERE {' AND '.join(batch_conditions)}" if batch_conditions else ""
                batch_parameters = parameters + ([last_id] if last_id else []) + [batch_size]
                batch = connection.execute(
                    f"""SELECT {PRICE_SELECT} {PRICE_FROM} {batch_where}
                        ORDER BY observation.price_id DESC LIMIT %s""",
                    batch_parameters,
                ).fetchall()
                if not batch:
                    break
                rows.extend(batch)
                last_id = batch[-1]["price_id"]
                if progress is not None:
                    progress(len(rows), total)
            if not related:
                return rows, None
            return rows, self._related_tables(connection, rows)

    @staticmethod
    def _related_tables(connection, rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        def ids(key: str) -> list[int]:
            return sorted({row[key] for row in rows if row.get(key) is not None})

        product_ids, store_ids, source_ids, period_ids = ids("product_id"), ids("store_id"), ids("source_id"), ids("period_id")
        if store_ids:
            store_rows = connection.execute(
                """SELECT store_id, name, address, district_id, source_id, latitude, longitude, is_active
                   FROM store WHERE store_id = ANY(%s) ORDER BY store_id""",
                (store_ids,),
            ).fetchall()
            district_ids = sorted({r["district_id"] for r in store_rows})
        else:
            store_rows, district_ids = [], []

        def fetch(sql: str, values: list[int]) -> list[dict[str, Any]]:
            if not values:
                return []
            return connection.execute(sql, (values,)).fetchall()

        return {
            "products": fetch("""SELECT product_id, name, category, unit, rosstat_code, is_active
                                 FROM product WHERE product_id = ANY(%s) ORDER BY product_id""", product_ids),
            "stores": store_rows,
            "districts": fetch("""SELECT district_id, name, district_type
                                  FROM district WHERE district_id = ANY(%s) ORDER BY district_id""", district_ids),
            "periods": fetch("""SELECT period_id, label, period_type, date_from, date_to
                                FROM period WHERE period_id = ANY(%s) ORDER BY period_id""", period_ids),
            "sources": fetch("""SELECT source_id, name, source_type
                                FROM data_source WHERE source_id = ANY(%s) ORDER BY source_id""", source_ids),
        }

    def create_export_job(self, user_id: int, file_format: str, parameters: dict[str, Any]) -> int:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO export_job (user_id, file_format, parameters)
                VALUES (%s, %s::export_format, %s)
                RETURNING job_id
                """,
                (user_id, file_format, Jsonb(parameters)),
            ).fetchone()
            return row["job_id"]

    _JOB_FIELDS = {"status", "progress", "file_path", "file_name", "row_count", "error_message", "finished_at"}

    def update_export_job(self, job_id: int, **fields: Any) -> None:
        unknown = set(fields) - self._JOB_FIELDS
        if unknown:
            raise ValueError("Неизвестные поля задания: " + ", ".join(sorted(unknown)))
        assignments = []
        values: list[Any] = []
        for name, value in fields.items():
            cast = "::job_status" if name == "status" else ""
            assignments.append(f"{name} = %s{cast}")
            values.append(value)
        if not assignments:
            return
        values.append(job_id)
        with self.database.transaction() as connection:
            connection.execute(
                f"UPDATE export_job SET {', '.join(assignments)} WHERE job_id = %s", values
            )

    def export_job(self, job_id: int, user_id: int) -> dict[str, Any] | None:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT job_id, file_format::text AS file_format, status::text AS status, progress,
                       file_path, file_name, row_count, error_message, created_at, finished_at
                FROM export_job
                WHERE job_id = %s AND user_id = %s
                """,
                (job_id, user_id),
            ).fetchone()

    def export_jobs(self, user_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT job_id, file_format::text AS file_format, status::text AS status, progress,
                       file_name, row_count, error_message, created_at, finished_at
                FROM export_job
                WHERE user_id = %s
                ORDER BY created_at DESC, job_id DESC
                LIMIT %s
                """,
                (user_id, limit),
            ).fetchall()

    def price(self, price_id: int) -> dict[str, Any] | None:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT price_id, product_id, store_id, period_id, source_id,
                       price_value, is_promotional, observed_at
                FROM price_observation
                WHERE price_id = %s
                """,
                (price_id,),
            ).fetchone()

    def save_price(
        self,
        user_id: int,
        values: dict[str, Any],
        price_id: int | None = None,
    ) -> int:
        with self.database.transaction() as connection:
            _check_price_duplicate(connection, values, price_id)
            if price_id is None:
                row = connection.execute(
                    """
                    INSERT INTO price_observation
                        (product_id, store_id, period_id, source_id,
                         price_value, currency, is_promotional, observed_at)
                    VALUES (%s, %s, %s, %s, %s, 'RUB', %s, %s)
                    RETURNING price_id
                    """,
                    (
                        values["product_id"],
                        values["store_id"],
                        values["period_id"],
                        values["source_id"],
                        values["price_value"],
                        values["is_promotional"],
                        values["observed_at"],
                    ),
                ).fetchone()
                new_id = row["price_id"]
                _write_audit(
                    connection,
                    user_id,
                    "price_observation",
                    new_id,
                    "insert",
                    new_data=values,
                )
                return new_id

            old = connection.execute(
                """
                SELECT product_id, store_id, period_id, source_id, price_value,
                       is_promotional, observed_at
                FROM price_observation WHERE price_id = %s
                FOR UPDATE
                """,
                (price_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Ценовое наблюдение уже удалено.")

            connection.execute(
                """
                UPDATE price_observation
                SET product_id = %s, store_id = %s, period_id = %s,
                    source_id = %s, price_value = %s,
                    is_promotional = %s, observed_at = %s
                WHERE price_id = %s
                """,
                (
                    values["product_id"],
                    values["store_id"],
                    values["period_id"],
                    values["source_id"],
                    values["price_value"],
                    values["is_promotional"],
                    values["observed_at"],
                    price_id,
                ),
            )
            _write_audit(
                connection,
                user_id,
                "price_observation",
                price_id,
                "update",
                old_data=dict(old),
                new_data=values,
            )
            return price_id

    def delete_price(self, user_id: int, price_id: int) -> None:
        with self.database.transaction() as connection:
            old = connection.execute(
                """
                SELECT product_id, store_id, period_id, source_id, price_value,
                       is_promotional, observed_at
                FROM price_observation WHERE price_id = %s
                FOR UPDATE
                """,
                (price_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Ценовое наблюдение уже удалено.")
            connection.execute(
                "DELETE FROM price_observation WHERE price_id = %s", (price_id,)
            )
            _write_audit(
                connection,
                user_id,
                "price_observation",
                price_id,
                "delete",
                old_data=dict(old),
            )

    def comparisons(
        self,
        product_id: int | None,
        district_id: int | None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict[str, Any]]:
        """Минимум, максимум и среднее по магазинам за диапазон дат наблюдений (включительно)."""
        filters: list[str] = []
        parameters: list[Any] = []
        if date_from:
            filters.append("observation.observed_at::date >= %s")
            parameters.append(date_from)
        if date_to:
            filters.append("observation.observed_at::date <= %s")
            parameters.append(date_to)
        if product_id:
            filters.append("observation.product_id = %s")
            parameters.append(product_id)
        if district_id:
            filters.append("store.district_id = %s")
            parameters.append(district_id)
        where = f"WHERE {' AND '.join(filters)}" if filters else ""
        query = f"""
            SELECT
                product.product_id,
                product.name AS product_name,
                store.store_id,
                store.name AS store_name,
                district.name AS district_name,
                MIN(observation.price_value) AS min_price,
                MAX(observation.price_value) AS max_price,
                AVG(observation.price_value) AS avg_price,
                COUNT(*) AS observation_count
            FROM price_observation AS observation
            JOIN product ON product.product_id = observation.product_id
            JOIN store ON store.store_id = observation.store_id
            JOIN district ON district.district_id = store.district_id
            {where}
            GROUP BY product.product_id, product.name, store.store_id,
                     store.name, district.name
            ORDER BY avg_price ASC, product.name, store.name
        """
        with self.database.transaction() as connection:
            return connection.execute(query, parameters).fetchall()

    def save_report(
        self,
        user_id: int,
        period_id: int | None,
        name: str,
        product_id: int | None,
        district_id: int | None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> int:
        parameters = {
            "district_id": district_id,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
        }
        with self.database.transaction() as connection:
            if period_id is None:
                period_id = self._period_for_range(connection, date_to)
            row = connection.execute(
                """
                INSERT INTO report
                    (user_id, period_id, name, report_type, parameters)
                VALUES (%s, %s, %s, 'comparison', %s)
                RETURNING report_id
                """,
                (user_id, period_id, name, Jsonb(parameters)),
            ).fetchone()
            if product_id:
                connection.execute(
                    "INSERT INTO report_product (report_id, product_id) VALUES (%s, %s)",
                    (row["report_id"], product_id),
                )
            _write_audit(
                connection,
                user_id,
                "report",
                row["report_id"],
                "insert",
                new_data={
                    "name": name,
                    "period_id": period_id,
                    **parameters,
                },
            )
        return row["report_id"]

    def period_for_date(self, day: date) -> int:
        """Период справочника, который покрывает дату (самый короткий). Нет такого — создаётся месяц."""
        covering = """
            SELECT period_id FROM period
            WHERE date_from <= %s AND date_to >= %s
            ORDER BY (date_to - date_from), period_id
            LIMIT 1
        """
        with self.database.transaction() as connection:
            row = connection.execute(covering, (day, day)).fetchone()
            if row is None:
                last_day = calendar.monthrange(day.year, day.month)[1]
                connection.execute(
                    """
                    INSERT INTO period (period_type, date_from, date_to, label)
                    VALUES ('month', %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (day.replace(day=1), day.replace(day=last_day),
                     f"{MONTH_NAMES[day.month - 1]} {day.year}"),
                )
                row = connection.execute(covering, (day, day)).fetchone()
            return row["period_id"]

    @staticmethod
    def _period_for_range(connection: psycopg.Connection, date_to: date | None) -> int:
        """Период из справочника, который покрывает конец диапазона (самый короткий). Иначе — последний."""
        if date_to is not None:
            row = connection.execute(
                """
                SELECT period_id FROM period
                WHERE date_from <= %s AND date_to >= %s
                ORDER BY (date_to - date_from), period_id
                LIMIT 1
                """,
                (date_to, date_to),
            ).fetchone()
            if row is not None:
                return row["period_id"]
        row = connection.execute(
            "SELECT period_id FROM period ORDER BY date_from DESC, period_id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise ValueError("В справочнике нет ни одного периода.")
        return row["period_id"]

    def reports(self, user_id: int) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT report.report_id, report.name, report.report_type,
                       report.created_at, report.period_id,
                       (SELECT min(link.product_id) FROM report_product AS link
                        WHERE link.report_id = report.report_id) AS product_id,
                       (report.parameters->>'district_id')::bigint AS district_id,
                       period.label AS period_label,
                       report.parameters->>'date_from' AS date_from,
                       report.parameters->>'date_to' AS date_to
                FROM report
                JOIN period ON period.period_id = report.period_id
                WHERE report.user_id = %s
                ORDER BY report.created_at DESC
                LIMIT 100
                """,
                (user_id,),
            ).fetchall()

    def recent_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT audit.audit_id, audit.created_at, account.login,
                       audit.entity_name, audit.entity_id, audit.action_type,
                       audit.old_data, audit.new_data
                FROM audit_log AS audit
                LEFT JOIN user_account AS account
                    ON account.user_id = audit.user_id
                ORDER BY audit.created_at DESC, audit.audit_id DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()

    def users(self) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT account.user_id, account.login, account.full_name,
                       account.is_active, account.created_at,
                       COALESCE(
                           string_agg(role.name, ', ' ORDER BY role.name),
                           ''
                       ) AS roles
                FROM user_account AS account
                LEFT JOIN user_role AS assignment
                    ON assignment.user_id = account.user_id
                LEFT JOIN role
                    ON role.role_id = assignment.role_id
                GROUP BY account.user_id
                ORDER BY account.created_at DESC
                """
            ).fetchall()

    def set_user_active(
        self, actor_id: int, target_id: int, active: bool
    ) -> None:
        if actor_id == target_id and not active:
            raise ValueError("Нельзя заблокировать собственную учётную запись.")
        with self.database.transaction() as connection:
            old = connection.execute(
                """
                SELECT login, is_active
                FROM user_account
                WHERE user_id = %s
                FOR UPDATE
                """,
                (target_id,),
            ).fetchone()
            if old is None:
                raise ValueError("Пользователь не найден.")
            roles = connection.execute(
                """
                SELECT role.name
                FROM user_role AS assignment
                JOIN role ON role.role_id = assignment.role_id
                WHERE assignment.user_id = %s
                """,
                (target_id,),
            ).fetchall()
            if not active and any(row["name"] == "administrator" for row in roles):
                admin_count = connection.execute(
                    """
                    SELECT count(*)
                    FROM user_account AS account
                    JOIN user_role AS assignment
                        ON assignment.user_id = account.user_id
                    JOIN role ON role.role_id = assignment.role_id
                    WHERE account.is_active AND role.name = 'administrator'
                      AND account.user_id <> %s
                    """,
                    (target_id,),
                ).fetchone()["count"]
                if admin_count == 0:
                    raise ValueError(
                        "Нельзя заблокировать последнего активного администратора."
                    )
            connection.execute(
                "UPDATE user_account SET is_active = %s WHERE user_id = %s",
                (active, target_id),
            )
            _write_audit(
                connection,
                actor_id,
                "user_account",
                target_id,
                "update",
                {"is_active": old["is_active"]},
                {"is_active": active},
            )

    def _validate_price_rows(
        self,
        connection: psycopg.Connection,
        parsed: CsvParseResult,
    ) -> tuple[list[PriceCsvRow], list[str]]:
        """Проверка ссылок и повторов без записи в БД. Общая для импорта и предпросмотра."""
        product_ids = {
            row["product_id"]
            for row in connection.execute("SELECT product_id FROM product WHERE is_active").fetchall()
        }
        store_ids = {
            row["store_id"]
            for row in connection.execute("SELECT store_id FROM store WHERE is_active").fetchall()
        }
        period_ids = {
            row["period_id"] for row in connection.execute("SELECT period_id FROM period").fetchall()
        }
        source_ids = {
            row["source_id"]
            for row in connection.execute("SELECT source_id FROM data_source WHERE is_active").fetchall()
        }
        valid: list[PriceCsvRow] = []
        errors = list(parsed.errors)
        seen: set[tuple[Any, ...]] = set()
        for item in parsed.rows:
            row_key = (item.product_id, item.store_id, item.period_id, item.source_id, item.observed_at)
            if item.product_id not in product_ids:
                errors.append(f"Строка {item.line_number}: товар {item.product_id} не найден или отключён.")
                continue
            if item.store_id not in store_ids:
                errors.append(f"Строка {item.line_number}: магазин {item.store_id} не найден или отключён.")
                continue
            if item.period_id not in period_ids:
                errors.append(f"Строка {item.line_number}: период {item.period_id} не найден.")
                continue
            if item.source_id not in source_ids:
                errors.append(f"Строка {item.line_number}: источник {item.source_id} не найден или отключён.")
                continue
            if row_key in seen:
                errors.append(f"Строка {item.line_number}: повтор ценового наблюдения в файле.")
                continue
            seen.add(row_key)
            valid.append(item)
        return valid, errors

    def list_import_mappings(self, user_id: int) -> list[dict[str, Any]]:
        with self.database.transaction() as connection:
            return connection.execute(
                """
                SELECT import_mapping_id, name, delimiter, mapping, created_at
                FROM import_mapping
                WHERE user_id = %s
                ORDER BY name
                """,
                (user_id,),
            ).fetchall()

    def save_import_mapping(self, user_id: int, name: str, delimiter: str, mapping: dict[str, str]) -> int:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                INSERT INTO import_mapping (user_id, name, delimiter, mapping)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (user_id, name)
                DO UPDATE SET delimiter = EXCLUDED.delimiter, mapping = EXCLUDED.mapping
                RETURNING import_mapping_id
                """,
                (user_id, name, delimiter, Jsonb(mapping)),
            ).fetchone()
            return int(row["import_mapping_id"])

    def delete_import_mapping(self, user_id: int, mapping_id: int) -> bool:
        with self.database.transaction() as connection:
            row = connection.execute(
                "DELETE FROM import_mapping WHERE user_id = %s AND import_mapping_id = %s RETURNING 1",
                (user_id, mapping_id),
            ).fetchone()
            return row is not None

    def preview_price_csv(
        self,
        file_path: str | Path,
        mapping: dict[str, str] | None,
        delimiter: str | None,
        limit: int = 20,
        encoding: str = "auto",
    ) -> dict[str, Any]:
        """Предпросмотр импорта без записи: колонки, первые строки, ошибки. Пункт 1.5 и 3.8 SRS."""
        lines = read_csv_text(file_path, encoding).splitlines()
        header_line = lines[0] if lines else ""
        separator = delimiter or (";" if header_line.count(";") >= header_line.count(",") else ",")
        columns = [name.strip() for name in header_line.split(separator)]
        parsed = parse_price_csv(file_path, mapping=mapping, delimiter=separator, encoding=encoding)
        with self.database.transaction() as connection:
            valid, errors = self._validate_price_rows(connection, parsed)
        return {
            "columns": columns,
            "total_rows": parsed.total_rows,
            "valid_rows": len(valid),
            "error_count": len(errors),
            "errors": list(errors[:200]),
            "rows": [
                {
                    "line": item.line_number,
                    "product_id": item.product_id,
                    "store_id": item.store_id,
                    "period_id": item.period_id,
                    "source_id": item.source_id,
                    "price_value": str(item.price_value),
                    "observed_at": item.observed_at.isoformat(),
                    "is_promotional": item.is_promotional,
                }
                for item in valid[:limit]
            ],
        }

    def import_prices(
        self,
        user_id: int,
        import_source_id: int,
        file_path: str | Path,
        mapping: dict[str, str] | None = None,
        delimiter: str | None = None,
        strict: bool = False,
        encoding: str = "auto",
    ) -> tuple[int, int, int, tuple[str, ...]]:
        """Импорт наблюдений в транзакции SERIALIZABLE (пункт 2.5 SRS).

        При конфликте сериализации (параллельный импорт тех же строк) импорт повторяется целиком,
        до SERIALIZATION_RETRIES попыток: частичной записи не бывает.
        strict=False (по умолчанию): корректные строки сохраняются, ошибочные пропускаются.
        strict=True («всё или ничего»): если есть хоть одна ошибка, ничего не сохраняется,
        пакет получает статус rolled_back и отчёт об ошибках. Любая ошибка записи откатывает всё.
        """
        last_error: Exception | None = None
        for _attempt in range(SERIALIZATION_RETRIES):
            try:
                return self._import_prices_once(user_id, import_source_id, file_path, mapping, delimiter, strict,
                                                encoding)
            except psycopg.errors.SerializationFailure as error:
                last_error = error
        raise RuntimeError(
            "Импорт не выполнен: данные одновременно изменялись другим процессом. Повторите импорт."
        ) from last_error

    def _import_prices_once(
        self,
        user_id: int,
        import_source_id: int,
        file_path: str | Path,
        mapping: dict[str, str] | None = None,
        delimiter: str | None = None,
        strict: bool = False,
        encoding: str = "auto",
    ) -> tuple[int, int, int, tuple[str, ...]]:
        parsed: CsvParseResult = parse_price_csv(file_path, mapping=mapping, delimiter=delimiter, encoding=encoding)
        if parsed.total_rows == 0 and parsed.errors:
            # Ошибка структуры (нет колонок, неверный разделитель, сопоставление): ничего не начинаем.
            raise ValueError(" ".join(parsed.errors))
        file_name = Path(file_path).name
        inserted_count = 0

        with self.database.transaction(isolation="serializable") as connection:
            batch = connection.execute(
                """
                INSERT INTO import_batch
                    (user_id, source_id, file_name, file_type, status,
                     rows_total, rows_loaded, rows_failed, started_at)
                VALUES (%s, %s, %s, 'csv', 'started', %s, 0, 0, CURRENT_TIMESTAMP)
                RETURNING import_batch_id
                """,
                (user_id, import_source_id, file_name, parsed.total_rows),
            ).fetchone()
            batch_id = batch["import_batch_id"]
            valid, errors = self._validate_price_rows(connection, parsed)

            if strict and errors:
                failed_rows = min(len(errors), parsed.total_rows)
                connection.execute(
                    """
                    UPDATE import_batch
                    SET status = 'rolled_back', rows_loaded = 0, rows_failed = %s,
                        finished_at = CURRENT_TIMESTAMP
                    WHERE import_batch_id = %s
                    """,
                    (failed_rows, batch_id),
                )
                _write_audit(
                    connection,
                    user_id,
                    "import_batch",
                    batch_id,
                    "insert",
                    new_data={
                        "file_name": file_name,
                        "status": "rolled_back",
                        "rows_total": parsed.total_rows,
                        "rows_loaded": 0,
                        "rows_failed": len(errors),
                    },
                )
                return batch_id, 0, len(errors), tuple(errors)

            for item in valid:
                if strict:
                    # В режиме «всё или ничего» ошибка записи прерывает весь импорт (откат транзакции).
                    inserted = connection.execute(
                        """
                        INSERT INTO price_observation
                            (product_id, store_id, period_id, source_id,
                             import_batch_id, price_value, currency,
                             is_promotional, observed_at)
                        VALUES (%s, %s, %s, %s, %s, %s, 'RUB', %s, %s)
                        RETURNING price_id
                        """,
                        (item.product_id, item.store_id, item.period_id, item.source_id, batch_id,
                         item.price_value, item.is_promotional, item.observed_at),
                    ).fetchone()
                    self._audit_price_insert(connection, user_id, inserted["price_id"], item, batch_id)
                    inserted_count += 1
                    continue
                try:
                    with connection.transaction():
                        inserted = connection.execute(
                            """
                            INSERT INTO price_observation
                                (product_id, store_id, period_id, source_id,
                                 import_batch_id, price_value, currency,
                                 is_promotional, observed_at)
                            VALUES (%s, %s, %s, %s, %s, %s, 'RUB', %s, %s)
                            RETURNING price_id
                            """,
                            (item.product_id, item.store_id, item.period_id, item.source_id, batch_id,
                             item.price_value, item.is_promotional, item.observed_at),
                        ).fetchone()
                        self._audit_price_insert(connection, user_id, inserted["price_id"], item, batch_id)
                    inserted_count += 1
                except psycopg.Error as error:
                    # Ограничения и триггеры БД (2.8): текст причины берём из БД, строка уходит в отчёт.
                    reason = error.diag.message_primary or error.__class__.__name__
                    errors.append(f"Строка {item.line_number}: запись не прошла проверку БД ({reason}).")

            status = (
                "completed"
                if not errors
                else "completed_with_errors"
                if inserted_count
                else "failed"
            )
            failed_rows = min(len(errors), parsed.total_rows)
            connection.execute(
                """
                UPDATE import_batch
                SET status = %s, rows_loaded = %s, rows_failed = %s,
                    finished_at = CURRENT_TIMESTAMP
                WHERE import_batch_id = %s
                """,
                (status, inserted_count, failed_rows, batch_id),
            )
            _write_audit(
                connection,
                user_id,
                "import_batch",
                batch_id,
                "insert",
                new_data={
                    "file_name": file_name,
                    "status": status,
                    "rows_total": parsed.total_rows,
                    "rows_loaded": inserted_count,
                    "rows_failed": len(errors),
                },
            )

        return batch_id, inserted_count, len(errors), tuple(errors)

    @staticmethod
    def _audit_price_insert(connection, user_id, price_id, item, batch_id) -> None:
        _write_audit(
            connection,
            user_id,
            "price_observation",
            price_id,
            "insert",
            new_data={
                "product_id": item.product_id,
                "store_id": item.store_id,
                "period_id": item.period_id,
                "source_id": item.source_id,
                "price_value": str(item.price_value),
                "is_promotional": item.is_promotional,
                "observed_at": item.observed_at.isoformat(),
                "import_batch_id": batch_id,
            },
        )

    def export_prices_format(
        self,
        file_path: str | Path,
        fmt: str,
        columns: tuple[str, ...],
        delimiter: str = ";",
        **filters: Any,
    ) -> int:
        """Выгрузка наблюдений в CSV, JSON или XLSX с выбранными колонками (пункт 1.6 SRS)."""
        from .export_formats import write_export

        rows = self.list_prices(**filters, published_only=True)
        return write_export(file_path, fmt, columns, rows, delimiter=delimiter)

    def export_prices(self, file_path: str | Path, **filters: Any) -> int:
        import csv

        rows = self.list_prices(**filters, published_only=True)
        columns = (
            "price_id",
            "product_id",
            "store_id",
            "period_id",
            "source_id",
            "price_value",
            "observed_at",
            "is_promotional",
        )
        with Path(file_path).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns, delimiter=";")
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {
                        key: row[key].isoformat()
                        if hasattr(row[key], "isoformat")
                        else str(row[key])
                        if row[key] is not None
                        else ""
                        for key in columns
                    }
                )
        return len(rows)