from __future__ import annotations

import uuid
import os
import csv
import io

import base64
import logging
import shutil
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import psycopg
import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .api_security import issue_access_token, read_access_token
from .auth import AuthService, User
from .app_log import LEVELS, configure_logging, mask_login, read_entries
from .config import (
    api_log_dir,
    api_log_level,
    api_host,
    api_port,
    api_token_secret,
    database_url,
    dadata_api_key,
    api_ssl_files,
)
from .database import Database
from .geo_import import GeoImportError, import_geoapify_stores
from .external_api import (
    DADATA_URL,
    DaDataAddressService,
    StoreSearchError,
    search_combined,
)
from .repository import PRODUCT_UNITS, Repository
from .service_settings import ServiceConfig, load_all, probe, public_view, save as save_service
from .user_security import UserSecurity

logger = logging.getLogger("komi_prices.api")
MAX_CSV_BYTES = 10_000_000
API_PREFIX = "/api/v1"


class LoginPayload(BaseModel):
    login: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=8)


class TotpCodePayload(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class RegistrationPayload(LoginPayload):
    login: str = Field(min_length=3, max_length=60)
    password: str = Field(min_length=8, max_length=256)
    full_name: str = Field(min_length=1, max_length=150)


class RpcPayload(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)


class _AuthAttemptLimiter:
    def __init__(self, max_attempts: int = 8, interval_seconds: int = 900):
        self.max_attempts = max_attempts
        self.interval_seconds = interval_seconds
        self.events: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            events = [
                item
                for item in self.events.get(key, [])
                if now - item < self.interval_seconds
            ]
            self.events[key] = events
            return len(events) < self.max_attempts

    def record_failure(self, key: str) -> None:
        with self.lock:
            self.events.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self.lock:
            self.events.pop(key, None)


def _safe_log_text(value: str) -> str:
    """Убирает переводы строк из пользовательского ввода, чтобы нельзя было подделать запись журнала."""
    return value.replace("\r", " ").replace("\n", " ")[:60]


def _serialize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _user_payload(user: User, repository: Repository | None = None) -> dict[str, Any]:
    """Данные пользователя для клиента. Права (SRS 1.2) клиент получает списком ключей из таблицы role_permission."""
    return {
        "user_id": user.user_id,
        "login": user.login,
        "full_name": user.full_name,
        "roles": sorted(user.roles),
        "permissions": repository.permissions_for(sorted(user.roles)) if repository else [],
    }


def _require_permission(repository: Repository, user: User, permission: str) -> None:
    """Проверка права по таблице role_permission (SRS 1.2): право должно быть у одной из ролей пользователя."""
    if not repository.has_permission(sorted(user.roles), permission):
        raise HTTPException(status_code=403, detail="У вашей учётной записи недостаточно прав.")


def _require_roles(user: User, *allowed: str) -> None:
    if not user.roles.intersection(allowed):
        raise HTTPException(
            status_code=403,
            detail="У вашей учётной записи недостаточно прав для этой операции.",
        )


def _optional_coordinate(value: Any, minimum: float, maximum: float) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Координаты должны быть числами.") from None
    if not minimum <= number <= maximum:
        raise HTTPException(status_code=422, detail="Координаты вне допустимого диапазона.")
    return number


def _fill_missing_coordinates(values: dict[str, Any], dadata: "ServiceConfig | None" = None) -> None:
    """Если координаты не указаны, определяет их по адресу через DaData (ключ только на сервере).

    Координаты, введённые пользователем, не меняются. Если DaData недоступен, магазин
    сохраняется без координат, а причина пишется в журнал сервера.
    """
    values["latitude"] = _optional_coordinate(values.get("latitude"), -90, 90)
    values["longitude"] = _optional_coordinate(values.get("longitude"), -180, 180)
    if values["latitude"] is not None and values["longitude"] is not None:
        return
    key = dadata.api_key if dadata else dadata_api_key()
    if not key or (dadata is not None and not dadata.enabled):
        return
    try:
        located = DaDataAddressService(
            key, dadata.base_url if dadata else DADATA_URL,
            timeout=dadata.timeout if dadata else 10, retries=dadata.retries if dadata else 0,
        ).locate(values["address"])
    except StoreSearchError as error:
        logger.warning("DaData: %s", error)
        return
    if located is not None:
        values["latitude"], values["longitude"] = located


def _client_ip(request: Request) -> str:
    """IP клиента. За обратным прокси на этом же компьютере берём X-Forwarded-For (как в ограничении попыток входа)."""
    host = request.client.host if request.client else "unknown"
    if host in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded.strip():
            host = forwarded.split(",", 1)[0].strip()[:64]
    return host


def _as_id(args: dict[str, Any], name: str, optional: bool = False) -> int | None:
    value = args.get(name)
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"Поле {name} должно быть ID.")
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"Поле {name} должно быть ID.") from None
    if result < 1:
        raise HTTPException(status_code=422, detail=f"Поле {name} должно быть положительным.")
    return result


def _as_date(args: dict[str, Any], name: str) -> date | None:
    value = args.get(name)
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Поле {name} должно быть датой YYYY-MM-DD.") from None


def _as_datetime(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail=f"Поле {name} должно содержать дату и время.")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Поле {name} должно содержать дату и время.") from None


def _csv_text(rows: list[Any]) -> str:
    """Строки БД в CSV с разделителем «;» и BOM для Excel."""
    if not rows:
        return "\ufeff"
    columns = list(rows[0].keys())
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, delimiter=";")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                key: ""
                if row[key] is None
                else row[key].isoformat()
                if hasattr(row[key], "isoformat")
                else str(row[key])
                for key in columns
            }
        )
    return "\ufeff" + buffer.getvalue()


