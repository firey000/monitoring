from __future__ import annotations

import base64
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import os
import re
import uuid

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def device_id() -> str:
    """Постоянный идентификатор этого компьютера для правил доступа (SRS 4.1). Хранится в ~/.komi_prices/device_id."""
    env_value = os.environ.get("KOMI_DEVICE_ID", "").strip()
    if _DEVICE_ID_RE.match(env_value):
        return env_value
    path = Path.home() / ".komi_prices" / "device_id"
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    if not _DEVICE_ID_RE.match(value):
        value = uuid.uuid4().hex
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
        except OSError:
            pass
    return value

from .config import api_base_url
from .models import StoreSearchResult, User


class ApiClientError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Cannot encode {type(value).__name__} as JSON.")


def _user_from_payload(payload: dict[str, Any]) -> User:
    user = payload.get("user", payload)
    return User(
        user_id=int(user["user_id"]),
        login=str(user["login"]),
        full_name=str(user["full_name"]),
        roles=frozenset(str(role) for role in user["roles"]),
    )


class ApiClient:
    """Small synchronous HTTP client for the desktop application's API."""

    def __init__(self, base_url: str | None = None, timeout: float = 20):
        self.base_url = (base_url or api_base_url()).rstrip("/")
        self.permissions: frozenset[str] = frozenset()
        self.timeout = timeout
        self.access_token: str | None = None

    def _open(
        self,
        path: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ):
        request_headers = {
            "Accept": "application/json",
            "User-Agent": "KomiPriceMonitor/1.0",
            "X-Device-Id": device_id(),
        }
        if headers:
            request_headers.update(headers)
        if self.access_token:
            request_headers["Authorization"] = f"Bearer {self.access_token}"
        request = Request(
            f"{self.base_url}/{path.lstrip('/')}",
            data=body,
            headers=request_headers,
            method=method,
        )
        try:
            return urlopen(request, timeout=timeout or self.timeout)
        except HTTPError as error:
            try:
                payload = json.loads(error.read(32_768).decode("utf-8"))
                message = payload.get("detail") or payload.get("message")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                message = None
            if not isinstance(message, str):
                message = {
                    401: "Войдите в приложение ещё раз.",
                    403: "У вашей учётной записи недостаточно прав.",
                    409: "Логин уже занят или запись конфликтует с данными.",
                    429: "Слишком много запросов. Подождите и попробуйте снова.",
                }.get(error.code, f"Сервер API вернул HTTP {error.code}.")
            raise ApiClientError(message, error.code) from None
        except (URLError, TimeoutError):
            raise ApiClientError(
                "Не удалось связаться с API. Проверьте, что сервер запущен "
                "и адрес API_BASE_URL указан правильно."
            ) from None

    def request(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
    ) -> Any:
        body = None
        headers = None
        if payload is not None:
            body = json.dumps(
                payload, ensure_ascii=False, default=_json_default
            ).encode("utf-8")
            headers = {"Content-Type": "application/json; charset=utf-8"}
        with self._open(path, method, body, headers) as response:
            if response.status == 204:
                return None
            return json.loads(response.read().decode("utf-8"))

    def check_connection(self) -> None:
        self.request("healthz")

    def _set_session(self, payload: dict[str, Any]) -> User:
        """Права (SRS 1.2) приходят с сервером вместе с пользователем; клиент не выводит их из роли."""
        user = payload.get("user", payload)
        self.permissions = frozenset(str(item) for item in user.get("permissions", []))
        return _user_from_payload(payload)

    def authenticate(self, login: str, password: str, totp_code: str | None = None) -> tuple[User | None, str | None]:
        body: dict[str, Any] = {"login": login, "password": password}
        if totp_code:
            body["totp_code"] = totp_code
        try:
            payload = self.request("auth/login", "POST", body)
        except ApiClientError as error:
            return None, str(error)
        self.access_token = str(payload["access_token"])
        return self._set_session(payload), None

    # ---- мастер импорта (пункты 1.5, 3.8, 4.7 SRS) --------------------------------------------

    @staticmethod
    def _wizard_payload(file_path: str | Path, mapping: dict[str, str | None], delimiter: str | None,
                        encoding: str = "auto") -> dict[str, Any]:
        path = Path(file_path)
        if path.suffix.casefold() != ".csv":
            raise ApiClientError("Для импорта выберите файл CSV.")
        raw = path.read_bytes()
        if len(raw) > 10_000_000:
            raise ApiClientError("Размер CSV-файла не должен превышать 10 МБ.")
        return {
            "filename": path.name,
            "content_b64": base64.b64encode(raw).decode("ascii"),
            "mapping": mapping,
            "delimiter": delimiter,
            "encoding": encoding,
        }

    def import_preview(self, file_path: str | Path, mapping: dict[str, str | None], delimiter: str | None,
                       encoding: str = "auto") -> dict[str, Any]:
        return self.post_json("imports/preview", self._wizard_payload(file_path, mapping, delimiter, encoding))

    def import_apply(self, file_path: str | Path, mapping: dict[str, str | None], delimiter: str | None,
                     source_id: int, strict: bool, encoding: str = "auto") -> dict[str, Any]:
        payload = self._wizard_payload(file_path, mapping, delimiter, encoding)
        payload.update({"source_id": source_id, "strict": strict})
        return self.post_json("imports/apply", payload)

    def list_import_mappings(self) -> list[dict[str, Any]]:
        return self.request("imports/mappings")

    def save_import_mapping(self, name: str, delimiter: str, mapping: dict[str, str]) -> dict[str, Any]:
        return self.request("imports/mappings", "POST", {"name": name, "delimiter": delimiter, "mapping": mapping})

    def delete_import_mapping(self, mapping_id: int) -> dict[str, Any]:
        return self.request(f"imports/mappings/{int(mapping_id)}", "DELETE")

    def totp_status(self) -> dict[str, Any]:
        return self.request("auth/totp")

    def totp_setup(self) -> dict[str, Any]:
        return self.request("auth/totp/setup", "POST", {})

    def totp_confirm(self, code: str) -> dict[str, Any]:
        return self.request("auth/totp/confirm", "POST", {"code": code})

    def totp_disable(self, code: str) -> dict[str, Any]:
        return self.request("auth/totp/disable", "POST", {"code": code})

    def register(
        self, login: str, password: str, full_name: str
    ) -> tuple[User | None, str | None]:
        try:
            payload = self.request(
                "auth/register",
                "POST",
                {
                    "login": login,
                    "password": password,
                    "full_name": full_name,
                },
            )
        except ApiClientError as error:
            return None, str(error)
        self.access_token = str(payload["access_token"])
        return self._set_session(payload), None

    def logout(self) -> None:
        try:
            if self.access_token:
                self.request("auth/logout", "POST", {})
        finally:
            self.access_token = None

    def rpc(self, operation: str, args: dict[str, Any] | None = None) -> Any:
        return self.request(
            f"rpc/{operation}", "POST", {"args": args or {}}
        )

    def upload_csv(self, source_id: int, file_path: str | Path) -> dict[str, Any]:
        path = Path(file_path)
        if path.suffix.casefold() != ".csv":
            raise ApiClientError("Для импорта выберите файл CSV.")
        if path.stat().st_size > 10_000_000:
            raise ApiClientError("Размер CSV-файла не должен превышать 10 МБ.")
        raw = path.read_bytes()
        if len(raw) > 10_000_000:
            raise ApiClientError("Размер CSV-файла не должен превышать 10 МБ.")
        headers = {
            "Content-Type": "text/csv; charset=utf-8",
            "X-Source-ID": str(source_id),
            "X-Upload-Filename-B64": base64.urlsafe_b64encode(
                path.name.encode("utf-8")
            ).decode("ascii"),
        }
        with self._open("imports", "POST", raw, headers, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))

    def post_json(self, path: str, payload: dict[str, Any], timeout: float = 180) -> Any:
        """POST с JSON и увеличенным таймаутом (импорт и предпросмотр могут идти дольше 20 с)."""
        raw = json.dumps(payload, ensure_ascii=False, default=_json_default).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        with self._open(path, "POST", raw, headers, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def download_dataset(self, dataset: str, file_path: str | Path) -> None:
        """Скачивает серверную выгрузку products, stores или audit (CSV, разделитель «;»)."""
        with self._open(f"exports/{dataset}.csv", "GET", timeout=60) as response:
            content = response.read(20_000_000)
            if len(content) >= 20_000_000:
                raise ApiClientError("Выгрузка превышает допустимый размер файла.")
            Path(file_path).write_bytes(content)

    def download_prices_format(
        self, file_path: str | Path, fmt: str, filters: dict[str, Any]
    ) -> int:
        query = "?" + urlencode(
            {key: _json_default(value) if isinstance(value, (date, datetime, Decimal)) else value
             for key, value in filters.items() if value not in (None, "")}
        )
        with self._open(f"exports/prices/{fmt}{query}", "GET", timeout=60) as response:
            content = response.read(20_000_000)
            if len(content) >= 20_000_000:
                raise ApiClientError("Выгрузка превышает допустимый размер файла.")
            Path(file_path).write_bytes(content)
            try:
                return int(response.headers.get("X-Export-Count", "0"))
            except ValueError:
                return 0

    # ---- выгрузки с прогрессом (пункт 1.6 SRS) ----------------------------------------------

    def export_preview(self, filters: dict[str, Any], columns: str, limit: int = 20) -> list[dict[str, Any]]:
        """Первые строки наблюдений по тем же фильтрам и колонкам, что и выгрузка."""
        values = {key: _json_default(value) if isinstance(value, (date, datetime, Decimal)) else value
                  for key, value in filters.items() if value not in (None, "")}
        values.update({"columns": columns, "limit": limit})
        with self._open("exports/prices/json?" + urlencode(values), "GET", timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))

    def create_export_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.post_json("exports/jobs", payload)

    # ---- автовыгрузка по расписанию (SRS 4.7 REC) ----

    def list_export_schedules(self) -> list[dict[str, Any]]:
        return self.request("exports/schedules")

    def save_export_schedule(self, values: dict[str, Any]) -> dict[str, Any]:
        return self.request("exports/schedules", "POST", values)

    def delete_export_schedule(self, schedule_id: int) -> dict[str, Any]:
        return self.request(f"exports/schedules/{int(schedule_id)}", "DELETE")

    def run_export_schedule(self, schedule_id: int) -> dict[str, Any]:
        return self.request(f"exports/schedules/{int(schedule_id)}/run", "POST", {})

    def export_job_status(self, job_id: int) -> dict[str, Any]:
        return self.request(f"exports/jobs/{int(job_id)}")

    def download_export_job(self, job_id: int, file_path: str | Path) -> None:
        with self._open(f"exports/jobs/{int(job_id)}/file", "GET", timeout=120) as response:
            content = response.read(60_000_000)
            if len(content) >= 60_000_000:
                raise ApiClientError("Выгрузка превышает допустимый размер файла.")
            Path(file_path).write_bytes(content)

    def download_csv(
        self, file_path: str | Path, filters: dict[str, Any] | None = None
    ) -> int:
        query = ""
        if filters:
            query = "?" + urlencode(
                {key: _json_default(value) if isinstance(value, (date, datetime, Decimal)) else value
                 for key, value in filters.items()}
            )
        with self._open(
            f"exports/prices.csv{query}", "GET", timeout=60
        ) as response:
            content = response.read(20_000_000)
            if len(content) >= 20_000_000:
                raise ApiClientError("Экспорт превышает допустимый размер файла.")
            Path(file_path).write_bytes(content)
            try:
                return int(response.headers.get("X-Export-Count", "0"))
            except ValueError:
                return 0


