"""Пакетная загрузка магазинов из Geoapify Places в справочник магазинов.

Запускается администратором: через CLI (`python -m komi_prices.cli import-geo-stores`)
или операцией API `import_geoapify_stores`. Повторный запуск не создаёт дубликатов:
магазин уникален по паре «источник + внешний ID».
Атрибуция Geoapify и OpenStreetMap обязательна (условия Geoapify разрешают хранение
результатов с атрибуцией).
"""

from __future__ import annotations

from typing import Any

from .external_api import (
    GEOAPIFY_SOURCE_NAME,
    GEOAPIFY_SOURCE_URL,
    KOMI_CITY_CENTERS,
    GeoapifyPlacesService,
    StoreSearchError,
)
from .repository import Repository


class GeoImportError(RuntimeError):
    """Безопасное для пользователя сообщение о невозможности загрузки."""


def import_geoapify_stores(
    repository: Repository, api_key: str, user_id: int, timeout: int = 15, retries: int = 0
) -> dict[str, Any]:
    if not api_key:
        raise GeoImportError("Не задан GEOAPIFY_API_KEY в .env на сервере API.")
    districts = {row["name"]: row["district_id"] for row in repository.district_catalog()}
    service = GeoapifyPlacesService(repository, api_key, timeout=timeout, retries=retries)
    report: list[dict[str, Any]] = []
    total_added = 0
    total_skipped = 0
    for city, (latitude, longitude) in KOMI_CITY_CENTERS.items():
        district_id = districts.get(city)
        if district_id is None:
            report.append({"city": city, "added": 0, "skipped": 0, "status": "нет района в справочнике"})
            continue
        try:
            places = service.fetch_city_places(latitude, longitude)
        except StoreSearchError as error:
            raise GeoImportError(str(error)) from None
        rows = [
            {
                "district_id": district_id,
                "name": str(place["name"]),
                "address": str(place["address"]),
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "external_id": place["external_id"],
            }
            for place in places
            if len(str(place["name"]).strip()) >= 2
        ]
        added, skipped = repository.import_external_stores(
            user_id, GEOAPIFY_SOURCE_NAME, GEOAPIFY_SOURCE_URL, rows
        )
        total_added += added
        total_skipped += skipped
        report.append({"city": city, "added": added, "skipped": skipped, "status": "ok"})
    return {"added": total_added, "skipped": total_skipped, "cities": report}
