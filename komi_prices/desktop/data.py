"""Данные интерфейса. Словарь DB заполняется из API через шлюз (gateway.Gateway).

Страницы читают DB так же, как в макете. Изменения выполняются через шлюз, после чего
main.MainWindow.reload() снова загружает DB с сервера. Списки, недоступные роли, не запрашиваются.
"""

from __future__ import annotations

from typing import Any, Callable

from ..api_client import ApiClientError

ROLE_NAMES = {'administrator': 'Администратор', 'operator': 'Оператор',
              'analyst': 'Аналитик', 'viewer': 'Наблюдатель'}

DB: dict[str, list[dict[str, Any]]] = {
    'products': [], 'stores': [], 'districts': [], 'periods': [], 'prices': [],
    'users': [], 'audit': [], 'reports': [], 'sources': [],
}


def _safe(fn: Callable[[], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Ошибка API по одному разделу не должна ломать всю страницу: раздел остаётся пустым."""
    try:
        return fn()
    except ApiClientError:
        return []


def load(gw, role: str) -> None:
    """Загружает справочники. Журнал и пользователи — только для администратора."""
    DB['products'] = _safe(gw.products)
    DB['stores'] = _safe(gw.stores)
    DB['districts'] = _safe(gw.districts)
    DB['periods'] = _safe(gw.periods)
    DB['prices'] = _safe(lambda: gw.prices())
    DB['reports'] = _safe(gw.reports)
    DB['sources'] = _safe(gw.sources)
    if role == 'administrator':
        DB['users'] = _safe(gw.users)
        DB['audit'] = _safe(gw.audit)
    else:
        DB['users'] = []
        DB['audit'] = []
