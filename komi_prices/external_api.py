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
import http.client
import logging
import json
import socket
import ssl
import threading
import time
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .models import StoreSearchError, StoreSearchResult
from .repository import Repository

NOMINATIM_DEFAULT_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_SOURCE_NAME = "OpenStreetMap Nominatim"
CACHE_TTL_SECONDS = 24 * 60 * 60
MAX_RESPONSE_BYTES = 2_000_000
MIN_REQUEST_INTERVAL_SECONDS = 1.0
# Ограничивающий прямоугольник Республики Коми: left, top, right, bottom (долгота/широта).
KOMI_VIEWBOX = "44.0,68.5,66.0,58.9"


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


def _utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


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
        timeout: int = 15,
        retries: int = 0,
    ) -> None:
        self.repository = repository
        self.timeout = timeout
        self.retries = retries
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
                received = cached.get("received_at")
                return StoreSearchResult(
                    tuple(body["items"]),
                    from_cache=True,
                    received_at=received.isoformat(timespec="seconds") if received else None,
                )

        started = time.monotonic()
        try:
            payload = self._request(normalized)
        except StoreSearchError as error:
            self._record("error" if error.kind == "error" else error.kind, started, str(error))
            raise
        self._record("ok", started, "")
        stores = normalize_nominatim_response(payload)
        self.repository.store_api_cache(
            source_id, request_key, {"items": list(stores)}, CACHE_TTL_SECONDS
        )
        return StoreSearchResult(
            stores, from_cache=False, received_at=_utc_now_iso()
        )

    def _record(self, outcome: str, started: float, message: str) -> None:
        """Фиксирует запрос к сервису в журнале (пункт 1.7 SRS). Сбой журнала не ломает поиск."""
        duration_ms = int((time.monotonic() - started) * 1000)
        logger = logging.getLogger("komi_prices.external")
        logger.info("Nominatim: %s за %d мс%s", outcome, duration_ms, f" — {message}" if message else "")
        try:
            self.repository.record_external_request(
                "nominatim", "search", outcome, duration_ms, message=message
            )
        except Exception:  # noqa: BLE001 — журнал вторичен
            logger.warning("Не удалось записать запрос Nominatim в журнал БД", exc_info=True)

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
            with _retry_open(lambda r, t: urlopen(r, timeout=t), request, self.timeout, self.retries) as response:
                raw_body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            if error.code == 429:
                raise StoreSearchError(
                    "Сервис поиска временно ограничил число запросов. Повторите через минуту.",
                    kind="rate_limited",
                ) from None
            raise StoreSearchError(
                f"Сервис поиска вернул HTTP {error.code}. Повторите запрос позже."
            ) from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise StoreSearchError(f"Сервис поиска не ответил за {self.timeout} секунд.", kind="timeout") from None
            raise StoreSearchError(
                "Не удалось связаться с сервисом поиска. Проверьте интернет-соединение."
            ) from None
        except TimeoutError:
            raise StoreSearchError(f"Сервис поиска не ответил за {self.timeout} секунд.", kind="timeout") from None
        if len(raw_body) > MAX_RESPONSE_BYTES:
            raise StoreSearchError("Ответ сервиса поиска превышает допустимый размер.")
        try:
            return json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreSearchError("Сервис поиска вернул ответ в неизвестном формате.") from None


# ---------------------------------------------------------------------------------------------
# Geoapify Places API: магазины по категориям вокруг городов Республики Коми.
# Places API ищет по категории и месту, а не по названию, поэтому название сверяется здесь.
# Атрибуция обязательна: © OpenStreetMap contributors и Geoapify (см. интерфейс поиска).
# ---------------------------------------------------------------------------------------------

GEOAPIFY_URL = "https://api.geoapify.com/v2/places"
GEOAPIFY_SOURCE_NAME = "Geoapify Places"
GEOAPIFY_SOURCE_URL = "https://www.geoapify.com"
GEOAPIFY_CATEGORIES = (
    "commercial.supermarket,commercial.convenience,commercial.discount_store,"
    "commercial.food_and_drink"
)
GEOAPIFY_RADIUS_METERS = 15_000
GEOAPIFY_LIMIT = 100
# Центры городов: (широта, долгота).
KOMI_CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Сыктывкар": (61.6688, 50.8358),
    "Ухта": (63.5667, 53.7000),
    "Воркута": (67.4988, 64.0000),
}
DUPLICATE_DISTANCE_METERS = 50.0


