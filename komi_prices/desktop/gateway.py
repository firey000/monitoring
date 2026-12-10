"""Шлюз между страницами интерфейса и HTTP API.

Страницы не обращаются к базе и не знают о формате API: шлюз переводит ответы сервера
в простые словари и обратно. Все изменения данных выполняются только через API.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..api_client import ApiClient, ApiClientError, RemoteRepository
from ..models import StoreSearchError
from .offline import (OP_TEXT, OfflineStore, apply_prices, apply_products, apply_stores,
                      default_path, is_network_error, run_sync)

STORE_FIELDS = ("name", "addr", "district_id", "source_id", "lat", "lon", "external_id")


def _has_temp_ref(value: Any) -> bool:
    """Аргумент ссылается на запись, которая ещё не создана на сервере (отрицательный id)."""
    if isinstance(value, dict):
        return any(_has_temp_ref(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_temp_ref(v) for v in value)
    return isinstance(value, int) and not isinstance(value, bool) and value < 0


def _filter_prices(rows, product_id, district_id, stores):
    """Фильтр цен по товару и району. Магазин, которого нет в локальной копии, не отбрасывается."""
    store_district = {s["id"]: s.get("district_id") for s in stores}
    out = []
    for row in rows:
        if product_id is not None and row["product"] != product_id:
            continue
        if district_id is not None and row["store"] in store_district \
                and store_district[row["store"]] != district_id:
            continue
        out.append(row)
    return out

ROLE_PRIORITY = ("administrator", "operator", "analyst", "viewer")
ROLE_NAMES = {
    "administrator": "Администратор",
    "operator": "Оператор",
    "analyst": "Аналитик",
    "viewer": "Наблюдатель",
}
AUDIT_ACTIONS = {
    "insert": "Создание",
    "update": "Изменение",
    "delete": "Удаление",
    "login": "Вход в систему",
    "logout": "Выход из системы",
    "import": "Импорт CSV",
    "export": "Экспорт CSV",
}


def primary_role(roles: Any) -> str:
    if isinstance(roles, str):
        roles = [part.strip() for part in roles.split(",") if part.strip()]
    return next((role for role in ROLE_PRIORITY if role in roles), "viewer")


def _text(value: Any, limit: int | None = None) -> str:
    text = "" if value is None else str(value)
    return text[:limit] if limit else text


def _date_time(value: Any) -> str:
    """ISO-строка сервера → «ГГГГ-ММ-ДД ЧЧ:ММ»."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return _text(value)[:16].replace("T", " ")


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None



def _iso(value):
    """Дата или строка даты -> 'YYYY-MM-DD' или None (для аргументов API)."""
    if value in (None, ""):
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)[:10]

