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

    @property
    def is_admin(self) -> bool:
        return "administrator" in self.roles

    @property
    def can_edit_prices(self) -> bool:
        return bool(self.roles & {"administrator", "operator"})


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
