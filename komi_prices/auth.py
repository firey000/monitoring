from __future__ import annotations


from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from psycopg.types.json import Jsonb

from .database import Database
from .models import User
from . import totp
from .secret_box import decrypt_value, encrypt_value


def _open_totp(value: str | None) -> str | None:
    """Секрет TOTP хранится зашифрованным (SRS 5.2 REC); старые открытые значения читаются как есть."""
    return decrypt_value(value) if value else value

TOTP_REQUIRED = "totp_required"  # код ошибки: пароль верен, нужен код из приложения 2FA


password_hasher = PasswordHasher()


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
        if len(password) < 8:
            return None, "Пароль должен содержать не менее 8 символов."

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

    def authenticate(self, login: str, password: str, totp_code: str | None = None) -> tuple[User | None, str | None]:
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
                    account.totp_secret,
                    account.totp_enabled,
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

            totp_ok = True
            if valid_password and row["totp_enabled"]:
                totp_ok = totp.verify(_open_totp(row["totp_secret"]), totp_code)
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
                            "success": bool(valid_password and totp_ok),
                            "login": normalized_login,
                        }
                    ),
                ),
            )

            if not valid_password:
                return None, "Неверный логин или пароль."
            if row["totp_enabled"] and not totp_code:
                return None, TOTP_REQUIRED
            if not totp_ok:
                return None, "Неверный код из приложения 2FA."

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

    # ---- двухфакторная защита (TOTP) ----------------------------------------------------------

    def totp_status(self, user_id: int) -> dict:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT totp_enabled, totp_secret IS NOT NULL AS has_secret "
                "FROM user_account WHERE user_id = %s",
                (user_id,),
            ).fetchone()
        enabled = bool(row and row["totp_enabled"])
        return {"enabled": enabled, "pending": bool(row and row["has_secret"] and not enabled)}

    def begin_totp_setup(self, user: User) -> tuple[str, str] | None:
        """Создаёт новый секрет, пока 2FA не включена. Возвращает (секрет, адрес для QR) или None, если 2FA уже включена."""
        secret = totp.new_secret()
        with self.database.transaction() as connection:
            row = connection.execute(
                "UPDATE user_account SET totp_secret = %s "
                "WHERE user_id = %s AND NOT totp_enabled RETURNING user_id",
                (encrypt_value(secret), user.user_id),
            ).fetchone()
        if row is None:
            return None
        return secret, totp.otpauth_uri(user.login, secret)

    def confirm_totp(self, user: User, code: str) -> str | None:
        """Включает 2FA после проверки первого кода. Возвращает текст ошибки или None."""
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT totp_secret, totp_enabled FROM user_account WHERE user_id = %s FOR UPDATE",
                (user.user_id,),
            ).fetchone()
            if row is None or row["totp_enabled"]:
                return "2FA уже включена или не создана."
            if not row["totp_secret"]:
                return "Сначала создайте ключ 2FA."
            if not totp.verify(_open_totp(row["totp_secret"]), code):
                return "Неверный код. Проверьте время на телефоне и попробуйте снова."
            connection.execute(
                "UPDATE user_account SET totp_enabled = TRUE WHERE user_id = %s", (user.user_id,)
            )
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'update', %s)
                """,
                (user.user_id, user.user_id, Jsonb({"totp": "enabled"})),
            )
        return None

    def disable_totp(self, user: User, code: str) -> str | None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT totp_secret, totp_enabled FROM user_account WHERE user_id = %s FOR UPDATE",
                (user.user_id,),
            ).fetchone()
            if row is None or not row["totp_enabled"]:
                return "2FA не включена."
            if not totp.verify(_open_totp(row["totp_secret"]), code):
                return "Неверный код из приложения 2FA."
            connection.execute(
                "UPDATE user_account SET totp_enabled = FALSE, totp_secret = NULL WHERE user_id = %s",
                (user.user_id,),
            )
            connection.execute(
                """
                INSERT INTO audit_log (user_id, entity_name, entity_id, action_type, new_data)
                VALUES (%s, 'user_account', %s, 'update', %s)
                """,
                (user.user_id, user.user_id, Jsonb({"totp": "disabled"})),
            )
        return None