GEOAPIFY_BULK_TIMEOUT_SECONDS = 90


def _retry_open(opener, request: Request, timeout: float, retries: int):
    """Открывает запрос с повторами (SRS 4.4 REC). Повторяются сетевые сбои, таймауты, ответы 5xx и 429.
    Ошибки 4xx (например, неверный ключ) не повторяются. Исключение, как у urlopen, пробрасывается дальше."""
    attempt = 0
    while True:
        try:
            return opener(request, timeout)
        except HTTPError as error:
            if (error.code < 500 and error.code != 429) or attempt >= retries:
                raise
        except (URLError, TimeoutError, OSError):
            if attempt >= retries:
                raise
        attempt += 1
        time.sleep(min(0.5 * attempt, 3))


def _is_complete_json(buffer: bytearray) -> bool:
    try:
        json.loads(buffer.decode("utf-8"))
    except ValueError:
        return False
    return True


def _open_ipv4(request: Request, timeout: int) -> http.client.HTTPResponse:
    """Открывает HTTPS-запрос только по IPv4.

    На некоторых сетях IPv6 не пропускает большие ответы: тело обрывается, и запрос
    висит до таймаута. Ответ и ошибки такие же, как у urlopen.
    """
    parts = urlsplit(request.full_url)
    if parts.scheme != "https":
        return urlopen(request, timeout=timeout)
    host = parts.hostname or ""
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    try:
        address = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        raw_socket = socket.create_connection(address, timeout=timeout)
        sock = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=host)
    except OSError as error:
        raise URLError(error) from None
    headers = {"Host": host, "Connection": "close", **dict(request.headers)}
    head = f"GET {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
    try:
        sock.sendall(head.encode("latin-1"))
        response = http.client.HTTPResponse(sock, method="GET")
        response.begin()
    except OSError as error:
        sock.close()
        raise URLError(error) from None
    if response.status >= 400:
        code, reason, response_headers = response.status, response.reason, response.headers
        response.close()
        sock.close()
        raise HTTPError(request.full_url, code, reason, response_headers, None)
    return response


def _read_json_body(response: object) -> bytes:
    """Читает тело ответа по кускам и останавливается, как только JSON уже полный.

    Некоторые сети не доставляют завершающий кусок chunked-ответа, и обычное чтение
    висит до таймаута, хотя все данные уже пришли. Поэтому проверяем готовность JSON
    после каждого куска.
    """
    buffer = bytearray()
    while len(buffer) <= MAX_RESPONSE_BYTES:
        try:
            piece = response.read1(8192)
        except TimeoutError:
            break
        if not piece:
            break
        buffer.extend(piece)
        if piece.rstrip().endswith(b"}") and _is_complete_json(buffer):
            break
    return bytes(buffer[: MAX_RESPONSE_BYTES + 1])