def _int_arg(args: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(args.get(name, default))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"Параметр {name} должен быть числом.") from None
    return max(low, min(high, value))


def _values(args: dict[str, Any]) -> dict[str, Any]:
    value = args.get("values")
    if not isinstance(value, dict):
        raise HTTPException(status_code=422, detail="Не переданы значения записи.")
    return dict(value)


def _dispatch_rpc(
    operation: str,
    args: dict[str, Any],
    user: User,
    repository: Repository,
) -> Any:
    if operation == "dashboard":
        return repository.dashboard()
    if operation == "dashboard_stats":
        return repository.dashboard_stats()
    if operation == "external_requests":
        _require_permission(repository, user, "logs.view")
        limit = _int_arg(args, "limit", 100, 1, 500)
        return {
            "summary": repository.external_request_summary(24),
            "entries": repository.external_request_log(limit),
        }
    if operation == "cache_overview":
        _require_permission(repository, user, "section.cache")
        limit = _int_arg(args, "limit", 200, 1, 1000)
        return {
            "overview": repository.cache_overview(),
            "entries": repository.cache_entries(limit),
        }
    if operation == "cache_invalidate":
        _require_permission(repository, user, "cache.manage")
        cache_id = args.get("cache_id")
        source_id = args.get("source_id")
        return {
            "deleted": repository.invalidate_cache(
                _int_arg(args, "cache_id", 0, 1, 2**62) if cache_id is not None else None,
                _int_arg(args, "source_id", 0, 1, 2**62) if source_id is not None else None,
            )
        }
    if operation == "cache_purge_expired":
        _require_permission(repository, user, "cache.manage")
        return {"deleted": repository.purge_expired_cache()}
    if operation == "products":
        return repository.products()
    if operation == "product_catalog":
        return repository.product_catalog()
    if operation == "save_product":
        _require_permission(repository, user, "catalog.edit")
        values = _values(args)
        for field in ("name", "category", "unit"):
            if not isinstance(values.get(field), str) or not values[field].strip():
                raise HTTPException(status_code=422, detail=f"Укажите поле {field}.")
        if values["unit"] not in PRODUCT_UNITS:
            raise HTTPException(status_code=422, detail="Единица измерения: «шт.», «кг», «л» или «упак.».")
        product_id = _as_id(args, "product_id", optional=True)
        return repository.save_product(user.user_id, values, product_id)
    if operation == "set_product_active":
        _require_permission(repository, user, "catalog.edit")
        active = args.get("active")
        if not isinstance(active, bool):
            raise HTTPException(status_code=422, detail="Поле active должно быть true или false.")
        return repository.set_product_active(
            user.user_id, _as_id(args, "product_id"), active
        )

    if operation == "districts":
        return repository.districts()
    if operation == "stores":
        return repository.stores()
    if operation == "store_catalog":
        return repository.store_catalog()
    if operation == "save_store":
        _require_permission(repository, user, "catalog.edit")
        values = _values(args)
        for field in ("name", "address"):
            if not isinstance(values.get(field), str) or not values[field].strip():
                raise HTTPException(status_code=422, detail=f"Укажите поле {field}.")
        values["district_id"] = int(values["district_id"])
        values["source_id"] = int(values["source_id"])
        _fill_missing_coordinates(values, load_all(repository.database)['dadata'])
        store_id = _as_id(args, "store_id", optional=True)
        return repository.save_store(user.user_id, values, store_id)
    if operation == "set_store_active":
        _require_permission(repository, user, "catalog.edit")
        active = args.get("active")
        if not isinstance(active, bool):
            raise HTTPException(status_code=422, detail="Поле active должно быть true или false.")
        return repository.set_store_active(
            user.user_id, _as_id(args, "store_id"), active
        )
    if operation == "update_store_coordinates":
        _require_permission(repository, user, "catalog.edit")
        try:
            latitude = float(args["latitude"])
            longitude = float(args["longitude"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Укажите корректные координаты.") from None
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise HTTPException(status_code=422, detail="Координаты выходят за допустимый диапазон.")
        return repository.update_store_coordinates(
            user.user_id, _as_id(args, "store_id"), latitude, longitude
        )
    if operation == "district_catalog":
        return repository.district_catalog()
    if operation == "save_district":
        _require_permission(repository, user, "catalog.edit")
        values = _values(args)
        for field in ("name", "district_type"):
            if not isinstance(values.get(field), str) or not values[field].strip():
                raise HTTPException(status_code=422, detail=f"Укажите поле {field}.")
        district_id = _as_id(args, "district_id", optional=True)
        return repository.save_district(user.user_id, values, district_id)

    if operation == "periods":
        return repository.periods()
    if operation == "sources":
        return repository.sources()
    if operation == "ensure_search_source":
        _require_permission(repository, user, "store_search.run")
        return repository.ensure_search_source()
    if operation == "import_geoapify_stores":
        _require_permission(repository, user, "store_search.run")
        try:
            cfg = load_all(repository.database)['geoapify']
            if not cfg.enabled:
                raise GeoImportError("Сервис Geoapify отключён в настройках внешних API.")
            return import_geoapify_stores(repository, cfg.api_key, user.user_id, cfg.timeout, cfg.retries)
        except GeoImportError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except StoreSearchError as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
    if operation == "search_stores":
        query = args.get("query")
        if not isinstance(query, str):
            raise HTTPException(status_code=422, detail="Укажите текст поиска.")
        try:
            cfgs = load_all(repository.database)
            nom, geo = cfgs['nominatim'], cfgs['geoapify']
            if not nom.enabled:
                raise StoreSearchError("Поиск магазинов отключён в настройках внешних API.")
            result = search_combined(
                repository,
                query,
                nominatim_url=nom.base_url,
                contact=nom.contact,
                geoapify_key=geo.api_key if geo.enabled else "",
                nominatim_timeout=nom.timeout,
                nominatim_retries=nom.retries,
                geoapify_timeout=geo.timeout,
                geoapify_retries=geo.retries,
            )
        except StoreSearchError as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        return {
            "stores": list(result.stores),
            "from_cache": result.from_cache,
            "received_at": result.received_at,
        }

    if operation == "list_prices":
        limit_value = args.get("limit", 500)
        try:
            limit = max(1, min(2000, int(limit_value)))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Некорректный лимит записей.") from None
        return repository.list_prices(
            search=str(args.get("search", ""))[:120],
            product_id=_as_id(args, "product_id", optional=True),
            district_id=_as_id(args, "district_id", optional=True),
            date_from=_as_date(args, "date_from"),
            date_to=_as_date(args, "date_to"),
            limit=limit,
        )
    if operation == "price":
        return repository.price(_as_id(args, "price_id"))
    if operation == "save_price":
        _require_permission(repository, user, "prices.edit")
        values = _values(args)
        if not isinstance(values.get("is_promotional"), bool):
            raise HTTPException(
                status_code=422,
                detail="Поле is_promotional должно быть true или false.",
            )
        try:
            values["product_id"] = int(values["product_id"])
            values["store_id"] = int(values["store_id"])
            values["source_id"] = int(values["source_id"])
            values["price_value"] = Decimal(str(values["price_value"]))
            values["observed_at"] = _as_datetime(values["observed_at"], "observed_at")
            if values.get("period_id") in (None, ""):
                values["period_id"] = repository.period_for_date(values["observed_at"].date())
            else:
                values["period_id"] = int(values["period_id"])
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise HTTPException(status_code=422, detail="Некорректные поля ценового наблюдения.") from None
        if not values["price_value"].is_finite() or values["price_value"] < 0:
            raise HTTPException(status_code=422, detail="Цена должна быть неотрицательным числом.")
        price_id = _as_id(args, "price_id", optional=True)
        return repository.save_price(user.user_id, values, price_id)
    if operation == "delete_price":
        _require_permission(repository, user, "prices.delete")
        return repository.delete_price(user.user_id, _as_id(args, "price_id"))
    if operation == "comparisons":
        date_from = _as_date(args, "date_from")
        date_to = _as_date(args, "date_to")
        if date_from and date_to and date_from > date_to:
            raise HTTPException(status_code=422, detail="Дата «От» позже даты «До».")
        return repository.comparisons(
            _as_id(args, "product_id", optional=True),
            _as_id(args, "district_id", optional=True),
            date_from,
            date_to,
        )
    if operation == "save_report":
        name = args.get("name")
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 200:
            raise HTTPException(status_code=422, detail="Название отчёта должно содержать от 2 до 200 символов.")
        date_from = _as_date(args, "date_from")
        date_to = _as_date(args, "date_to")
        if date_from and date_to and date_from > date_to:
            raise HTTPException(status_code=422, detail="Дата «От» позже даты «До».")
        return repository.save_report(
            user.user_id,
            _as_id(args, "period_id", optional=True),
            name.strip(),
            _as_id(args, "product_id", optional=True),
            _as_id(args, "district_id", optional=True),
            date_from,
            date_to,
        )
    if operation == "reports":
        return repository.reports(user.user_id)
    if operation == "recent_audit":
        _require_permission(repository, user, "audit.view")
        try:
            limit = max(1, min(500, int(args.get("limit", 200))))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Некорректный лимит записей.") from None
        return repository.recent_audit(limit)
    if operation == "role_permissions":
        _require_permission(repository, user, "roles.manage")
        return repository.role_permission_matrix()
    if operation == "save_role_permissions":
        _require_permission(repository, user, "roles.manage")
        role_name = args.get("role")
        permissions = args.get("permissions")
        if not isinstance(role_name, str) or not isinstance(permissions, list) or not all(
            isinstance(item, str) for item in permissions
        ):
            raise HTTPException(status_code=422, detail="Укажите роль и список прав.")
        try:
            return repository.save_role_permissions(user.user_id, role_name, permissions)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
    if operation == "users":
        _require_permission(repository, user, "users.manage")
        return repository.users()
    if operation == "set_user_role":
        _require_permission(repository, user, "users.manage")
        role_name = args.get("role")
        if not isinstance(role_name, str):
            raise HTTPException(status_code=422, detail="Укажите роль.")
        return repository.set_user_role(
            user.user_id, _as_id(args, "target_id"), role_name
        )
    if operation == "set_user_active":
        _require_permission(repository, user, "users.manage")
        active = args.get("active")
        if not isinstance(active, bool):
            raise HTTPException(status_code=422, detail="Поле active должно быть true или false.")
        return repository.set_user_active(
            user.user_id, _as_id(args, "target_id"), active
        )

    if operation == "set_district_published":
        _require_permission(repository, user, "catalog.edit")
        published = args.get("published")
        if not isinstance(published, bool):
            raise HTTPException(status_code=422, detail="Поле published должно быть true или false.")
        repository.set_district_published(user.user_id, _as_id(args, "district_id"), published)
        return {"saved": True}
    if operation == "external_services":
        _require_permission(repository, user, "cache.manage")
        return public_view(repository.database)
    if operation == "save_external_service":
        _require_permission(repository, user, "cache.manage")
        code = args.get("service_code")
        if not isinstance(code, str):
            raise HTTPException(status_code=422, detail="Укажите сервис.")
        save_service(repository.database, code, args, user.user_id)
        return {"saved": True}
    if operation == "test_external_service":
        _require_permission(repository, user, "cache.manage")
        code = args.get("service_code")
        if not isinstance(code, str):
            raise HTTPException(status_code=422, detail="Укажите сервис.")
        return probe(repository.database, code)
    if operation == "user_access":
        _require_permission(repository, user, "users.manage")
        return UserSecurity(repository.database).access_settings(_as_id(args, "target_id"))
    if operation == "save_user_access":
        _require_permission(repository, user, "users.manage")
        ip_rules = args.get("ip_rules", [])
        device_rules = args.get("device_rules", [])
        if not isinstance(ip_rules, list) or not isinstance(device_rules, list):
            raise HTTPException(status_code=422, detail="Списки правил заданы неверно.")
        full_name = args.get("full_name")
        if full_name is not None and not isinstance(full_name, str):
            raise HTTPException(status_code=422, detail="Имя должно быть строкой.")
        UserSecurity(repository.database).save_access(
            user.user_id, _as_id(args, "target_id"), ip_rules, device_rules, full_name
        )
        return {"saved": True}
    if operation == "reset_user_password":
        _require_permission(repository, user, "users.manage")
        password = args.get("password")
        if not isinstance(password, str):
            raise HTTPException(status_code=422, detail="Укажите новый пароль.")
        UserSecurity(repository.database).reset_password(
            user.user_id, _as_id(args, "target_id"), password
        )
        return {"reset": True}
    if operation == "end_user_sessions":
        _require_permission(repository, user, "users.manage")
        UserSecurity(repository.database).end_sessions(user.user_id, _as_id(args, "target_id"))
        return {"ended": True}

    raise HTTPException(status_code=404, detail="Операция API не найдена.")


class ImportFilePayload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_b64: str = Field(min_length=1, max_length=14_000_000)
    mapping: dict[str, str | None] | None = None
    delimiter: str | None = Field(default=None, max_length=1)
    encoding: str = Field(default="auto", max_length=10)  # auto | utf-8 | cp1251 (SRS 4.7 REC)


class ImportApplyPayload(ImportFilePayload):
    source_id: int = Field(gt=0)
    strict: bool = False


class ExportSchedulePayload(BaseModel):
    schedule_id: int | None = None
    name: str = Field(min_length=1, max_length=80)
    format: str = Field(default="csv", max_length=10)
    columns: str = Field(default="", max_length=300)
    delimiter: str = Field(default=";", max_length=1)
    encoding: str = Field(default="utf-8-sig", max_length=12)
    related: bool = False
    period_days: int = Field(default=0, ge=0, le=3650)
    frequency: str = Field(default="daily", max_length=10)
    weekday: int = Field(default=0, ge=0, le=6)
    run_time: str = Field(default="06:00", max_length=5)
    enabled: bool = True
    keep_files: int = Field(default=30, ge=1, le=365)


class ExportJobPayload(BaseModel):
    format: str = Field(default="csv", max_length=10)
    columns: str = Field(default="", max_length=300)
    delimiter: str = Field(default=";", max_length=1)
    encoding: str = Field(default="utf-8-sig", max_length=12)
    related: bool = False
    search: str = Field(default="", max_length=120)
    product_id: int | None = None
    district_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None


class ImportMappingPayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    delimiter: str = Field(default=";", max_length=1)
    mapping: dict[str, str | None] = Field(default_factory=dict)


def _checked_mapping(mapping: dict[str, str | None] | None) -> dict[str, str] | None:
    """Сопоставление «поле приложения → колонка файла». Пустые значения отбрасываются."""
    if mapping is None:
        return None
    cleaned: dict[str, str] = {}
    for key, value in mapping.items():
        if value is None or not str(value).strip():
            continue
        cleaned[str(key)] = str(value).strip()
    return cleaned


def _jsonable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for row in rows:
        item = dict(row)
        if isinstance(item.get("created_at"), datetime):
            item["created_at"] = item["created_at"].isoformat()
        result.append(item)
    return result


def create_app(
    database: Database | None = None,
    token_secret: str | None = None,
    repository: Repository | None = None,
    auth_service: AuthService | None = None,
    check_database_on_startup: bool | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if application.state.database is None:
            application.state.database = Database(database_url())
        scheduler = None
        export_sched = None
        if application.state.check_database_on_startup:
            application.state.database.check_connection()
            application.state.database.verify_schema()
            # Миграции применяются при обновлении (2.6 REC); копии по расписанию — если задан KOMI_BACKUP_DIR (2.7).
            if os.getenv("KOMI_AUTO_MIGRATE", "1") == "1":
                from . import migrate

                applied = migrate.up(application.state.database.dsn)
                if applied:
                    logger.info("Applied schema migrations: %s", applied)
            from . import backup

            scheduler = backup.scheduler_from_env(application.state.database.dsn)
            if scheduler is not None:
                scheduler.start()
            from . import export_schedule

            export_sched = export_schedule.Scheduler(application.state.database)
            export_sched.start()
        if application.state.token_secret is None:
            application.state.token_secret = api_token_secret()
        yield
        if export_sched is not None:
            export_sched.stop()
        if scheduler is not None:
            scheduler.stop()

    app = FastAPI(
        title="Мониторинг цен Коми API",
        description=(
            "API настольного приложения. Все операции с PostgreSQL выполняются "
            "на сервере; клиенту не передаются реквизиты базы данных."
        ),
        version="1.0.0",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.database = database
    app.state.token_secret = token_secret
    app.state.repository = repository
    app.state.auth_service = auth_service
    app.state.check_database_on_startup = (
        database is None
        if check_database_on_startup is None
        else check_database_on_startup
    )
    attempts = _AuthAttemptLimiter()

    def get_database(request: Request) -> Database:
        if request.app.state.database is None:
            request.app.state.database = Database(database_url())
        return request.app.state.database

    def get_repository(request: Request) -> Repository:
        if request.app.state.repository is None:
            request.app.state.repository = Repository(get_database(request))
        return request.app.state.repository

    def get_auth_service(request: Request) -> AuthService:
        if request.app.state.auth_service is None:
            request.app.state.auth_service = AuthService(get_database(request))
        return request.app.state.auth_service

    def get_secret(request: Request) -> str:
        if request.app.state.token_secret is None:
            request.app.state.token_secret = api_token_secret()
        return request.app.state.token_secret

    def current_user(request: Request) -> User:
        authorization = request.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            raise HTTPException(status_code=401, detail="Требуется войти в систему.")
        payload = read_access_token(token, get_secret(request))
        if payload is None:
            raise HTTPException(
                status_code=401,
                detail="Срок действия сеанса истёк. Войдите в приложение ещё раз.",
            )
        user = get_auth_service(request).user_by_id(payload["sub"])
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="Учётная запись неактивна. Обратитесь к администратору.",
            )
        current_version = UserSecurity(get_database(request)).session_version(user.user_id)
        if current_version is None or payload.get("ver", 1) != current_version:
            raise HTTPException(
                status_code=401,
                detail="Сеанс завершён администратором или пароль изменён. Войдите снова.",
            )
        return user

    @app.middleware("http")
    async def limit_auth_attempts(request: Request, call_next):
        key = None
        if request.url.path in {
            f"{API_PREFIX}/auth/login",
            f"{API_PREFIX}/auth/register",
        }:
            client_host = request.client.host if request.client else "unknown"
            if client_host in {"127.0.0.1", "::1"}:
                forwarded = request.headers.get("X-Forwarded-For", "")
                if forwarded.strip():
                    client_host = forwarded.split(",", 1)[0].strip()[:100]
            key = f"{client_host}:{request.url.path}"
            if not attempts.allow(key):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Слишком много попыток. Подождите 15 минут."},
                    headers={"Retry-After": "900"},
                )
        response = await call_next(request)
        if key:
            if response.status_code >= 400:
                attempts.record_failure(key)
            else:
                attempts.clear(key)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get(f"{API_PREFIX}/healthz")
    def healthz(request: Request) -> dict[str, str]:
        try:
            database = get_database(request)
            database.check_connection()
            missing = database.missing_tables()
        except Exception:
            logger.exception("API health check could not reach PostgreSQL")
            raise HTTPException(status_code=503, detail="База данных недоступна.") from None
        if missing:
            raise HTTPException(
                status_code=503,
                detail="Не найдена схема приложения в PostgreSQL.",
            )
        return {"status": "ok"}

    @app.post(f"{API_PREFIX}/auth/login")
    def login(payload: LoginPayload, request: Request) -> dict[str, Any]:
        user, error = get_auth_service(request).authenticate(
            payload.login, payload.password, payload.totp_code
        )
        client_ip = _client_ip(request)
        if error or user is None:
            logger.warning("Неудачный вход: логин %r, IP %s", mask_login(payload.login), client_ip)
            raise HTTPException(status_code=401, detail=error or "Не удалось выполнить вход.")
        security = UserSecurity(get_database(request))
        device_id = request.headers.get("X-Device-Id", "").strip()
        denied = security.access_denied(user.user_id, client_ip, device_id)
        if denied:
            logger.warning("Вход отклонён правилами доступа: логин %r, IP %s", mask_login(user.login), client_ip)
            raise HTTPException(status_code=403, detail=denied)
        security.record_device(user.user_id, device_id, client_ip)
        logger.info("Вход выполнен: логин %r", mask_login(user.login))
        return {
            "access_token": issue_access_token(
                user.user_id,
                get_secret(request),
                token_version=security.session_version(user.user_id) or 1,
            ),
            "token_type": "bearer",
            "expires_in": 8 * 60 * 60,
            "user": _user_payload(user, get_repository(request)),
        }

    @app.get(f"{API_PREFIX}/auth/totp")
    def totp_status(request: Request) -> dict[str, Any]:
        user = current_user(request)
        return get_auth_service(request).totp_status(user.user_id)

    @app.post(f"{API_PREFIX}/auth/totp/setup")
    def totp_setup(request: Request) -> dict[str, Any]:
        """Создаёт ключ 2FA. Ключ показывается один раз в виде QR-кода и текста."""
        user = current_user(request)
        result = get_auth_service(request).begin_totp_setup(user)
        if result is None:
            raise HTTPException(status_code=409, detail="2FA уже включена. Сначала отключите её.")
        secret, uri = result
        logger.info("Создан ключ 2FA: логин %r", mask_login(user.login))
        return {"secret": secret, "otpauth_uri": uri}

    @app.post(f"{API_PREFIX}/auth/totp/confirm")
    def totp_confirm(payload: TotpCodePayload, request: Request) -> dict[str, bool]:
        user = current_user(request)
        error = get_auth_service(request).confirm_totp(user, payload.code)
        if error:
            raise HTTPException(status_code=400, detail=error)
        logger.info("2FA включена: логин %r", mask_login(user.login))
        return {"enabled": True}

    @app.post(f"{API_PREFIX}/auth/totp/disable")
    def totp_disable(payload: TotpCodePayload, request: Request) -> dict[str, bool]:
        user = current_user(request)
        error = get_auth_service(request).disable_totp(user, payload.code)
        if error:
            raise HTTPException(status_code=400, detail=error)
        logger.info("2FA отключена: логин %r", mask_login(user.login))
        return {"enabled": False}

    @app.get(f"{API_PREFIX}/logs")
    def work_log(
        request: Request,
        level: str | None = None,
        q: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Журнал работы API для экрана логов. Только администратор."""
        _require_permission(get_repository(request), current_user(request), "logs.view")
        entries = read_entries(
            api_log_dir() / "api.log",
            level=level,
            query=(q or "")[:120],
            limit=max(1, min(500, limit)),
        )
        return {"levels": list(LEVELS), "entries": entries}

    @app.post(f"{API_PREFIX}/auth/register", status_code=201)
    def register(payload: RegistrationPayload, request: Request) -> dict[str, Any]:
        try:
            user, error = get_auth_service(request).register_viewer(
                payload.login, payload.password, payload.full_name
            )
        except psycopg.errors.UniqueViolation:
            raise HTTPException(status_code=409, detail="Этот логин уже занят.") from None
        if error or user is None:
            raise HTTPException(status_code=422, detail=error or "Не удалось создать аккаунт.")
        return {
            "access_token": issue_access_token(user.user_id, get_secret(request)),
            "token_type": "bearer",
            "expires_in": 8 * 60 * 60,
            "user": _user_payload(user, get_repository(request)),
        }

    @app.get(f"{API_PREFIX}/auth/me")
    def me(request: Request) -> dict[str, Any]:
        return _user_payload(current_user(request), get_repository(request))

    @app.post(f"{API_PREFIX}/auth/logout")
    def logout(request: Request) -> dict[str, bool]:
        user = current_user(request)
        get_auth_service(request).logout(user)
        return {"logged_out": True}

    @app.post(f"{API_PREFIX}/rpc/{{operation}}")
    def rpc(
        operation: str,
        payload: RpcPayload,
        request: Request,
    ) -> Any:
        user = current_user(request)
        repository = get_repository(request)
        try:
            return _serialize(_dispatch_rpc(operation, payload.args, user, repository))
        except HTTPException:
            raise
        except StoreSearchError as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from None
        except psycopg.IntegrityError:
            raise HTTPException(
                status_code=409,
                detail="Запись конфликтует с существующими данными.",
            ) from None
        except Exception:
            logger.exception("API RPC operation failed: %s", operation)
            raise HTTPException(status_code=500, detail="Внутренняя ошибка API.") from None

    @app.post(f"{API_PREFIX}/imports")
    async def import_csv(
        request: Request,
        source_id: str | None = Header(default=None, alias="X-Source-ID"),
        filename_b64: str | None = Header(
            default=None, alias="X-Upload-Filename-B64"
        ),
    ) -> dict[str, Any]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.run")
        if not source_id or not filename_b64:
            raise HTTPException(
                status_code=422,
                detail="Не указаны источник импорта и имя CSV-файла.",
            )
        try:
            parsed_source_id = int(source_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Некорректный ID источника.") from None
        try:
            filename = base64.urlsafe_b64decode(
                filename_b64 + "=" * (-len(filename_b64) % 4)
            ).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(status_code=422, detail="Некорректное имя CSV-файла.") from None
        if not filename.casefold().endswith(".csv") or len(filename) > 255:
            raise HTTPException(status_code=422, detail="Нужно передать CSV-файл.")

        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_CSV_BYTES:
                raise HTTPException(status_code=413, detail="CSV-файл не должен превышать 10 МБ.")
        if not body:
            raise HTTPException(status_code=422, detail="CSV-файл пуст.")

        temporary_directory = tempfile.mkdtemp(prefix="komi-price-import-")
        safe_name = Path(filename).name
        upload_path = Path(temporary_directory) / safe_name
        upload_path.write_bytes(body)
        try:
            batch_id, loaded, failed, errors = get_repository(request).import_prices(
                user.user_id, parsed_source_id, upload_path
            )
        except ValueError as error:
            shutil.rmtree(temporary_directory, ignore_errors=True)
            raise HTTPException(status_code=422, detail=str(error)) from None
        except Exception:
            shutil.rmtree(temporary_directory, ignore_errors=True)
            logger.exception("CSV import failed")
            raise HTTPException(status_code=400, detail="Не удалось обработать CSV-файл.") from None
        shutil.rmtree(temporary_directory, ignore_errors=True)
        return {
            "batch_id": batch_id,
            "loaded": loaded,
            "failed": failed,
            "errors": list(errors),
        }

    @app.get(f"{API_PREFIX}/exports/prices.csv")
    def export_csv(
        request: Request,
        search: str = "",
        product_id: int | None = None,
        district_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 500,
    ) -> FileResponse:
        current_user(request)
        filters: dict[str, Any] = {
            "search": search[:120],
            "product_id": product_id,
            "district_id": district_id,
            "date_from": date_from,
            "date_to": date_to,
            "limit": max(1, min(2000, limit)),
        }
        temporary_directory = tempfile.mkdtemp(prefix="komi-price-export-")
        export_path = Path(temporary_directory) / "price_observations.csv"
        try:
            count = get_repository(request).export_prices(export_path, **filters)
        except Exception:
            shutil.rmtree(temporary_directory, ignore_errors=True)
            logger.exception("CSV export failed")
            raise HTTPException(status_code=500, detail="Не удалось создать экспорт CSV.") from None
        return FileResponse(
            export_path,
            media_type="text/csv; charset=utf-8",
            filename="price_observations.csv",
            headers={"X-Export-Count": str(count)},
            background=BackgroundTask(
                shutil.rmtree, temporary_directory, ignore_errors=True
            ),
        )

    # ---- мастер импорта (пункты 1.5, 3.8, 4.7 SRS) -------------------------------------------

    def _decode_import_file(payload: "ImportFilePayload") -> Path:
        """Декодирует CSV из JSON во временный файл. Вызывающий удаляет каталог."""
        if not payload.filename.casefold().endswith(".csv") or len(payload.filename) > 255:
            raise HTTPException(status_code=422, detail="Нужно передать CSV-файл.")
        try:
            body = base64.b64decode(payload.content_b64, validate=True)
        except (ValueError, TypeError):
            raise HTTPException(status_code=422, detail="Файл передан некорректно.") from None
        if not body:
            raise HTTPException(status_code=422, detail="CSV-файл пуст.")
        if len(body) > MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="CSV-файл не должен превышать 10 МБ.")
        directory = Path(tempfile.mkdtemp(prefix="komi-price-wizard-"))
        path = directory / Path(payload.filename).name
        path.write_bytes(body)
        return path

    @app.post(f"{API_PREFIX}/imports/preview")
    def import_preview(payload: "ImportFilePayload", request: Request) -> dict[str, Any]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.run")
        mapping = _checked_mapping(payload.mapping)
        path = _decode_import_file(payload)
        try:
            return get_repository(request).preview_price_csv(path, mapping, payload.delimiter,
                                                             encoding=payload.encoding)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        finally:
            shutil.rmtree(path.parent, ignore_errors=True)

    @app.post(f"{API_PREFIX}/imports/apply")
    def import_apply(payload: "ImportApplyPayload", request: Request) -> dict[str, Any]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.run")
        mapping = _checked_mapping(payload.mapping)
        path = _decode_import_file(payload)
        try:
            batch_id, loaded, failed, errors = get_repository(request).import_prices(
                user.user_id,
                payload.source_id,
                path,
                mapping=mapping,
                delimiter=payload.delimiter,
                strict=payload.strict,
                encoding=payload.encoding,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except Exception:
            logger.exception("Wizard import failed")
            raise HTTPException(
                status_code=400,
                detail="Импорт отменён: данные не сохранены. Проверьте файл и попробуйте снова.",
            ) from None
        finally:
            shutil.rmtree(path.parent, ignore_errors=True)
        return {
            "batch_id": batch_id,
            "loaded": loaded,
            "failed": failed,
            "errors": list(errors),
            "rolled_back": bool(payload.strict and errors and loaded == 0),
        }

    @app.get(f"{API_PREFIX}/imports/mappings")
    def import_mappings(request: Request) -> list[dict[str, Any]]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.mappings")
        rows = get_repository(request).list_import_mappings(user.user_id)
        return _jsonable(rows)

    @app.post(f"{API_PREFIX}/imports/mappings")
    def save_import_mapping(payload: "ImportMappingPayload", request: Request) -> dict[str, Any]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.mappings")
        mapping = _checked_mapping(payload.mapping)
        if not mapping or any(not v for v in mapping.values()):
            raise HTTPException(status_code=422, detail="Укажите колонку файла для каждого поля.")
        mapping_id = get_repository(request).save_import_mapping(
            user.user_id, payload.name.strip(), payload.delimiter, mapping
        )
        return {"import_mapping_id": mapping_id}

    @app.delete(f"{API_PREFIX}/imports/mappings/{{mapping_id}}")
    def delete_import_mapping(mapping_id: int, request: Request) -> dict[str, bool]:
        user = current_user(request)
        _require_permission(get_repository(request), user, "import.mappings")
        if not get_repository(request).delete_import_mapping(user.user_id, mapping_id):
            raise HTTPException(status_code=404, detail="Сопоставление не найдено.")
        return {"deleted": True}

    @app.get(f"{API_PREFIX}/exports/prices/{{fmt}}")
    def export_prices_format(
        request: Request,
        fmt: str,
        search: str = "",
        product_id: int | None = None,
        district_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 2000,
        columns: str = "",
        delimiter: str = ";",
    ) -> FileResponse:
        """Наблюдения цен в формате csv, json или xlsx. Фильтры и колонки задаёт клиент."""
        current_user(request)
        from .export_formats import FORMATS, normalize_columns

        if fmt not in FORMATS:
            raise HTTPException(status_code=404, detail="Формат выгрузки не найден.")
        try:
            selected = normalize_columns(columns)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        if delimiter not in (";", ","):
            raise HTTPException(status_code=422, detail="Разделитель должен быть «;» или «,».")
        filters: dict[str, Any] = {
            "search": search[:120],
            "product_id": product_id,
            "district_id": district_id,
            "date_from": date_from,
            "date_to": date_to,
            "limit": max(1, min(2000, limit)),
        }
        temporary_directory = tempfile.mkdtemp(prefix="komi-price-export-")
        export_path = Path(temporary_directory) / f"price_observations.{fmt}"
        try:
            count = get_repository(request).export_prices_format(
                export_path, fmt, selected, delimiter=delimiter, **filters
            )
        except ValueError as error:
            shutil.rmtree(temporary_directory, ignore_errors=True)
            raise HTTPException(status_code=422, detail=str(error)) from None
        except Exception:
            shutil.rmtree(temporary_directory, ignore_errors=True)
            logger.exception("Price export failed: %s", fmt)
            raise HTTPException(status_code=500, detail="Не удалось создать выгрузку.") from None

        return FileResponse(
            export_path,
            media_type=FORMATS[fmt],
            filename=f"price_observations.{fmt}",
            headers={"X-Export-Count": str(count)},
            background=BackgroundTask(
                shutil.rmtree, temporary_directory, ignore_errors=True
            ),
        )

    @app.post(f"{API_PREFIX}/exports/jobs", status_code=202)
    def create_export_job(request: Request, payload: ExportJobPayload) -> dict[str, Any]:
        """Фоновая выгрузка наблюдений с прогрессом (1.6 SRS). Ответ 202 — задание в очереди."""
        user = current_user(request)
        from . import export_jobs
        from .export_formats import EXPORT_ENCODINGS, normalize_columns

        try:
            selected = normalize_columns(payload.columns)
            if payload.delimiter not in (";", ","):
                raise ValueError("Разделитель должен быть «;» или «,».")
            filters: dict[str, Any] = {
                "search": payload.search,
                "product_id": payload.product_id,
                "district_id": payload.district_id,
                "date_from": payload.date_from,
                "date_to": payload.date_to,
            }
            if payload.encoding not in EXPORT_ENCODINGS:
                raise ValueError("Кодировка выгрузки: UTF-8 с BOM или Windows-1251.")
            job_id = export_jobs.submit(
                get_repository(request), user.user_id, payload.format, selected, filters,
                payload.related, payload.delimiter, encoding=payload.encoding,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        return {"job_id": job_id, "status": "queued"}

    @app.get(f"{API_PREFIX}/exports/jobs")
    def list_export_jobs(request: Request) -> list[dict[str, Any]]:
        user = current_user(request)
        return _jsonable(get_repository(request).export_jobs(user.user_id))

    @app.get(f"{API_PREFIX}/exports/jobs/{{job_id}}")
    def export_job_status(request: Request, job_id: int) -> dict[str, Any]:
        user = current_user(request)
        job = get_repository(request).export_job(job_id, user.user_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Задание не найдено.")
        return _jsonable([job])[0]

    @app.get(f"{API_PREFIX}/exports/jobs/{{job_id}}/file")
    def export_job_file(request: Request, job_id: int) -> FileResponse:
        from .export_formats import FORMATS

        user = current_user(request)
        job = get_repository(request).export_job(job_id, user.user_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Задание не найдено.")
        if job["status"] != "done":
            raise HTTPException(status_code=409, detail="Выгрузка ещё не готова.")
        path = Path(job["file_path"] or "")
        if not path.is_file():
            raise HTTPException(
                status_code=410,
                detail="Срок хранения файла истёк (24 ч). Сформируйте выгрузку заново.",
            )
        media = "application/zip" if path.suffix == ".zip" else FORMATS[job["file_format"]]
        return FileResponse(path, media_type=media, filename=job["file_name"])

    # ---- автовыгрузка по расписанию (SRS 4.7 REC) ----

    @app.get(f"{API_PREFIX}/exports/schedules")
    def list_export_schedules(request: Request) -> list[dict[str, Any]]:
        from . import export_schedule

        user = current_user(request)
        return _jsonable(export_schedule.list_schedules(get_repository(request).database, user.user_id))

    @app.post(f"{API_PREFIX}/exports/schedules")
    def save_export_schedule(request: Request, payload: ExportSchedulePayload) -> dict[str, Any]:
        from . import export_schedule

        user = current_user(request)
        try:
            schedule_id = export_schedule.save_schedule(
                get_repository(request).database, user.user_id, payload.model_dump(), payload.schedule_id)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        return {"schedule_id": schedule_id}

    @app.delete(f"{API_PREFIX}/exports/schedules/{{schedule_id}}")
    def delete_export_schedule(request: Request, schedule_id: int) -> dict[str, Any]:
        from . import export_schedule

        user = current_user(request)
        try:
            export_schedule.delete_schedule(get_repository(request).database, user.user_id, schedule_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from None
        return {"deleted": True}

    @app.post(f"{API_PREFIX}/exports/schedules/{{schedule_id}}/run", status_code=202)
    def run_export_schedule(request: Request, schedule_id: int) -> dict[str, Any]:
        from . import export_schedule

        user = current_user(request)
        try:
            export_schedule.run_now(get_repository(request).database, user.user_id, schedule_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from None
        return {"status": "started"}

    @app.get(f"{API_PREFIX}/exports/{{dataset}}.csv")
    def export_dataset(request: Request, dataset: str) -> Response:
        """CSV-выгрузка справочников и журнала через API (наблюдения — см. prices.csv)."""
        user = current_user(request)
        repository = get_repository(request)
        if dataset == "products":
            rows = repository.product_catalog()
        elif dataset == "stores":
            rows = repository.store_catalog()
        elif dataset == "audit":
            _require_permission(repository, user, "export.dataset")
            rows = repository.recent_audit(500)
        else:
            raise HTTPException(status_code=404, detail="Набор данных не найден.")
        return Response(
            content=_csv_text(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{dataset}.csv"'},
        )

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, error: Exception) -> JSONResponse:
        error_id = uuid.uuid4().hex[:8].upper()
        logger.error(
            "Необработанная ошибка %s при %s %s",
            error_id, request.method, request.url.path,
            exc_info=(type(error), error, error.__traceback__),
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": (
                    "Внутренняя ошибка сервера. Повторите действие. Если ошибка повторится, "
                    f"сообщите администратору код {error_id}."
                ),
                "error_id": error_id,
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        # Стандартный ответ «Not Found» для неизвестного пути заменяем понятным текстом;
        # ошибки, которые код приложения формирует сам, сохраняют свой текст.
        if error.status_code == 404 and error.detail == "Not Found":
            return JSONResponse(
                status_code=404,
                content={"detail": "Адрес не найден. Проверьте путь запроса и версию API (/api/v1)."},
                headers=dict(error.headers or {}),
            )
        return await http_exception_handler(request, error)

    return app


app = create_app()


def main() -> None:
    log_path = configure_logging(api_log_dir(), api_log_level())
    host, port = api_host(), api_port()
    logger.info("Запуск API на %s:%s, журнал: %s", host, port, log_path)
    cert, key = api_ssl_files()
    if cert:
        logger.info("TLS включён: сертификат %s", cert)
    uvicorn.run(
        app,
        host=host,
        port=port,
        proxy_headers=False,
        server_header=False,
        ssl_certfile=cert,
        ssl_keyfile=key,
    )


if __name__ == "__main__":
    main()