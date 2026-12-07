"""Поиск торговых точек через OpenStreetMap Nominatim.

Правила публичного сервера Nominatim, которые соблюдает этот модуль:
- не более одного запроса в секунду от приложения (см. RateLimiter);
- обязательный идентифицирующий User-Agent (задаётся через NOMINATIM_CONTACT);
- результаты кешируются в таблице api_cache на 24 часа;
- источник данных указывается в интерфейсе: © OpenStreetMap contributors (ODbL).

Ограничение: лимит действует внутри одного процесса API-сервера. Запуск нескольких
процессов или серверов требует общего лимитера либо собственного экземпляра Nominatim.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .repository import Repository

NOMINATIM_DEFAULT_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_SOURCE_NAME = "OpenStreetMap Nominatim"
CACHE_TTL_SECONDS = 24 * 60 * 60
MAX_RESPONSE_BYTES = 2_000_000
MIN_REQUEST_INTERVAL_SECONDS = 1.0
# Ограничивающий прямоугольник Республики Коми: left, top, right, bottom (долгота/широта).
KOMI_VIEWBOX = "44.0,68.5,66.0,58.9"


class StoreSearchError(RuntimeError):
    """Безопасное для пользователя сообщение об ошибке поиска."""


@dataclass(frozen=True)
class StoreSearchResult:
    stores: tuple[dict[str, str | float | None], ...]
    from_cache: bool


class RateLimiter:
    """Не чаще одного запроса в заданный интервал внутри процесса (потокобезопасно)."""

    def __init__(self, interval_seconds: float) -> None:
        self.interval = interval_seconds
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            pause = self.interval - (time.monotonic() - self._last)
            if pause > 0:
                time.sleep(pause)
            self._last = time.monotonic()


_RATE_LIMITER = RateLimiter(MIN_REQUEST_INTERVAL_SECONDS)


def normalize_nominatim_response(payload: object) -> tuple[dict[str, str | float | None], ...]:
    if not isinstance(payload, list):
        raise StoreSearchError("Nominatim вернул ответ в неизвестном формате.")
    stores: list[dict[str, str | float | None]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        osm_type = str(item.get("osm_type") or "")
        osm_id = str(item.get("osm_id") or "")
        display_name = str(item.get("display_name") or "").strip()
        if not osm_type or not osm_id or not display_name:
            continue
        name = str(item.get("name") or display_name.split(",")[0]).strip()
        latitude = _coordinate(item.get("lat"), -90, 90)
        longitude = _coordinate(item.get("lon"), -180, 180)
        if latitude is None or longitude is None or not name:
            continue
        stores.append(
            {
                "external_id": f"{osm_type}/{osm_id}",
                "name": name[:150],
                "address": display_name[:300],
                "latitude": latitude,
                "longitude": longitude,
            }
        )
    return tuple(stores)


def _coordinate(value: object, minimum: float, maximum: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(number) or not minimum <= number <= maximum:
        return None
    return number


class StoreSearchService:
    def __init__(
        self,
        repository: Repository,
        base_url: str = NOMINATIM_DEFAULT_URL,
        contact: str = "",
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.repository = repository
        self.base_url = base_url
        self.user_agent = f"KomiPriceMonitor/1.0 ({contact.strip() or 'contact not set'})"
        self.rate_limiter = rate_limiter or _RATE_LIMITER

    def search_stores(self, query: str) -> StoreSearchResult:
        normalized = query.strip()
        if len(normalized) < 2:
            raise StoreSearchError("Введите минимум 2 символа.")
        if len(normalized) > 120:
            raise StoreSearchError("Запрос не должен быть длиннее 120 символов.")

        source_id = self.repository.ensure_search_source()
        request_key = self._request_key(normalized)
        cached = self.repository.get_api_cache(source_id, request_key)
        if cached is not None:
            body = cached["response_body"]
            if isinstance(body, dict) and isinstance(body.get("items"), list):
                return StoreSearchResult(tuple(body["items"]), from_cache=True)

        payload = self._request(normalized)
        stores = normalize_nominatim_response(payload)
        self.repository.store_api_cache(
            source_id, request_key, {"items": list(stores)}, CACHE_TTL_SECONDS
        )
        return StoreSearchResult(stores, from_cache=False)

    @staticmethod
    def _request_key(query: str) -> str:
        canonical = f"nominatim-v1|{query.casefold()}|komi"
        return "nominatim:search:v1:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _request(self, query: str) -> object:
        parameters = urlencode(
            {
                "q": f"{query}, Республика Коми",
                "format": "jsonv2",
                "limit": 10,
                "addressdetails": 0,
                "accept-language": "ru",
                "viewbox": KOMI_VIEWBOX,
                "bounded": 1,
            }
        )
        request = Request(
            f"{self.base_url}?{parameters}",
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
        )
        self.rate_limiter.wait()
        try:
            with urlopen(request, timeout=15) as response:
                raw_body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            if error.code == 429:
                raise StoreSearchError(
                    "Сервис поиска временно ограничил число запросов. Повторите через минуту."
                ) from None
            raise StoreSearchError(
                f"Сервис поиска вернул HTTP {error.code}. Повторите запрос позже."
            ) from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise StoreSearchError("Сервис поиска не ответил за 15 секунд.") from None
            raise StoreSearchError(
                "Не удалось связаться с сервисом поиска. Проверьте интернет-соединение."
            ) from None
        except TimeoutError:
            raise StoreSearchError("Сервис поиска не ответил за 15 секунд.") from None
        if len(raw_body) > MAX_RESPONSE_BYTES:
            raise StoreSearchError("Ответ сервиса поиска превышает допустимый размер.")
        try:
            return json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreSearchError("Сервис поиска вернул ответ в неизвестном формате.") from None