class Gateway:
    def __init__(self, client: ApiClient, user_id: int, login: str, roles: frozenset[str]):
        self.client = client
        self.repo = RemoteRepository(client)
        self.user_id = user_id
        self.login = login
        self.roles = roles
        self.role = primary_role(roles)
        self.permissions = frozenset(getattr(client, "permissions", frozenset()))
        self.offline = OfflineStore(default_path(login))
        self.online = True
        self.last_queued = False  # последнее изменение ушло в очередь (для сообщения пользователю)

    # ---- офлайн-режим (пункт 1.9 SRS) -------------------------------------------------------

    def _set_online(self, state: bool) -> None:
        if state != self.online:
            self.online = state
            self.offline.notify(
                "sync",
                "Связь с API восстановлена." if state else
                "Связь с API потеряна: данные показываются из локальной копии, изменения ждут в очереди.",
            )

    def _read(self, key: str, fetch, save: bool = True, fallback: str | None = None):
        """Чтение с сервера; при сбое связи — последний снимок из локальной копии."""
        try:
            rows = fetch()
        except ApiClientError as error:
            if not is_network_error(error):
                raise
            self._set_online(False)
            snapshot = self.offline.snapshot(fallback or key)
            if snapshot is None:
                raise
            return snapshot
        self._set_online(True)
        if save:
            self.offline.save_snapshot(key, rows)
        return rows

    def _active(self, prefix: str) -> list:
        return [item for item in self.offline.active() if item["op"].startswith(prefix)]

    def _context(self):
        """Товары и магазины из локальной копии с наложенной очередью (без сети)."""
        products = apply_products(self.offline.snapshot("products") or [], self._active("product."))
        stores = apply_stores(self.offline.snapshot("stores") or [], self._active("store."),
                              self.offline.snapshot("districts") or [], self.offline.snapshot("sources") or [])
        return products, stores

    def _base(self, key: str, row_id: int | None, fields) -> dict | None:
        """Снимок полей записи на момент правки: по нему потом выявляется конфликт."""
        if row_id is None or row_id < 0:
            return None
        for row in self.offline.snapshot(key) or []:
            if row.get("id") == row_id:
                return {field: row.get(field) for field in fields}
        return None

    def _write(self, op: str, args: dict, base: dict | None, online):
        """Запись: сразу на сервер; при сбое связи — в очередь. Записи с временными id идут только в очередь."""
        self.last_queued = False
        if _has_temp_ref(args):
            self.last_queued = True
            return -self.offline.enqueue(op, args, base, OP_TEXT[op])
        try:
            result = online()
        except ApiClientError as error:
            if not is_network_error(error):
                raise
            self._set_online(False)
            self.last_queued = True
            return -self.offline.enqueue(op, args, base, OP_TEXT[op])
        self._set_online(True)
        return result

    def sync(self) -> dict:
        """Отправляет очередь. Возвращает итог: sent, conflicts, errors, offline."""
        result = run_sync(self, self.offline)
        self._set_online(not result["offline"])
        return result

    def current_record(self, op: str, args: dict):
        """Текущее состояние записи на сервере (для проверки конфликтов)."""
        if op.startswith("product."):
            rows = self._fetch_products()
            pid = args["product_id"]
        elif op.startswith("store."):
            rows = self._fetch_stores()
            pid = args["store_id"]
        else:
            row = self.repo.price(args["price_id"])
            return self._price(row) if row else None
        return next((row for row in rows if row["id"] == pid), None)

    def apply_online(self, op: str, a: dict):
        """Выполняет элемент очереди на сервере (вызывается только из синхронизации)."""
        if op == "product.save":
            return self._save_product_online(a["values"], a.get("product_id"))
        if op == "product.active":
            return self._set_product_active_online(a["product_id"], a["active"])
        if op == "store.save":
            return self._save_store_online(a["values"], a.get("store_id"))
        if op == "store.active":
            return self._set_store_active_online(a["store_id"], a["active"])
        if op == "store.coords":
            return self._update_coords_online(a["store_id"], a["latitude"], a["longitude"])
        if op == "price.save":
            return self._save_price_online(a["values"], a.get("price_id"))
        if op == "price.delete":
            return self._delete_price_online(a["price_id"])
        raise ValueError(f"Неизвестная операция очереди: {op}")

    def resolve_conflict(self, item_id: int, choice: str) -> None:
        self.offline.resolve(item_id, choice)


    # ---- сеанс ---------------------------------------------------------------------------

    @classmethod
    def login_with(cls, client: ApiClient, login: str, password: str,
                   totp_code: str | None = None) -> tuple[Gateway | None, str | None]:
        user, error = client.authenticate(login, password, totp_code)
        if user is None:
            return None, error or "Не удалось войти."
        return cls(client, user.user_id, user.login, user.roles), None

    @staticmethod
    def register_account(client: ApiClient, login: str, password: str) -> str | None:
        """Регистрация создаёт роль «Наблюдатель» на сервере. full_name совпадает с логином."""
        user, error = client.register(login, password, login)
        if user is None:
            return error or "Не удалось зарегистрироваться."
        client.logout()
        return None

    def logout(self) -> None:
        try:
            self.client.logout()
        except Exception:
            pass

    # ---- справочники ---------------------------------------------------------------------

    def dashboard(self) -> dict[str, int]:
        return self.repo.dashboard()

    # ---- статистика, кеш, журнал внешних запросов (пункты 1.7, 1.8, 4.5, 4.6 SRS) -----------

    def dashboard_stats(self) -> dict[str, Any]:
        return self.repo.dashboard_stats()

    def external_requests(self, limit: int = 100) -> dict[str, Any]:
        return self.repo.external_requests(limit)

    def role_permissions(self) -> dict[str, Any]:
        return self.client.rpc("role_permissions")

    def save_role_permissions(self, role: str, permissions: list[str]) -> dict[str, Any]:
        return self.client.rpc("save_role_permissions", {"role": role, "permissions": permissions})

    def cache_overview(self, limit: int = 200) -> dict[str, Any]:
        return self.repo.cache_overview(limit)

    def cache_invalidate(self, cache_id: int | None = None, source_id: int | None = None) -> int:
        return self.repo.cache_invalidate(cache_id, source_id)["deleted"]

    def cache_purge_expired(self) -> int:
        return self.repo.cache_purge_expired()["deleted"]

    def products(self) -> list[dict[str, Any]]:
        rows = self._read("products", self._fetch_products)
        return apply_products(rows, self._active("product."))

    def _fetch_products(self) -> list[dict[str, Any]]:
        return [
            {
                "id": row["product_id"],
                "name": _text(row["name"]),
                "cat": _text(row["category"]),
                "unit": _text(row["unit"]),
                "active": bool(row["is_active"]),
            }
            for row in self.repo.product_catalog()
        ]

    def districts(self) -> list[dict[str, Any]]:
        return self._read("districts", self._fetch_districts)

    def _fetch_districts(self) -> list[dict[str, Any]]:
        return [
            {"id": row["district_id"], "name": _text(row["name"]), "type": _text(row["district_type"]),
             "published": bool(row.get("is_published", True))}
            for row in self.repo.district_catalog()
        ]

    def set_district_published(self, district_id: int, published: bool) -> None:
        self.repo.set_district_published(district_id, published)

    def save_district(self, values: dict[str, Any], district_id: int | None = None) -> None:
        self.repo.save_district(self.user_id, values, district_id)

    def stores(self) -> list[dict[str, Any]]:
        rows = self._read("stores", self._fetch_stores)
        return apply_stores(rows, self._active("store."), self.offline.snapshot("districts") or [],
                            self.offline.snapshot("sources") or [])

    def _fetch_stores(self) -> list[dict[str, Any]]:
        return [
            {
                "id": row["store_id"],
                "name": _text(row["name"]),
                "addr": _text(row["address"]),
                "district": _text(row["district_name"]),
                "district_id": row["district_id"],
                "lat": _float(row["latitude"]),
                "lon": _float(row["longitude"]),
                "active": bool(row["is_active"]),
                "src": _text(row["source_name"]),
                "source_id": row["source_id"],
                "external_id": _text(row["external_id"]),
            }
            for row in self.repo.store_catalog()
        ]

    def periods(self) -> list[dict[str, Any]]:
        return [
            {"id": row["period_id"], "name": _text(row["label"]), "type": _text(row["period_type"])}
            for row in self.repo.periods()
        ]

    def sources(self) -> list[dict[str, Any]]:
        return self._read("sources", lambda: [
            {"id": row["source_id"], "name": _text(row["name"]), "type": _text(row["source_type"])}
            for row in self.repo.sources()
        ])

    def manual_source_id(self) -> int:
        """Источник для наблюдений, введённых вручную или импортированных из CSV."""
        for source in self.sources():
            if source["type"] == "manual":
                return source["id"]
        raise StoreSearchError("В базе нет источника типа manual для ввода цен.")

    def search_source_id(self) -> int:
        return int(self.repo.ensure_search_source())

    # ---- цены ----------------------------------------------------------------------------

    def prices(self, product_id: int | None = None, district_id: int | None = None) -> list[dict[str, Any]]:
        filtered = product_id is not None or district_id is not None

        def fetch() -> list[dict[str, Any]]:
            rows = self.repo.list_prices(product_id=product_id, district_id=district_id, limit=2000)
            return [self._price(row) for row in rows]

        rows = self._read("prices", fetch, save=not filtered, fallback="prices")
        products, stores = self._context()
        rows = apply_prices(rows, self._active("price."), products, stores)
        return _filter_prices(rows, product_id, district_id, stores)

    def price(self, price_id: int) -> dict[str, Any] | None:
        row = self.repo.price(price_id)
        return self._price(row) if row else None

    @staticmethod
    def _price(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["price_id"],
            "product": row["product_id"],
            "store": row["store_id"],
            "period": row["period_id"],
            "price": float(row["price_value"]),
            "promo": bool(row["is_promotional"]),
            "date": _date_time(row["observed_at"]),
            "product_name": _text(row.get("product_name")),
            "store_name": _text(row.get("store_name")),
            "district": _text(row.get("district_name")),
            "period_name": _text(row.get("period_label")),
        }

    def save_price(self, values: dict[str, Any], price_id: int | None = None) -> int:
        args = {"values": dict(values), "price_id": price_id}
        base = self._base("prices", price_id, ("price", "promo", "date", "product", "store", "period"))
        return self._write("price.save", args, base, lambda: self._save_price_online(values, price_id))

    def _save_price_online(self, values: dict[str, Any], price_id: int | None) -> int:
        payload = {
            "product_id": values["product"],
            "store_id": values["store"],
            "period_id": values.get("period"),
            "source_id": self.manual_source_id(),
            "price_value": f"{float(values['price']):.2f}",
            "is_promotional": values["promo"],
            "observed_at": values["date"],
        }
        return int(self.repo.save_price(self.user_id, payload, price_id))

    def delete_price(self, price_id: int) -> None:
        """Физическое удаление наблюдения. Право и запись в аудит проверяет сервер."""
        args = {"price_id": price_id}
        base = self._base("prices", price_id, ("price", "product", "store", "date"))
        self._write("price.delete", args, base, lambda: self._delete_price_online(price_id))

    def _delete_price_online(self, price_id: int) -> int:
        self.repo.delete_price(self.user_id, price_id)
        return price_id

    def comparisons(self, product_id: int | None, district_id: int | None,
                    date_from=None, date_to=None) -> list[dict[str, Any]]:
        rows = self.repo.comparisons(product_id=product_id, district_id=district_id,
                                     date_from=_iso(date_from), date_to=_iso(date_to))
        return [
            {
                "store": _text(row["store_name"]),
                "store_id": int(row["store_id"]),
                "district": _text(row["district_name"]),
                "min": float(row["min_price"]),
                "max": float(row["max_price"]),
                "avg": float(row["avg_price"]),
                "n": int(row["observation_count"]),
                "product_name": _text(row["product_name"]),
            }
            for row in rows
        ]

    def save_report(self, name: str, product_id: int | None, district_id: int | None,
                    date_from=None, date_to=None) -> int:
        return int(self.repo.save_report(self.user_id, None, name, product_id, district_id,
                                         _iso(date_from), _iso(date_to)))

    def reports(self) -> list[dict[str, Any]]:
        return [
            {
                "id": row["report_id"],
                "name": _text(row["name"]),
                "by": self.login,
                "date": _date_time(row["created_at"])[:10],
                "period": _text(row["period_label"]),
                "period_id": row["period_id"],
                "product_id": row["product_id"],
                "district_id": row["district_id"],
                "date_from": _iso(row.get("date_from")),
                "date_to": _iso(row.get("date_to")),
            }
            for row in self.repo.reports(self.user_id)
        ]

    # ---- изменения справочников (API проверяет роль) -------------------------------------

    def save_product(self, values: dict[str, Any], product_id: int | None = None) -> int:
        args = {"values": dict(values), "product_id": product_id}
        base = self._base("products", product_id, ("name", "cat", "unit"))
        return self._write("product.save", args, base, lambda: self._save_product_online(values, product_id))

    def _save_product_online(self, values: dict[str, Any], product_id: int | None) -> int:
        payload = {"name": values["name"], "category": values["cat"], "unit": values["unit"], "rosstat_code": None}
        return int(self.repo.save_product(self.user_id, payload, product_id))

    def set_product_active(self, product_id: int, active: bool) -> None:
        args = {"product_id": product_id, "active": bool(active)}
        base = self._base("products", product_id, ("active",))
        self._write("product.active", args, base, lambda: self._set_product_active_online(product_id, active))

    def _set_product_active_online(self, product_id: int, active: bool) -> int:
        self.repo.set_product_active(self.user_id, product_id, active)
        return product_id

    def save_store(self, values: dict[str, Any], store_id: int | None = None) -> int:
        args = {"values": dict(values), "store_id": store_id}
        base = self._base("stores", store_id, STORE_FIELDS)
        return self._write("store.save", args, base, lambda: self._save_store_online(values, store_id))

    def _save_store_online(self, values: dict[str, Any], store_id: int | None) -> int:
        payload = {
            "district_id": values["district_id"],
            "source_id": values["source_id"],
            "name": values["name"],
            "address": values["address"],
            "latitude": values["latitude"],
            "longitude": values["longitude"],
            "external_id": values.get("external_id") or None,
        }
        return int(self.repo.save_store(self.user_id, payload, store_id))

    def set_store_active(self, store_id: int, active: bool) -> None:
        args = {"store_id": store_id, "active": bool(active)}
        base = self._base("stores", store_id, ("active",))
        self._write("store.active", args, base, lambda: self._set_store_active_online(store_id, active))

    def _set_store_active_online(self, store_id: int, active: bool) -> int:
        self.repo.set_store_active(self.user_id, store_id, active)
        return store_id

    def update_store_coordinates(self, store_id: int, latitude: float, longitude: float) -> None:
        args = {"store_id": store_id, "latitude": latitude, "longitude": longitude}
        base = self._base("stores", store_id, ("lat", "lon"))
        self._write("store.coords", args, base,
                    lambda: self._update_coords_online(store_id, latitude, longitude))

    def _update_coords_online(self, store_id: int, latitude: float, longitude: float) -> int:
        self.repo.update_store_coordinates(self.user_id, store_id, latitude, longitude)
        return store_id

    def search_stores(self, query: str, districts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result = self.repo.search_stores(query)
        self.last_search_meta = {'from_cache': result.from_cache, 'received_at': result.received_at}
        found = []
        for store in result.stores:
            address = _text(store["address"])
            district = next((d for d in districts if d["name"] and d["name"] in address), districts[0] if districts else None)
            found.append(
                {
                    "name": _text(store["name"]),
                    "addr": address,
                    "lat": store["latitude"],
                    "lon": store["longitude"],
                    "external_id": _text(store["external_id"]),
                    "source_id": int(store["source_id"]) if store.get("source_id") else None,
                    "district_id": district["id"] if district else None,
                    "district": district["name"] if district else "",
                }
            )
        return found

    # ---- пользователи, журнал --------------------------------------------------------------

    def audit(self, limit: int = 200) -> list[dict[str, Any]]:
        return [
            {
                "when": _date_time(row["created_at"]),
                "who": _text(row["login"]),
                "action": AUDIT_ACTIONS.get(_text(row["action_type"]), _text(row["action_type"])),
                "obj": f"{_text(row['entity_name'])} #{_text(row['entity_id'])}",
            }
            for row in self.repo.recent_audit(limit)
        ]

    def work_log(self, level: str | None = None, query: str | None = None, limit: int = 200) -> dict[str, Any]:
        """Записи журнала работы API от новых к старым. Фильтры применяет сервер."""
        return self.repo.work_log(level, query, limit)

    # ---- мастер импорта (пункты 1.5, 3.8, 4.7 SRS) ----------------------------------------

    def import_preview(self, path, mapping, delimiter, encoding="auto"):
        return self.client.import_preview(path, mapping, delimiter, encoding)

    def import_apply(self, path, mapping, delimiter, source_id, strict, encoding="auto"):
        return self.client.import_apply(path, mapping, delimiter, source_id, strict, encoding)

    def import_mappings(self):
        return self.client.list_import_mappings()

    def save_import_mapping(self, name, delimiter, mapping):
        return self.client.save_import_mapping(name, delimiter, mapping)

    def delete_import_mapping(self, mapping_id):
        return self.client.delete_import_mapping(mapping_id)

    # ---- двухфакторная защита ----------------------------------------------------------------

    def totp_status(self) -> dict[str, Any]:
        return self.client.totp_status()

    def totp_setup(self) -> dict[str, Any]:
        return self.client.totp_setup()

    def totp_confirm(self, code: str) -> dict[str, Any]:
        return self.client.totp_confirm(code)

    def totp_disable(self, code: str) -> dict[str, Any]:
        return self.client.totp_disable(code)

    def users(self) -> list[dict[str, Any]]:
        return [
            {
                "id": row["user_id"],
                "login": _text(row["login"]),
                "role": primary_role(_text(row["roles"])),
                "status": "активен" if row["is_active"] else "заблокирован",
                "active": bool(row["is_active"]),
            }
            for row in self.repo.users()
        ]

    def set_user_role(self, target_id: int, role: str) -> None:
        self.repo.set_user_role(self.user_id, target_id, role)

    def set_user_active(self, target_id: int, active: bool) -> None:
        self.repo.set_user_active(self.user_id, target_id, active)

    # ---- доступ и безопасность учётных записей (SRS 4.1, 4.2) ----------------------------

    # ---- внешние API (SRS 4.4) ------------------------------------------------------------

    def external_services(self) -> list[dict[str, Any]]:
        return self.repo.external_services()

    def save_external_service(self, code: str, values: dict[str, Any]) -> None:
        self.repo.save_external_service(code, values)

    def test_external_service(self, code: str) -> dict[str, Any]:
        return self.repo.test_external_service(code)

    def user_access(self, target_id: int) -> dict[str, Any]:
        return self.repo.user_access(target_id)

    def save_user_access(self, target_id: int, ip_rules: list[str], device_rules: list[str], full_name: str) -> None:
        self.repo.save_user_access(target_id, ip_rules, device_rules, full_name)

    def reset_user_password(self, target_id: int, password: str) -> None:
        self.repo.reset_user_password(target_id, password)

    def end_user_sessions(self, target_id: int) -> None:
        self.repo.end_user_sessions(target_id)

    # ---- файлы ----------------------------------------------------------------------------

    def import_csv(self, path: str | Path) -> dict[str, Any]:
        return self.client.upload_csv(self.manual_source_id(), path)

    def export_dataset(self, dataset: str, path: str | Path) -> None:
        """Серверная выгрузка products, stores или audit."""
        self.client.download_dataset(dataset, path)

    def export_prices_format(self, path: str | Path, fmt: str, columns: str = "",
                             date_from=None, date_to=None, delimiter: str = ";") -> int:
        """Выгрузка наблюдений: формат, колонки, период и разделитель выбирает пользователь."""
        return self.client.download_prices_format(path, fmt, {
            "limit": 2000, "columns": columns, "date_from": date_from, "date_to": date_to,
            "delimiter": delimiter,
        })

    def export_preview(self, filters: dict, columns: str, limit: int = 20):
        return self.client.export_preview(filters, columns, limit)

    def start_export_job(self, file_format: str, columns: str, filters: dict, related: bool, delimiter: str,
                         encoding: str = "utf-8-sig"):
        payload = {"format": file_format, "columns": columns, "delimiter": delimiter, "related": related,
                   "encoding": encoding}
        payload.update({key: value for key, value in filters.items() if value not in (None, "")})
        return self.client.create_export_job(payload)

    def export_schedules(self):
        return self.client.list_export_schedules()

    def save_export_schedule(self, values: dict):
        return self.client.save_export_schedule(values)

    def delete_export_schedule(self, schedule_id: int):
        return self.client.delete_export_schedule(schedule_id)

    def run_export_schedule(self, schedule_id: int):
        return self.client.run_export_schedule(schedule_id)

    def export_job_status(self, job_id: int):
        return self.client.export_job_status(job_id)

    def download_export_job(self, job_id: int, path: str | Path) -> None:
        self.client.download_export_job(job_id, path)

    def export_prices(self, path: str | Path) -> int:
        """Серверная выгрузка наблюдений цен (до 2000 строк). Период и разделитель — на клиенте."""
        return self.client.download_csv(path, {"limit": 2000})