class GeoapifyPlacesService:
    def __init__(
        self,
        repository: Repository,
        api_key: str,
        base_url: str = GEOAPIFY_URL,
        rate_limiter: RateLimiter | None = None,
        timeout: int = 15,
        retries: int = 0,
    ) -> None:
        self.repository = repository
        self.timeout = timeout
        self.retries = retries
        self.api_key = api_key
        self.base_url = base_url
        self.rate_limiter = rate_limiter or _RATE_LIMITER

    def search(self, query: str) -> tuple[dict[str, str | float | None], ...]:
        tokens = [
            token for token in query.casefold().split()
            if token not in {city.casefold() for city in KOMI_CITY_CENTERS}
        ]
        if not tokens:
            return ()
        source_id = self.repository.ensure_external_source(GEOAPIFY_SOURCE_NAME, GEOAPIFY_SOURCE_URL)
        found: list[dict[str, str | float | None]] = []
        seen: set[str] = set()
        for city, (latitude, longitude) in KOMI_CITY_CENTERS.items():
            places = self._places_for_city(source_id, city, latitude, longitude)
            for place in places:
                if place["external_id"] in seen:
                    continue
                name = str(place["name"]).casefold()
                if all(token in name for token in tokens):
                    seen.add(str(place["external_id"]))
                    found.append(place)
        return tuple(found)

    def _places_for_city(
        self, source_id: int, city: str, latitude: float, longitude: float
    ) -> tuple[dict[str, str | float | None], ...]:
        # Кешируется весь список мест города (не запрос), поэтому повторные поиски не тратят кредиты.
        request_key = f"geoapify:places:v1:{city}:{GEOAPIFY_CATEGORIES}:{GEOAPIFY_RADIUS_METERS}"
        cached = self.repository.get_api_cache(source_id, request_key)
        if cached is not None:
            body = cached["response_body"]
            if isinstance(body, dict) and isinstance(body.get("items"), list):
                return tuple(body["items"])
        payload = self._request(latitude, longitude)
        items = normalize_geoapify_response(payload)
        self.repository.store_api_cache(
            source_id, request_key, {"items": list(items)}, CACHE_TTL_SECONDS
        )
        return items

    def fetch_city_places(self, latitude: float, longitude: float) -> tuple[dict[str, str | float | None], ...]:
        """Все места категорий в радиусе вокруг точки, без кеша (для пакетной загрузки)."""
        return normalize_geoapify_response(
            self._request(latitude, longitude, limit=500, timeout=max(GEOAPIFY_BULK_TIMEOUT_SECONDS, self.timeout))
        )

    def _request(
        self, latitude: float, longitude: float, limit: int = GEOAPIFY_LIMIT, timeout: int | None = None
    ) -> object:
        parameters = urlencode(
            {
                "categories": GEOAPIFY_CATEGORIES,
                "filter": f"circle:{longitude},{latitude},{GEOAPIFY_RADIUS_METERS}",
                "bias": f"proximity:{longitude},{latitude}",
                "limit": limit,
                "apiKey": self.api_key,
            }
        )
        request = Request(
            f"{self.base_url}?{parameters}",
            headers={"Accept": "application/json", "User-Agent": "KomiPriceMonitor/1.0"},
        )
        self.rate_limiter.wait()
        try:
            timeout = self.timeout if timeout is None else timeout
            with _retry_open(_open_ipv4, request, timeout, self.retries) as response:
                raw_body = _read_json_body(response)
        except HTTPError as error:
            if error.code in (401, 403):
                # Ключ в сообщении не показываем: ошибка должна быть безопасной для пользователя.
                raise StoreSearchError(
                    "Сервис Geoapify отклонил ключ доступа. Проверьте GEOAPIFY_API_KEY на сервере."
                ) from None
            if error.code == 429:
                raise StoreSearchError(
                    "Лимит запросов Geoapify исчерпан. Повторите позже или проверьте тариф."
                ) from None
            raise StoreSearchError(
                f"Сервис Geoapify вернул HTTP {error.code}. Повторите запрос позже."
            ) from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise StoreSearchError(f"Сервис Geoapify не ответил за {timeout} секунд.") from None
            raise StoreSearchError("Не удалось связаться с сервисом Geoapify.") from None
        except TimeoutError:
            raise StoreSearchError(f"Сервис Geoapify не ответил за {timeout} секунд.") from None
        if len(raw_body) > MAX_RESPONSE_BYTES:
            raise StoreSearchError("Ответ Geoapify превышает допустимый размер.")
        try:
            return json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreSearchError("Geoapify вернул ответ в неизвестном формате.") from None


