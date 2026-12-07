from __future__ import annotations

import os
import ipaddress
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parents[1]


class ConfigurationError(RuntimeError):
    """Raised when the local application configuration is incomplete."""


def database_url() -> str:
    load_dotenv(APP_DIR / ".env")
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise ConfigurationError(
            "Не задан DATABASE_URL. Создайте файл .env рядом с requirements.txt "
            "на API-сервере или при запуске команды обслуживания."
        )
    if not value.startswith(("postgresql://", "postgres://")):
        raise ConfigurationError(
            "DATABASE_URL должен начинаться с postgresql://."
        )
    return value


def nominatim_contact() -> str:
    """Контакт для User-Agent запросов к Nominatim (например, e-mail преподавателя)."""
    load_dotenv(APP_DIR / ".env")
    return os.getenv("NOMINATIM_CONTACT", "").strip()


def nominatim_url() -> str:
    """Адрес поиска Nominatim. Можно заменить на собственный экземпляр."""
    load_dotenv(APP_DIR / ".env")
    value = os.getenv("NOMINATIM_URL", "").strip()
    return value or "https://nominatim.openstreetmap.org/search"


def api_base_url() -> str:
    load_dotenv(APP_DIR / ".env")
    value = os.getenv(
        "API_BASE_URL", "http://127.0.0.1:8000/api/v1"
    ).strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigurationError(
            "API_BASE_URL должен быть адресом вида "
            "https://api.example.com/api/v1."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ConfigurationError(
            "API_BASE_URL не должен содержать логин, пароль, query-параметры "
            "или fragment."
        )
    if parsed.scheme == "http" and parsed.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise ConfigurationError(
            "Для удалённого API нужен HTTPS. HTTP разрешён только для "
            "локального сервера."
        )
    return value


def api_token_secret() -> str:
    load_dotenv(APP_DIR / ".env")
    value = os.getenv("API_TOKEN_SECRET", "").strip()
    if len(value) < 32:
        raise ConfigurationError(
            "Для API задайте API_TOKEN_SECRET длиной не менее 32 символов "
            "в .env на компьютере с сервером."
        )
    return value


def api_host() -> str:
    load_dotenv(APP_DIR / ".env")
    value = os.getenv("API_HOST", "127.0.0.1").strip() or "127.0.0.1"
    if value == "localhost":
        return value
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise ConfigurationError(
            "API_HOST должен быть localhost, 127.0.0.1 или ::1. "
            "Для внешнего доступа настройте HTTPS reverse proxy."
        ) from None
    if not address.is_loopback:
        raise ConfigurationError(
            "API_HOST может указывать только на loopback. Для внешнего доступа "
            "настройте HTTPS reverse proxy."
        )
    return value


def api_port() -> int:
    load_dotenv(APP_DIR / ".env")
    raw = os.getenv("API_PORT", "8000").strip()
    try:
        value = int(raw)
    except ValueError:
        raise ConfigurationError("API_PORT должен быть числом от 1 до 65535.") from None
    if not 1 <= value <= 65535:
        raise ConfigurationError("API_PORT должен быть числом от 1 до 65535.")
    return value

def geoapify_api_key() -> str:
    """Ключ Geoapify Places API (поиск объектов по категориям). Пусто — сервис отключён."""
    load_dotenv(APP_DIR / ".env")
    return os.getenv("GEOAPIFY_API_KEY", "").strip()


def dadata_api_key() -> str:
    """Ключ DaData (подсказки адресов). Пусто — сервис отключён. Хранится только на сервере API."""
    load_dotenv(APP_DIR / ".env")
    return os.getenv("DADATA_API_KEY", "").strip()
