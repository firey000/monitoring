from __future__ import annotations

from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from psycopg.types.json import Jsonb

from .database import Database


password_hasher = PasswordHasher()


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


class AuthService:
    def __init__(self, database: Database):
        self.database = database

    def user_by_id(self, user_id: int) -> User | None:
        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT
                    account.user_id,
                    account.login,
                    account.full_name,
                    account.is_active,
                    COALESCE(
                        array_agg(role.name) FILTER (WHERE role.name IS NOT NULL),
                        ARRAY[]::varchar[]
                    ) AS roles
                FROM user_account AS account
                LEFT JOIN user_role AS assignment
                    ON assignment.user_id = account.user_id
                LEFT JOIN role
                    ON role.role_id = assignment.role_id
                WHERE account.user_id = %s
                GROUP BY account.user_id
                """,
                (user_id,),
            ).fetchone()
        if row is None or not row["is_active"]:
            return None
        return User(
            user_id=row["user_id"],
            login=row["login"],
            full_name=row["full_name"],
            roles=frozenset(row["roles"]),
        )

    def register_viewer(
        self, login: str, password: str, full_name: str
    ) -> tuple[User | None, str | None]:
        normalized_login = login.strip()
        normalized_name = full_name.strip()
        if len(normalized_login) < 3 or len(normalized_login) > 60:
            return None, "Логин должен содержать от 3 до 60 символов."
        if not normalized_name or len(normalized_name) > 150:
            return None, "Укажите имя длиной не более 150 символов."
        if len(password) < 12:
            return None, "Пароль должен содержать не менее 12 символов."

        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO role (name, description)
                VALUES ('viewer', 'Просмотр данных')
                ON CONFLICT (name) DO NOTHING
                """
            )
            row = connection.execute(
                """
                INSERT INTO user_account (login, password_hash, full_name)
                VALUES (%s, %s, %s)
                RETURNING user_id
                """,
                (
                    normalized_login,
                    password_hasher.hash(password),
                    normalized_name,
                ),
            ).fetchone()
            user_id = int(row["user_id"])
            connection.execute(
                """
                INSERT INTO user_role (user_id, role_id)
                SELECT %s, role_id FROM role WHERE name = 'viewer'
                """,
                (user_id,),
            )
            connection.execute(
                """
                INSERT INTO audit_log
                    (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'insert', %s)
                """,
                (
                    user_id,
                    user_id,
                    Jsonb({"login": normalized_login, "role": "viewer"}),
                ),
            )
        return self.user_by_id(user_id), None

    def authenticate(self, login: str, password: str) -> tuple[User | None, str | None]:
        normalized_login = login.strip()
        if not normalized_login or not password:
            return None, "Введите логин и пароль."

        with self.database.transaction() as connection:
            row = connection.execute(
                """
                SELECT
                    account.user_id,
                    account.login,
                    account.full_name,
                    account.password_hash,
                    account.is_active,
                    COALESCE(
                        array_agg(role.name) FILTER (WHERE role.name IS NOT NULL),
                        ARRAY[]::varchar[]
                    ) AS roles
                FROM user_account AS account
                LEFT JOIN user_role AS assignment
                    ON assignment.user_id = account.user_id
                LEFT JOIN role
                    ON role.role_id = assignment.role_id
                WHERE account.login = %s
                GROUP BY account.user_id
                """,
                (normalized_login,),
            ).fetchone()

            valid_password = False
            if row and row["is_active"]:
                try:
                    valid_password = password_hasher.verify(
                        row["password_hash"], password
                    )
                except (VerifyMismatchError, VerificationError, InvalidHashError):
                    valid_password = False

            user_id = row["user_id"] if row else None
            connection.execute(
                """
                INSERT INTO audit_log
                    (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'login', %s)
                """,
                (
                    user_id,
                    user_id,
                    Jsonb(
                        {
                            "success": bool(valid_password),
                            "login": normalized_login,
                        }
                    ),
                ),
            )

            if not valid_password:
                return None, "Неверный логин или пароль."

            return (
                User(
                    user_id=row["user_id"],
                    login=row["login"],
                    full_name=row["full_name"],
                    roles=frozenset(row["roles"]),
                ),
                None,
            )

    def logout(self, user: User) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO audit_log
                    (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'logout', %s)
                """,
                (user.user_id, user.user_id, Jsonb({"success": True})),
            )