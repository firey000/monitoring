"""Шлюз между страницами интерфейса и HTTP API.

Страницы не обращаются к базе и не знают о формате API: шлюз переводит ответы сервера
в простые словари и обратно. Все изменения данных выполняются только через API.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..api_client import ApiClient, RemoteRepository
from ..models import StoreSearchError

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
        return [
            {"id": row["district_id"], "name": _text(row["name"]), "type": _text(row["district_type"])}
            for row in self.repo.district_catalog()
        ]

    def stores(self) -> list[dict[str, Any]]:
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
        return [
            {"id": row["source_id"], "name": _text(row["name"]), "type": _text(row["source_type"])}
            for row in self.repo.sources()
        ]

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
        rows = self.repo.list_prices(product_id=product_id, district_id=district_id, limit=2000)
        return [self._price(row) for row in rows]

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
        payload = {
            "product_id": values["product"],
            "store_id": values["store"],
            "period_id": values.get("period"),
            "source_id": self.manual_source_id(),
            "price_value": f"{values['price']:.2f}",
            "is_promotional": values["promo"],
            "observed_at": values["date"],
        }
        return int(self.repo.save_price(self.user_id, payload, price_id))

    def delete_price(self, price_id: int) -> None:
        """Физическое удаление наблюдения. Право и запись в аудит проверяет сервер."""
        self.repo.delete_price(self.user_id, price_id)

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

    def save_product(self, values: dict[str, Any], product_id: int | None = None) -> None:
        payload = {"name": values["name"], "category": values["cat"], "unit": values["unit"], "rosstat_code": None}
        self.repo.save_product(self.user_id, payload, product_id)

    def set_product_active(self, product_id: int, active: bool) -> None:
        self.repo.set_product_active(self.user_id, product_id, active)

    def save_store(self, values: dict[str, Any], store_id: int | None = None) -> None:
        payload = {
            "district_id": values["district_id"],
            "source_id": values["source_id"],
            "name": values["name"],
            "address": values["address"],
            "latitude": values["latitude"],
            "longitude": values["longitude"],
            "external_id": values.get("external_id") or None,
        }
        self.repo.save_store(self.user_id, payload, store_id)

    def set_store_active(self, store_id: int, active: bool) -> None:
        self.repo.set_store_active(self.user_id, store_id, active)

    def update_store_coordinates(self, store_id: int, latitude: float, longitude: float) -> None:
        self.repo.update_store_coordinates(self.user_id, store_id, latitude, longitude)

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

    def import_preview(self, path, mapping, delimiter):
        return self.client.import_preview(path, mapping, delimiter)

    def import_apply(self, path, mapping, delimiter, source_id, strict):
        return self.client.import_apply(path, mapping, delimiter, source_id, strict)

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

    def start_export_job(self, file_format: str, columns: str, filters: dict, related: bool, delimiter: str):
        payload = {"format": file_format, "columns": columns, "delimiter": delimiter, "related": related}
        payload.update({key: value for key, value in filters.items() if value not in (None, "")})
        return self.client.create_export_job(payload)

    def export_job_status(self, job_id: int):
        return self.client.export_job_status(job_id)

    def download_export_job(self, job_id: int, path: str | Path) -> None:
        self.client.download_export_job(job_id, path)

    def export_prices(self, path: str | Path) -> int:
        """Серверная выгрузка наблюдений цен (до 2000 строк). Период и разделитель — на клиенте."""
        return self.client.download_csv(path, {"limit": 2000})
