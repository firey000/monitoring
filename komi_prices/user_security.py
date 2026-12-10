"""Безопасность учётных записей (SRS 4.1 REC, 4.2 REC).

- ограничение входа по IP-сетям и по устройствам (правила в user_access_rule);
- список устройств, с которых пользователь входил (user_device);
- завершение всех сеансов и сброс пароля через версию токена (user_account.token_version).

Пароли и токены в журнал аудита не пишутся: только факт операции и её тип.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any

from argon2 import PasswordHasher
from psycopg.types.json import Jsonb

from .database import Database

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_IP_RULES = 50
password_hasher = PasswordHasher()


class UserSecurity:
    def __init__(self, database: Database):
        self.database = database

    # ---- сеанс ------------------------------------------------------------------------------

    def session_version(self, user_id: int) -> int | None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT token_version FROM user_account WHERE user_id = %s", (user_id,)
            ).fetchone()
        return int(row["token_version"]) if row else None

    def access_denied(self, user_id: int, client_ip: str, device_id: str) -> str | None:
        """Текст отказа, если вход с этого IP или устройства запрещён правилами. None — вход разрешён."""
        with self.database.transaction() as connection:
            rows = connection.execute(
                "SELECT rule_kind, rule_value FROM user_access_rule WHERE user_id = %s",
                (user_id,),
            ).fetchall()
        networks = [ipaddress.ip_network(r["rule_value"]) for r in rows if r["rule_kind"] == "ip"]
        devices = {r["rule_value"] for r in rows if r["rule_kind"] == "device"}
        if networks:
            try:
                address = ipaddress.ip_address(client_ip)
            except ValueError:
                address = None
            if address is None or not any(address in net for net in networks):
                return "Вход с этого IP-адреса запрещён администратором."
        if devices and device_id not in devices:
            return "Вход с этого устройства запрещён администратором."
        return None

    def record_device(self, user_id: int, device_id: str, client_ip: str) -> None:
        if not DEVICE_ID_RE.match(device_id or ""):
            return
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO user_device (user_id, device_id, last_ip)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, device_id)
                DO UPDATE SET last_ip = EXCLUDED.last_ip, last_seen = now()
                """,
                (user_id, device_id, client_ip[:64]),
            )

    # ---- управление администратором -------------------------------------------------------

    def access_settings(self, target_id: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            account = connection.execute(
                "SELECT user_id, login, full_name FROM user_account WHERE user_id = %s",
                (target_id,),
            ).fetchone()
            if account is None:
                raise ValueError("Пользователь не найден.")
            rules = connection.execute(
                "SELECT rule_kind, rule_value FROM user_access_rule WHERE user_id = %s ORDER BY rule_value",
                (target_id,),
            ).fetchall()
            devices = connection.execute(
                """
                SELECT device_id, last_ip, first_seen, last_seen
                FROM user_device WHERE user_id = %s ORDER BY last_seen DESC
                """,
                (target_id,),
            ).fetchall()
        ip_rules = [r["rule_value"] for r in rules if r["rule_kind"] == "ip"]
        device_rules = {r["rule_value"] for r in rules if r["rule_kind"] == "device"}
        return {
            "user_id": account["user_id"],
            "login": account["login"],
            "full_name": account["full_name"],
            "ip_rules": ip_rules,
            "device_rules": sorted(device_rules),
            "devices": [
                {
                    "device_id": d["device_id"],
                    "last_ip": d["last_ip"],
                    "last_seen": d["last_seen"],
                    "allowed": d["device_id"] in device_rules,
                }
                for d in devices
            ],
        }

    @staticmethod
    def normalize_networks(values: list[str]) -> list[str]:
        result: list[str] = []
        for raw in values:
            text = str(raw).strip()
            if not text:
                continue
            try:
                network = ipaddress.ip_network(text, strict=False)
            except ValueError:
                raise ValueError(f"«{text}» — не IP-адрес и не сеть в формате CIDR (например 192.168.1.0/24).") from None
            value = str(network)
            if value not in result:
                result.append(value)
        if len(result) > MAX_IP_RULES:
            raise ValueError(f"Не больше {MAX_IP_RULES} адресов или сетей.")
        return result

    @staticmethod
    def normalize_devices(values: list[str]) -> list[str]:
        result: list[str] = []
        for raw in values:
            text = str(raw).strip()
            if not DEVICE_ID_RE.match(text):
                raise ValueError("Некорректный идентификатор устройства.")
            if text not in result:
                result.append(text)
        return result

    def save_access(
        self,
        actor_id: int,
        target_id: int,
        ip_rules: list[str],
        device_rules: list[str],
        full_name: str | None = None,
    ) -> None:
        if actor_id == target_id:
            raise ValueError("Нельзя менять ограничения собственной учётной записи.")
        networks = self.normalize_networks(ip_rules)
        devices = self.normalize_devices(device_rules)
        name = None if full_name is None else full_name.strip()
        if name is not None and (not name or len(name) > 150):
            raise ValueError("Укажите имя длиной от 1 до 150 символов.")
        with self.database.transaction() as connection:
            exists = connection.execute(
                "SELECT 1 FROM user_account WHERE user_id = %s FOR UPDATE", (target_id,)
            ).fetchone()
            if exists is None:
                raise ValueError("Пользователь не найден.")
            if name is not None:
                connection.execute(
                    "UPDATE user_account SET full_name = %s WHERE user_id = %s", (name, target_id)
                )
            connection.execute("DELETE FROM user_access_rule WHERE user_id = %s", (target_id,))
            for value in networks:
                connection.execute(
                    "INSERT INTO user_access_rule (user_id, rule_kind, rule_value) VALUES (%s, 'ip', %s)",
                    (target_id, value),
                )
            for value in devices:
                connection.execute(
                    "INSERT INTO user_access_rule (user_id, rule_kind, rule_value) VALUES (%s, 'device', %s)",
                    (target_id, value),
                )
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'update', %s)
                """,
                (
                    actor_id,
                    target_id,
                    Jsonb({"action": "access_rules", "ip_rules": len(networks), "device_rules": len(devices)}),
                ),
            )

    def reset_password(self, actor_id: int, target_id: int, new_password: str) -> None:
        if actor_id == target_id:
            raise ValueError("Свой пароль меняйте через вход в учётную запись, не через управление пользователями.")
        if len(new_password or "") < 8:
            raise ValueError("Пароль должен содержать не менее 8 символов.")
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                UPDATE user_account
                SET password_hash = %s, token_version = token_version + 1
                WHERE user_id = %s
                RETURNING user_id
                """,
                (password_hasher.hash(new_password), target_id),
            ).fetchone()
            if row is None:
                raise ValueError("Пользователь не найден.")
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'update', %s)
                """,
                (actor_id, target_id, Jsonb({"action": "password_reset"})),
            )

    def end_sessions(self, actor_id: int, target_id: int) -> int:
        if actor_id == target_id:
            raise ValueError("Нельзя завершить собственные сеансы из этого окна.")
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                UPDATE user_account SET token_version = token_version + 1
                WHERE user_id = %s RETURNING token_version
                """,
                (target_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Пользователь не найден.")
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'update', %s)
                """,
                (actor_id, target_id, Jsonb({"action": "end_sessions"})),
            )
        return int(row["token_version"])