def normalize_geoapify_response(payload: object) -> tuple[dict[str, str | float | None], ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
        raise StoreSearchError("Geoapify вернул ответ в неизвестном формате.")
    places: list[dict[str, str | float | None]] = []
    for feature in payload["features"]:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        name = str(props.get("name") or "").strip()
        latitude = _coordinate(props.get("lat"), -90, 90)
        longitude = _coordinate(props.get("lon"), -180, 180)
        if latitude is None or longitude is None:
            coords = (feature.get("geometry") or {}).get("coordinates") or []
            if len(coords) == 2:
                longitude = _coordinate(coords[0], -180, 180)
                latitude = _coordinate(coords[1], -90, 90)
        if not name or latitude is None or longitude is None:
            continue
        place_id = str(props.get("place_id") or f"{latitude:.6f},{longitude:.6f}")
        address = str(props.get("formatted") or name).strip()
        places.append(
            {
                "external_id": f"geoapify/{place_id}",
                "name": name[:150],
                "address": address[:300],
                "latitude": latitude,
                "longitude": longitude,
            }
        )
    return tuple(places)


# ---------------------------------------------------------------------------------------------
# DaData: координаты адреса, если магазин добавлен без координат. Ключ — только на сервере.
# ---------------------------------------------------------------------------------------------

DADATA_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/address"
logger = logging.getLogger("komi_prices.external")


class DaDataAddressService:
    def __init__(self, api_key: str, base_url: str = DADATA_URL, timeout: int = 10, retries: int = 0) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.retries = retries

    def locate(self, address: str) -> tuple[float, float] | None:
        """Координаты первого подходящего адреса или None, если сервис ничего не нашёл."""
        body = json.dumps({"query": address.strip()[:300], "count": 1}).encode("utf-8")
        request = Request(
            self.base_url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Token {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with _retry_open(lambda r, t: urlopen(r, timeout=t), request, self.timeout, self.retries) as response:
                raw_body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            raise StoreSearchError(
                f"DaData вернул HTTP {error.code}. Проверьте DADATA_API_KEY и дневной лимит."
            ) from None
        except (URLError, TimeoutError):
            raise StoreSearchError("Не удалось связаться с DaData.") from None
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreSearchError("DaData вернул ответ в неизвестном формате.") from None
        suggestions = payload.get("suggestions") if isinstance(payload, dict) else None
        if not suggestions or not isinstance(suggestions[0], dict):
            return None
        data = suggestions[0].get("data") or {}
        latitude = _coordinate(data.get("geo_lat"), -90, 90)
        longitude = _coordinate(data.get("geo_lon"), -180, 180)
        if latitude is None or longitude is None:
            return None
        return latitude, longitude


# ---------------------------------------------------------------------------------------------
# Объединённый поиск: OSM Nominatim + Geoapify. Ошибка одного сервиса не прерывает поиск,
# если второй ответил. Дубликаты (одна точка в радиусе 50 м) не повторяются.
# ---------------------------------------------------------------------------------------------


def _distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * 6_371_000 * asin(sqrt(a))


def search_combined(
    repository: Repository,
    query: str,
    *,
    nominatim_url: str,
    contact: str,
    geoapify_key: str = "",
    geoapify_url: str = GEOAPIFY_URL,
    nominatim_timeout: int = 15,
    nominatim_retries: int = 0,
    geoapify_timeout: int = 15,
    geoapify_retries: int = 0,
) -> StoreSearchResult:
    normalized = query.strip()
    if len(normalized) < 2:
        raise StoreSearchError("Введите минимум 2 символа.")
    if len(normalized) > 120:
        raise StoreSearchError("Запрос не должен быть длиннее 120 символов.")

    items: list[dict[str, str | float | None]] = []
    nominatim_error: StoreSearchError | None = None
    # from_cache и дата относятся к основному источнику (Nominatim), пункт 1.8 SRS.
    nominatim_cached = False
    nominatim_received: str | None = None
    try:
        result = StoreSearchService(
            repository, nominatim_url, contact, timeout=nominatim_timeout, retries=nominatim_retries
        ).search_stores(normalized)
        nominatim_cached = result.from_cache
        nominatim_received = result.received_at
        nominatim_source = repository.ensure_search_source()
        for store in result.stores:
            items.append({**store, "source_id": nominatim_source, "provider": "nominatim"})
    except StoreSearchError as error:
        nominatim_error = error

    if geoapify_key:
        try:
            service = GeoapifyPlacesService(
                repository, geoapify_key, geoapify_url, timeout=geoapify_timeout, retries=geoapify_retries
            )
            geo_places = service.search(normalized)
            geo_source = repository.ensure_external_source(GEOAPIFY_SOURCE_NAME, GEOAPIFY_SOURCE_URL)
            for place in geo_places:
                duplicate = any(
                    _distance_meters(
                        float(place["latitude"]), float(place["longitude"]),
                        float(item["latitude"]), float(item["longitude"]),
                    ) < DUPLICATE_DISTANCE_METERS
                    for item in items
                )
                if not duplicate:
                    items.append({**place, "source_id": geo_source, "provider": "geoapify"})
        except StoreSearchError as error:
            # Геосервис вспомогательный: ошибку логируем без ключа и не показываем пользователю,
            # если основной поиск ответил.
            logger.warning("Geoapify: %s", error)
            if nominatim_error is None and not items:
                raise

    if not items and nominatim_error is not None:
        raise nominatim_error
    return StoreSearchResult(
        tuple(items), from_cache=nominatim_cached, received_at=nominatim_received
    )
