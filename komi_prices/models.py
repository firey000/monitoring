"""Общие модели для сервера и клиента. Здесь нет зависимостей от PostgreSQL и argon2,
поэтому клиентское приложение (exe) может их импортировать без серверной части."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    user_id: int
    login: str
    full_name: str
    roles: frozenset[str]



class StoreSearchError(RuntimeError):
    """Безопасное для пользователя сообщение об ошибке поиска.

    kind: 'error' | 'rate_limited' | 'timeout' — попадает в журнал запросов (пункт 1.7 SRS).
    """

    def __init__(self, message: str = '', kind: str = 'error') -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class StoreSearchResult:
    stores: tuple[dict[str, str | float | None], ...]
    from_cache: bool
    received_at: str | None = None  # время получения ответа источника (пункт 1.8 SRS)


# Права ролей (SRS 1.2 REC). Совпадает с CHECK в sql/013_role_permissions.sql.
SECTION_PERMISSIONS = (
    'section.dashboard', 'section.products', 'section.stores', 'section.districts',
    'section.prices', 'section.compare', 'section.map', 'section.reports',
    'section.import', 'section.export', 'section.admin', 'section.audit',
    'section.logs', 'section.cache', 'section.store_search', 'section.trash',
)
ACTION_PERMISSIONS = (
    'catalog.edit', 'prices.edit', 'prices.delete', 'import.run', 'import.mappings',
    'export.dataset', 'store_search.run', 'cache.manage', 'logs.view', 'audit.view',
    'users.manage', 'roles.manage',
)
PERMISSION_KEYS = SECTION_PERMISSIONS + ACTION_PERMISSIONS
ROLE_NAMES = ('administrator', 'operator', 'analyst', 'viewer')
# Права, без которых администратор теряет доступ к управлению системой.
PROTECTED_ADMIN_PERMISSIONS = frozenset({'section.admin', 'users.manage', 'roles.manage'})