def _decode_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    datetime_fields = {"observed_at", "created_at", "started_at", "finished_at"}
    date_fields = {"date_from", "date_to"}
    decimal_fields = {
        "price_value",
        "min_price",
        "max_price",
        "avg_price",
        "latitude",
        "longitude",
    }
    decoded: list[dict[str, Any]] = []
    for row in rows:
        values = dict(row)
        for key, value in tuple(values.items()):
            if value is None or not isinstance(value, str):
                continue
            if key in datetime_fields:
                try:
                    values[key] = datetime.fromisoformat(value)
                except ValueError:
                    pass
            elif key in date_fields:
                try:
                    values[key] = date.fromisoformat(value)
                except ValueError:
                    pass
            elif key in decimal_fields:
                try:
                    values[key] = Decimal(value)
                except Exception:
                    pass
        decoded.append(values)
    return decoded


class RemoteRepository:
    """Repository-compatible adapter that sends all application data calls to the API."""

    def __init__(self, client: ApiClient):
        self.client = client

    def dashboard(self):
        return self.client.rpc("dashboard")

    def dashboard_stats(self):
        return self.client.rpc("dashboard_stats")

    def external_requests(self, limit: int = 100):
        return self.client.rpc("external_requests", {"limit": limit})

    def cache_overview(self, limit: int = 200):
        return self.client.rpc("cache_overview", {"limit": limit})

    def cache_invalidate(self, cache_id: int | None = None, source_id: int | None = None):
        args: dict[str, Any] = {}
        if cache_id is not None:
            args["cache_id"] = cache_id
        if source_id is not None:
            args["source_id"] = source_id
        return self.client.rpc("cache_invalidate", args)

    def cache_purge_expired(self):
        return self.client.rpc("cache_purge_expired")

    def products(self):
        return self.client.rpc("products")

    def product_catalog(self):
        return self.client.rpc("product_catalog")

    def save_product(self, user_id: int, values: dict[str, Any], product_id: int | None = None):
        return self.client.rpc(
            "save_product", {"values": values, "product_id": product_id}
        )

    def set_product_active(self, user_id: int, product_id: int, active: bool):
        return self.client.rpc(
            "set_product_active", {"product_id": product_id, "active": active}
        )

    def districts(self):
        return self.client.rpc("districts")

    def set_district_published(self, district_id: int, published: bool) -> None:
        self.client.rpc("set_district_published", {"district_id": district_id, "published": published})

    def stores(self):
        return self.client.rpc("stores")

    def store_catalog(self):
        return _decode_rows(self.client.rpc("store_catalog"))

    def save_store(self, user_id: int, values: dict[str, Any], store_id: int | None = None):
        return self.client.rpc(
            "save_store", {"values": values, "store_id": store_id}
        )

    def set_store_active(self, user_id: int, store_id: int, active: bool):
        return self.client.rpc(
            "set_store_active", {"store_id": store_id, "active": active}
        )

    def update_store_coordinates(
        self, user_id: int, store_id: int, latitude: float, longitude: float
    ):
        return self.client.rpc(
            "update_store_coordinates",
            {
                "store_id": store_id,
                "latitude": latitude,
                "longitude": longitude,
            },
        )

    def district_catalog(self):
        return self.client.rpc("district_catalog")

    def save_district(
        self, user_id: int, values: dict[str, Any], district_id: int | None = None
    ):
        return self.client.rpc(
            "save_district", {"values": values, "district_id": district_id}
        )

    def periods(self):
        return _decode_rows(self.client.rpc("periods"))

    def sources(self):
        return self.client.rpc("sources")

    def set_user_role(self, actor_id: int, target_id: int, role_name: str):
        return self.client.rpc("set_user_role", {"target_id": target_id, "role": role_name})

    def ensure_search_source(self):
        return self.client.rpc("ensure_search_source")

    def list_prices(self, **filters: Any):
        return _decode_rows(self.client.rpc("list_prices", filters))

    def price(self, price_id: int):
        row = self.client.rpc("price", {"price_id": price_id})
        return _decode_rows([row])[0] if row else None

    def save_price(
        self, user_id: int, values: dict[str, Any], price_id: int | None = None
    ):
        return self.client.rpc(
            "save_price", {"values": values, "price_id": price_id}
        )

    def delete_price(self, user_id: int, price_id: int):
        return self.client.rpc("delete_price", {"price_id": price_id})

    def comparisons(
        self,
        product_id: int | None,
        district_id: int | None,
        date_from: str | None = None,
        date_to: str | None = None,
    ):
        return _decode_rows(
            self.client.rpc(
                "comparisons",
                {
                    "product_id": product_id,
                    "district_id": district_id,
                    "date_from": date_from,
                    "date_to": date_to,
                },
            )
        )

    def save_report(
        self,
        user_id: int,
        period_id: int | None,
        name: str,
        product_id: int | None,
        district_id: int | None,
        date_from: str | None = None,
        date_to: str | None = None,
    ):
        return self.client.rpc(
            "save_report",
            {
                "period_id": period_id,
                "name": name,
                "product_id": product_id,
                "district_id": district_id,
                "date_from": date_from,
                "date_to": date_to,
            },
        )

    def reports(self, user_id: int):
        return _decode_rows(self.client.rpc("reports"))

    def recent_audit(self, limit: int = 200):
        return _decode_rows(self.client.rpc("recent_audit", {"limit": limit}))

    def users(self):
        return _decode_rows(self.client.rpc("users"))

    def work_log(self, level: str | None = None, query: str | None = None, limit: int = 200) -> dict[str, Any]:
        """Журнал работы API (только администратор)."""
        params = {"limit": limit}
        if level:
            params["level"] = level
        if query:
            params["q"] = query
        return self.client.request(f"logs?{urlencode(params)}")

    def set_user_active(self, actor_id: int, target_id: int, active: bool):
        return self.client.rpc(
            "set_user_active", {"target_id": target_id, "active": active}
        )

    def external_services(self) -> list[dict[str, Any]]:
        return self.client.rpc("external_services")

    def save_external_service(self, code: str, values: dict[str, Any]) -> None:
        self.client.rpc("save_external_service", {"service_code": code, **values})

    def test_external_service(self, code: str) -> dict[str, Any]:
        return self.client.rpc("test_external_service", {"service_code": code})

    def user_access(self, target_id: int) -> dict[str, Any]:
        return self.client.rpc("user_access", {"target_id": target_id})

    def save_user_access(self, target_id: int, ip_rules: list[str], device_rules: list[str], full_name: str) -> None:
        self.client.rpc("save_user_access", {
            "target_id": target_id, "ip_rules": ip_rules,
            "device_rules": device_rules, "full_name": full_name,
        })

    def reset_user_password(self, target_id: int, password: str) -> None:
        self.client.rpc("reset_user_password", {"target_id": target_id, "password": password})

    def end_user_sessions(self, target_id: int) -> None:
        self.client.rpc("end_user_sessions", {"target_id": target_id})

    def import_prices(self, user_id: int, import_source_id: int, file_path: str | Path):
        payload = self.client.upload_csv(import_source_id, file_path)
        return (
            int(payload["batch_id"]),
            int(payload["loaded"]),
            int(payload["failed"]),
            tuple(str(error) for error in payload["errors"]),
        )

    def export_prices(self, file_path: str | Path, **filters: Any):
        return self.client.download_csv(file_path, filters)

    def search_stores(self, query: str) -> StoreSearchResult:
        payload = self.client.rpc("search_stores", {"query": query})
        return StoreSearchResult(
            stores=tuple(payload["stores"]),
            from_cache=bool(payload["from_cache"]),
            received_at=payload.get("received_at"),
        )