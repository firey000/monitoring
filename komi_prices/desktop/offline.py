"""Офлайн-режим и синхронизация (пункт 1.9 SRS, REC) и журнал уведомлений (пункт 1.11 SRS, REC).

На компьютере пользователя хранится файл SQLite с тремя таблицами:
- snapshot  — последние ответы API по справочникам и ценам (чтение без сети);
- outbox    — очередь изменений, которые не удалось отправить из-за потери связи;
- notification — журнал уведомлений.

PostgreSQL клиент не открывает: все данные меняются только через HTTP API.
Конфликт: при отправке из очереди поля записи сравниваются с её снимком на момент
правки (base). Если на сервере поля изменились, изменение не отправляется, а
пользователь выбирает «Моя версия» или «Версия сервера».
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..api_client import ApiClientError

# статусы элементов очереди
PENDING = "pending"      # ждёт отправки
CONFLICT = "conflict"    # ждёт решения пользователя
ERROR = "error"          # сервер отклонил, нужно действие пользователя
REJECTED = "rejected"    # отброшено пользователем (версия сервера принята)
DONE = "done"            # отправлено
ACTIVE = (PENDING, CONFLICT, ERROR)

STATUS_TEXT = {
    PENDING: "Ждёт отправки",
    CONFLICT: "Конфликт",
    ERROR: "Ошибка",
    REJECTED: "Отброшено",
    DONE: "Отправлено",
}

OP_TEXT = {
    "product.save": "Товар: сохранение",
    "product.active": "Товар: отключение или включение",
    "store.save": "Магазин: сохранение",
    "store.active": "Магазин: отключение или включение",
    "store.coords": "Магазин: координаты",
    "price.save": "Цена: сохранение",
    "price.delete": "Цена: удаление",
}

KIND_TEXT = {"ok": "Успех", "info": "Информация", "err": "Ошибка", "sync": "Синхронизация"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    key TEXT PRIMARY KEY,
    saved_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    op TEXT NOT NULL,
    args TEXT NOT NULL,
    base TEXT,
    label TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    server_value TEXT,
    force INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notification (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);
"""


def is_network_error(error: BaseException) -> bool:
    """Сбой связи: API не ответил (нет HTTP-кода). Ошибки сервера с кодом сюда не попадают."""
    return isinstance(error, ApiClientError) and error.status_code is None


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _default(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Cannot store {type(value).__name__}")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=_default)


def default_path(login: str) -> Path:
    """Файл офлайн-хранилища пользователя. Каталог можно задать переменной KOMI_OFFLINE_DIR."""
    base = os.environ.get("KOMI_OFFLINE_DIR") or (Path.home() / ".komi_prices")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in login)
    return Path(base) / f"offline_{safe}.sqlite3"


class Item(dict):
    """Элемент очереди: словарь с уже разобранными args/base/server_value; поля доступны и как атрибуты."""

    def __getattr__(self, name: str):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


class OfflineStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    # ---- снимки ответов API -----------------------------------------------------------

    def save_snapshot(self, key: str, rows: Any) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO snapshot (key, saved_at, payload) VALUES (?, ?, ?)",
            (key, _now(), _dumps(rows)),
        )
        self.con.commit()

    def snapshot(self, key: str) -> Any | None:
        row = self.con.execute("SELECT payload FROM snapshot WHERE key = ?", (key,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def snapshot_time(self, key: str) -> str | None:
        row = self.con.execute("SELECT saved_at FROM snapshot WHERE key = ?", (key,)).fetchone()
        return row["saved_at"] if row else None

    # ---- очередь изменений ------------------------------------------------------------

    def enqueue(self, op: str, args: dict[str, Any], base: dict[str, Any] | None, label: str) -> int:
        cur = self.con.execute(
            "INSERT INTO outbox (created_at, op, args, base, label, status) VALUES (?, ?, ?, ?, ?, ?)",
            (_now(), op, _dumps(args), _dumps(base) if base is not None else None, label, PENDING),
        )
        self.con.commit()
        return int(cur.lastrowid)

    @staticmethod
    def _item(row: sqlite3.Row) -> Item:
        return Item(
            id=row["id"],
            created_at=row["created_at"],
            op=row["op"],
            args=json.loads(row["args"]),
            base=json.loads(row["base"]) if row["base"] else None,
            label=row["label"],
            status=row["status"],
            status_text=STATUS_TEXT.get(row["status"], row["status"]),
            message=row["message"],
            server_value=json.loads(row["server_value"]) if row["server_value"] else None,
            force=bool(row["force"]),
        )

    def items(self, statuses: tuple[str, ...] = ACTIVE + (REJECTED, DONE)) -> list[Item]:
        marks = ",".join("?" for _ in statuses)
        rows = self.con.execute(
            f"SELECT * FROM outbox WHERE status IN ({marks}) ORDER BY id", statuses
        ).fetchall()
        return [self._item(row) for row in rows]

    def item(self, item_id: int) -> Item | None:
        row = self.con.execute("SELECT * FROM outbox WHERE id = ?", (item_id,)).fetchone()
        return self._item(row) if row else None

    def active(self) -> list[Item]:
        return self.items(ACTIVE)

    def counts(self) -> dict[str, int]:
        result = {PENDING: 0, CONFLICT: 0, ERROR: 0}
        for row in self.con.execute("SELECT status, COUNT(*) AS n FROM outbox GROUP BY status"):
            if row["status"] in result:
                result[row["status"]] = int(row["n"])
        return result

    def set_status(self, item_id: int, status: str, message: str = "",
                   server_value: Any = None) -> None:
        self.con.execute(
            "UPDATE outbox SET status = ?, message = ?, server_value = ? WHERE id = ?",
            (status, message, _dumps(server_value) if server_value is not None else None, item_id),
        )
        self.con.commit()

    def resolve(self, item_id: int, choice: str) -> None:
        """choice: 'mine' — отправить мою версию (force); 'server' — принять версию сервера."""
        if choice == "mine":
            self.con.execute(
                "UPDATE outbox SET status = ?, message = '', force = 1 WHERE id = ?", (PENDING, item_id)
            )
        elif choice == "server":
            self.con.execute(
                "UPDATE outbox SET status = ?, message = 'Принята версия сервера' WHERE id = ?",
                (REJECTED, item_id),
            )
        else:
            raise ValueError("Неизвестный выбор конфликта.")
        self.con.commit()

    def remove(self, item_id: int) -> None:
        """Удаляет элемент из очереди. Отправленное и отброшенное тоже можно убрать из списка."""
        self.con.execute("DELETE FROM outbox WHERE id = ? AND status <> ?", (item_id, PENDING))
        self.con.commit()

    # ---- журнал уведомлений (1.11) -----------------------------------------------------

    def notify(self, kind: str, text: str) -> None:
        self.con.execute(
            "INSERT INTO notification (created_at, kind, text) VALUES (?, ?, ?)", (_now(), kind, text)
        )
        self.con.commit()

    def notifications(self, kind: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        if kind:
            rows = self.con.execute(
                "SELECT * FROM notification WHERE kind = ? ORDER BY id DESC LIMIT ?", (kind, limit)
            ).fetchall()
        else:
            rows = self.con.execute(
                "SELECT * FROM notification ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_notifications(self) -> None:
        self.con.execute("DELETE FROM notification")
        self.con.commit()


# ---- наложение очереди на отображаемые данные -----------------------------------------------
# Пока изменение не отправлено, пользователь видит его в списках (как будто сохранено).
# Создания получают временный отрицательный id = -номер элемента очереди.


def apply_products(rows: list[dict[str, Any]], ops: list[Item]) -> list[dict[str, Any]]:
    rows = [dict(row) for row in rows]
    for item in ops:
        a = item.args
        if item.op == "product.save":
            values = a["values"]
            pid = a.get("product_id")
            if pid is None:
                rows.append({"id": -item.id, "name": values["name"], "cat": values["cat"],
                             "unit": values["unit"], "active": True, "sync_state": item.status})
            else:
                for row in rows:
                    if row["id"] == pid:
                        row.update(name=values["name"], cat=values["cat"], unit=values["unit"],
                                   sync_state=item.status)
        elif item.op == "product.active":
            for row in rows:
                if row["id"] == a["product_id"]:
                    row.update(active=bool(a["active"]), sync_state=item.status)
    return rows


def apply_stores(rows: list[dict[str, Any]], ops: list[Item], districts: list[dict[str, Any]],
                 sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [dict(row) for row in rows]
    dist_names = {d["id"]: d["name"] for d in districts}
    src_names = {s["id"]: s["name"] for s in sources}

    def fields(values: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": values["name"], "addr": values["address"],
            "district_id": values["district_id"], "district": dist_names.get(values["district_id"], ""),
            "source_id": values["source_id"], "src": src_names.get(values["source_id"], ""),
            "lat": values["latitude"], "lon": values["longitude"],
            "external_id": values.get("external_id") or "",
        }

    for item in ops:
        a = item.args
        if item.op == "store.save":
            sid = a.get("store_id")
            if sid is None:
                rows.append({"id": -item.id, "active": True, "sync_state": item.status, **fields(a["values"])})
            else:
                for row in rows:
                    if row["id"] == sid:
                        row.update(fields(a["values"]), sync_state=item.status)
        elif item.op == "store.active":
            for row in rows:
                if row["id"] == a["store_id"]:
                    row.update(active=bool(a["active"]), sync_state=item.status)
        elif item.op == "store.coords":
            for row in rows:
                if row["id"] == a["store_id"]:
                    row.update(lat=a["latitude"], lon=a["longitude"], sync_state=item.status)
    return rows


def apply_prices(rows: list[dict[str, Any]], ops: list[Item], products: list[dict[str, Any]],
                 stores: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [dict(row) for row in rows]
    prod_names = {p["id"]: p["name"] for p in products}
    store_info = {s["id"]: s for s in stores}
    for item in ops:
        a = item.args
        if item.op == "price.save":
            values = a["values"]
            pid = a.get("price_id")
            store = store_info.get(values["store"], {})
            fields = {
                "product": values["product"], "store": values["store"], "period": values.get("period"),
                "price": float(values["price"]), "promo": bool(values["promo"]),
                "date": str(values["date"])[:16].replace("T", " "),
                "product_name": prod_names.get(values["product"], ""),
                "store_name": store.get("name", ""), "district": store.get("district", ""),
                "period_name": "",
            }
            if pid is None:
                rows.append({"id": -item.id, "sync_state": item.status, **fields})
            else:
                for row in rows:
                    if row["id"] == pid:
                        row.update(fields, sync_state=item.status)
        elif item.op == "price.delete":
            rows = [row for row in rows if row["id"] != a["price_id"]]
    return rows


# ---- синхронизация ----------------------------------------------------------------------------

class _Wait(Exception):
    """Элемент зависит от записи, которая ещё не отправлена или ждёт решения."""


class _Broken(Exception):
    """Элемент зависит от записи, которая не будет создана."""


def _substitute(value: Any, tmp: dict[int, int], store: OfflineStore) -> Any:
    if isinstance(value, dict):
        return {k: _substitute(v, tmp, store) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, tmp, store) for v in value]
    if isinstance(value, int) and not isinstance(value, bool) and value < 0:
        if value in tmp:
            return tmp[value]
        dep = store.item(-value)
        if dep is not None and dep["status"] in ACTIVE:
            raise _Wait()
        raise _Broken()
    return value


def run_sync(gw: Any, store: OfflineStore) -> dict[str, int | bool]:
    """Отправляет очередь по порядку. Остановка при потере связи. Конфликты и ошибки ждут пользователя."""
    result: dict[str, int | bool] = {"sent": 0, "conflicts": 0, "errors": 0, "offline": False}
    try:
        gw.client.check_connection()
    except ApiClientError as error:
        if is_network_error(error):
            result["offline"] = True
            return result
        raise
    tmp: dict[int, int] = {}
    for item in store.items((PENDING,)):
        try:
            args = _substitute(item["args"], tmp, store)
        except _Wait:
            continue
        except _Broken:
            store.set_status(item["id"], ERROR, "Зависит от записи, которую не удалось создать.")
            result["errors"] += 1
            continue
        try:
            if item["base"] and not item["force"]:
                current = gw.current_record(item["op"], args)
                if item["op"] == "price.delete" and current is None:
                    store.set_status(item["id"], DONE, "Уже удалено на сервере.")
                    result["sent"] += 1
                    continue
                changed = {}
                if current is None:
                    changed = None
                else:
                    changed = {k: current.get(k) for k, v in item["base"].items() if current.get(k) != v}
                if changed is None or changed:
                    store.set_status(item["id"], CONFLICT,
                                     "Запись изменена на сервере." if changed else "Запись удалена на сервере.",
                                     server_value=current if current is not None else {})
                    result["conflicts"] += 1
                    continue
            real = gw.apply_online(item["op"], args)
        except ApiClientError as error:
            if is_network_error(error):
                result["offline"] = True
                return result
            store.set_status(item["id"], ERROR, str(error))
            result["errors"] += 1
            continue
        if item["op"] in ("product.save", "store.save", "price.save") and args.get(
                "product_id" if item["op"] == "product.save" else
                "store_id" if item["op"] == "store.save" else "price_id") is None:
            tmp[-item["id"]] = int(real)
        store.set_status(item["id"], DONE, "")
        result["sent"] += 1
    return result
