from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .repository import Repository

TWO_GIS_ITEMS_URL = "https://catalog.api.2gis.com/3.0/items"
TWO_GIS_TTL_SECONDS = 24 * 60 * 60
MAX_RESPONSE_BYTES = 2_000_000


class TwoGisApiError(RuntimeError):
    """A safe, user-facing error from the 2GIS search integration."""


@dataclass(frozen=True)
class StoreSearchResult:
    stores: tuple[dict[str, str | float | None], ...]
    from_cache: bool


def normalize_2gis_response(payload: dict) -> tuple[dict[str, str | float | None], ...]:
    meta = payload.get("meta")
    if not isinstance(meta, dict):
        raise TwoGisApiError("2ГИС вернул ответ без метаданных.")
    code = meta.get("code")
    if code not in (None, 200):
        raise TwoGisApiError(f"2ГИС вернул код ошибки {code}.")

    result = payload.get("result")
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise TwoGisApiError("В ответе 2ГИС отсутствует список результатов.")

    stores: list[dict[str, str | float | None]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            continue
        point = item.get("point")
        point = point if isinstance(point, dict) else {}
        latitude = _coordinate(point.get("lat"), -90, 90)
        longitude = _coordinate(point.get("lon"), -180, 180)
        stores.append(
            {
                "external_id": str(item["id"]),
                "name": str(item["name"]).strip()[:150],
                "address": str(
                    item.get("address_name")
                    or item.get("full_address_name")
                    or "Адрес не указан"
                ).strip()[:300],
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


class TwoGisService:
    def __init__(self, repository: Repository, api_key: str):
        self.repository = repository
        self.api_key = api_key.strip()

    def search_stores(
        self,
        query: str,
    ) -> StoreSearchResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise TwoGisApiError("Введите название магазина или вид торговли.")
        if len(normalized_query) > 120:
            raise TwoGisApiError("Запрос не должен быть длиннее 120 символов.")

        source_id = self.repository.ensure_two_gis_source()
        request_key = self._request_key(normalized_query)
        cached = self.repository.get_api_cache(source_id, request_key)
        if cached is not None:
            cached_body = cached["response_body"]
            if isinstance(cached_body, dict) and isinstance(
                cached_body.get("items"), list
            ):
                return StoreSearchResult(
                    tuple(cached_body["items"]),
                    from_cache=True,
                )

        if not self.api_key:
            raise TwoGisApiError(
                "Ключ 2ГИС не настроен. Добавьте TWOGIS_API_KEY в .env "
                "на API-сервере."
            )

        payload = self._request(normalized_query)
        stores = normalize_2gis_response(payload)
        cache_body = {"items": list(stores)}
        self.repository.store_api_cache(
            source_id,
            request_key,
            cache_body,
            TWO_GIS_TTL_SECONDS,
        )
        return StoreSearchResult(stores, from_cache=False)

    @staticmethod
    def _request_key(query: str) -> str:
        canonical = f"v2|{query.casefold()}|catalog"
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f"2gis:catalog:v2:{digest}"

    def _request(self, query: str) -> dict:
        parameters = urlencode(
            {
                "q": query,
                "locale": "ru_RU",
                "fields": "items.point,items.full_address_name",
                "key": self.api_key,
            }
        )
        request = Request(
            f"{TWO_GIS_ITEMS_URL}?{parameters}",
            headers={"User-Agent": "KomiPriceMonitor/1.0"},
        )
        try:
            with urlopen(request, timeout=15) as response:
                raw_body = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            try:
                error_body = error.read(16_384).decode("utf-8", errors="replace")
                error_payload = json.loads(error_body)
                meta = error_payload.get("meta", {})
                detail = (
                    meta.get("error", {}).get("message")
                    if isinstance(meta, dict)
                    and isinstance(meta.get("error"), dict)
                    else None
                )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                detail = None
            if detail and self.api_key:
                detail = str(detail).replace(self.api_key, "[ключ скрыт]")
            suffix = f" Подробность: {detail}" if detail else ""
            raise TwoGisApiError(
                f"Сервис 2ГИС вернул HTTP {error.code}.{suffix}"
            ) from None
        except URLError:
            raise TwoGisApiError(
                "Не удалось связаться с 2ГИС. Проверьте интернет-соединение."
            ) from None
        except TimeoutError:
            raise TwoGisApiError("2ГИС не ответил за 15 секунд.") from None

        if len(raw_body) > MAX_RESPONSE_BYTES:
            raise TwoGisApiError("Ответ 2ГИС превышает допустимый размер.")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise TwoGisApiError("2ГИС вернул ответ в неизвестном формате.") from None
        if not isinstance(payload, dict):
            raise TwoGisApiError("2ГИС вернул ответ в неизвестном формате.")
        return payload