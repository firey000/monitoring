"""Настройки внешних API (SRS 4.4 REC).

Значения берутся из таблицы external_service. Пустое поле адреса или ключа означает «взять из .env»
(совместимость с прежней настройкой). Ключ хранится зашифрованным (secret_box).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from . import config
from .external_api import DADATA_URL, GEOAPIFY_URL, NOMINATIM_DEFAULT_URL
from .secret_box import decrypt_value, encrypt_value

SERVICES = ('nominatim', 'geoapify', 'dadata')
SERVICE_TITLES = {'nominatim': 'OpenStreetMap Nominatim (поиск магазинов)',
                  'geoapify': 'Geoapify Places (магазины по категориям)',
                  'dadata': 'DaData (подсказки адресов, координаты)'}
TIMEOUT_RANGE = (1, 120)
RETRY_RANGE = (0, 5)
PROBE_QUERY = 'Сыктывкар'
PROBE_POINT = (61.6688, 50.8360)  # центр Сыктывкара: долгота, широта для фильтра Geoapify


@dataclass(frozen=True)
class ServiceConfig:
    code: str
    base_url: str
    api_key: str
    contact: str
    timeout: int
    retries: int
    enabled: bool


def _env_defaults(code: str) -> dict[str, Any]:
    if code == 'nominatim':
        return {'base_url': config.nominatim_url() or NOMINATIM_DEFAULT_URL, 'api_key': '',
                'contact': config.nominatim_contact()}
    if code == 'geoapify':
        return {'base_url': GEOAPIFY_URL, 'api_key': config.geoapify_api_key(), 'contact': ''}
    return {'base_url': DADATA_URL, 'api_key': config.dadata_api_key(), 'contact': ''}


def _rows(database) -> dict[str, dict[str, Any]]:
    with database.transaction() as connection:
        rows = connection.execute("SELECT * FROM external_service").fetchall()
    return {row['service_code']: row for row in rows}


def load_all(database) -> dict[str, ServiceConfig]:
    rows = _rows(database)
    result: dict[str, ServiceConfig] = {}
    for code in SERVICES:
        row = rows.get(code) or {}
        env = _env_defaults(code)
        secret = decrypt_value(row.get('api_key_secret') or '') if row.get('api_key_secret') else ''
        result[code] = ServiceConfig(
            code=code,
            base_url=(row.get('base_url') or '').strip() or env['base_url'],
            api_key=secret or env['api_key'],
            contact=(row.get('contact') or '').strip() or env['contact'],
            timeout=int(row.get('timeout_seconds') or 15),
            retries=int(row.get('retry_count') if row.get('retry_count') is not None else 2),
            enabled=bool(row.get('enabled', True)),
        )
    return result


def public_view(database) -> list[dict[str, Any]]:
    """Настройки без открытого ключа: администратор видит только, задан ли ключ."""
    rows = _rows(database)
    configs = load_all(database)
    items = []
    for code in SERVICES:
        row = rows.get(code) or {}
        cfg = configs[code]
        items.append({
            'service_code': code,
            'title': SERVICE_TITLES[code],
            'base_url': row.get('base_url') or '',
            'effective_url': cfg.base_url,
            'contact': row.get('contact') or '',
            'timeout_seconds': cfg.timeout,
            'retry_count': cfg.retries,
            'enabled': cfg.enabled,
            'key_set': bool(cfg.api_key),
            'key_source': 'база' if row.get('api_key_secret') else ('.env' if cfg.api_key else 'не задан'),
            'updated_at': row.get('updated_at'),
        })
    return items


def validate_url(value: str) -> str:
    text = value.strip()
    if not text:
        return ''
    parts = urlsplit(text)
    if parts.scheme not in {'http', 'https'} or not parts.netloc:
        raise ValueError('Адрес сервиса должен начинаться с https:// (или http:// для локального сервера).')
    if parts.scheme == 'http' and parts.hostname not in {'localhost', '127.0.0.1', '::1'}:
        raise ValueError('Для внешнего сервиса нужен https://.')
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('Адрес не должен содержать логин, пароль или параметры в строке адреса.')
    return text


def save(database, code: str, values: dict[str, Any], actor_id: int) -> None:
    if code not in SERVICES:
        raise ValueError('Неизвестный сервис.')
    base_url = validate_url(str(values.get('base_url') or ''))
    contact = str(values.get('contact') or '').strip()[:200]
    if code == 'nominatim' and contact and '@' not in contact:
        raise ValueError('Контакт для Nominatim — адрес e-mail (требование политики OSM).')
    try:
        timeout = int(values.get('timeout_seconds'))
        retries = int(values.get('retry_count'))
    except (TypeError, ValueError):
        raise ValueError('Таймаут и число повторов — целые числа.') from None
    if not TIMEOUT_RANGE[0] <= timeout <= TIMEOUT_RANGE[1]:
        raise ValueError('Таймаут: от 1 до 120 секунд.')
    if not RETRY_RANGE[0] <= retries <= RETRY_RANGE[1]:
        raise ValueError('Повторы: от 0 до 5.')
    enabled = bool(values.get('enabled', True))
    key = values.get('api_key')  # None — не менять; '' — удалить из базы; иначе новый ключ
    with database.transaction() as connection:
        current = connection.execute(
            'SELECT api_key_secret FROM external_service WHERE service_code = %s FOR UPDATE', (code,)
        ).fetchone()
        if current is None:
            raise ValueError('Сервис не найден.')
        secret = current['api_key_secret']
        if key is not None:
            key = str(key).strip()
            secret = encrypt_value(key, create_key=True) if key else ''
        connection.execute(
            """
            UPDATE external_service
            SET base_url = %s, api_key_secret = %s, contact = %s, timeout_seconds = %s,
                retry_count = %s, enabled = %s, updated_at = now(), updated_by = %s
            WHERE service_code = %s
            """,
            (base_url, secret, contact, timeout, retries, enabled, actor_id, code),
        )


def _probe_request(cfg: ServiceConfig) -> Request:
    if cfg.code == 'nominatim':
        url = cfg.base_url + '?' + urlencode({'q': PROBE_QUERY, 'format': 'json', 'limit': 1})
        return Request(url, headers={'User-Agent': f'KomiPriceMonitor/1.0 ({cfg.contact or "contact-not-set"})'})
    if cfg.code == 'geoapify':
        lon, lat = PROBE_POINT
        url = cfg.base_url + '?' + urlencode({
            'categories': 'commercial.supermarket', 'filter': f'circle:{lon},{lat},3000',
            'limit': 1, 'apiKey': cfg.api_key})
        return Request(url)
    body = json.dumps({'query': PROBE_QUERY, 'count': 1}).encode('utf-8')
    return Request(cfg.base_url, data=body, method='POST', headers={
        'Authorization': f'Token {cfg.api_key}', 'Content-Type': 'application/json', 'Accept': 'application/json'})


def probe(database, code: str) -> dict[str, Any]:
    """Тестовое подключение: один реальный запрос с учётом таймаута и повторов (SRS 4.4 REC)."""
    if code not in SERVICES:
        raise ValueError('Неизвестный сервис.')
    cfg = load_all(database)[code]
    if code != 'nominatim' and not cfg.api_key:
        return {'ok': False, 'status': None, 'ms': 0, 'message': 'Ключ не задан.'}
    if code == 'nominatim' and not cfg.contact:
        return {'ok': False, 'status': None, 'ms': 0, 'message': 'Не задан контакт для User-Agent.'}
    started = time.monotonic()
    attempts = cfg.retries + 1
    last = ''
    status = None
    for attempt in range(attempts):
        try:
            with urlopen(_probe_request(cfg), timeout=cfg.timeout) as response:
                status = response.status
                payload = json.loads(response.read(200_000) or b'null')
            ok = (isinstance(payload, list) if code == 'nominatim'
                  else isinstance(payload, dict))
            message = 'Подключение работает.' if ok else 'Сервис ответил в неожиданном формате.'
            return {'ok': ok, 'status': status, 'ms': int((time.monotonic() - started) * 1000), 'message': message}
        except HTTPError as error:
            status = error.code
            last = (f'HTTP {error.code}: проверьте ключ или дневной лимит.' if error.code in (401, 403)
                    else f'HTTP {error.code}.')
            if error.code < 500 and error.code != 429:
                break
        except (URLError, TimeoutError, OSError) as error:
            last = 'Сервис не ответил в срок.' if isinstance(error, TimeoutError) else 'Нет связи с сервисом.'
        if attempt + 1 < attempts:
            time.sleep(min(0.5 * (attempt + 1), 3))
    return {'ok': False, 'status': status, 'ms': int((time.monotonic() - started) * 1000), 'message': last}
