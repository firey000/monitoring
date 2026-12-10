from __future__ import annotations

import argparse
from getpass import getpass

from argon2 import PasswordHasher
from psycopg.types.json import Jsonb

from .config import database_url
from .database import Database


def _new_password() -> str:
    first = getpass("Новый пароль (не менее 8 символов): ")
    second = getpass("Повторите пароль: ")
    if len(first) < 8:
        raise SystemExit("Пароль должен содержать не менее 8 символов.")
    if first != second:
        raise SystemExit("Пароли не совпали.")
    return first


def db_check() -> None:
    database = Database(database_url())
    database.check_connection()
    missing = database.missing_tables()
    if missing:
        print("Подключение есть, но схема проекта не найдена.")
        print("Отсутствуют таблицы: " + ", ".join(sorted(missing)))
        raise SystemExit(1)
    print("Подключение к PostgreSQL и обязательные таблицы проверены.")


def create_admin() -> None:
    database = Database(database_url())
    database.verify_schema()
    login = input("Логин администратора [admin]: ").strip() or "admin"
    full_name = input("Имя для отображения [Администратор]: ").strip()
    full_name = full_name or "Администратор"
    password = _new_password()

    with database.transaction() as connection:
        existing = connection.execute(
            "SELECT user_id FROM user_account WHERE login = %s", (login,)
        ).fetchone()
        if existing:
            raise SystemExit(
                "Такой логин уже существует. Для смены пароля используйте "
                "`python -m komi_prices.cli reset-password <логин>`."
            )

        for role_name, description in (
            ("administrator", "Полный доступ к системе"),
            ("operator", "Импорт и редактирование цен"),
            ("analyst", "Сравнение цен и отчёты"),
            ("viewer", "Просмотр данных"),
        ):
            connection.execute(
                """
                INSERT INTO role (name, description)
                VALUES (%s, %s)
                ON CONFLICT (name) DO NOTHING
                """,
                (role_name, description),
            )

        user_row = connection.execute(
            """
            INSERT INTO user_account (login, password_hash, full_name)
            VALUES (%s, %s, %s)
            RETURNING user_id
            """,
            (login, PasswordHasher().hash(password), full_name),
        ).fetchone()
        connection.execute(
            """
            INSERT INTO user_role (user_id, role_id)
            SELECT %s, role_id FROM role WHERE name = 'administrator'
            ON CONFLICT DO NOTHING
            """,
            (user_row["user_id"],),
        )
        connection.execute(
            """
            INSERT INTO audit_log
                (user_id, entity_name, entity_id, action_type, new_data)
            VALUES (%s, 'user_account', %s, 'insert', %s)
            """,
            (
                user_row["user_id"],
                user_row["user_id"],
                Jsonb({"login": login, "role": "administrator"}),
            ),
        )

    print(f"Создана учётная запись администратора «{login}».")


def create_user(role_name: str) -> None:
    database = Database(database_url())
    database.verify_schema()
    login = input("Логин: ").strip()
    full_name = input("Имя для отображения: ").strip()
    if len(login) < 3 or not full_name:
        raise SystemExit("Укажите логин длиной не менее 3 символов и имя.")
    password = _new_password()

    with database.transaction() as connection:
        role = connection.execute(
            "SELECT role_id FROM role WHERE name = %s", (role_name,)
        ).fetchone()
        if role is None:
            raise SystemExit(
                "Роли ещё не созданы. Сначала выполните create-admin."
            )
        existing = connection.execute(
            "SELECT 1 FROM user_account WHERE login = %s", (login,)
        ).fetchone()
        if existing:
            raise SystemExit(f"Логин «{login}» уже занят.")

        user_row = connection.execute(
            """
            INSERT INTO user_account (login, password_hash, full_name)
            VALUES (%s, %s, %s)
            RETURNING user_id
            """,
            (login, PasswordHasher().hash(password), full_name),
        ).fetchone()
        connection.execute(
            "INSERT INTO user_role (user_id, role_id) VALUES (%s, %s)",
            (user_row["user_id"], role["role_id"]),
        )
        connection.execute(
            """
            INSERT INTO audit_log
                (user_id, entity_name, entity_id, action_type, new_data)
            VALUES (%s, 'user_account', %s, 'insert', %s)
            """,
            (
                user_row["user_id"],
                user_row["user_id"],
                Jsonb({"login": login, "role": role_name}),
            ),
        )
    print(f"Создан пользователь «{login}» с ролью «{role_name}».")


def reset_password(login: str) -> None:
    database = Database(database_url())
    database.verify_schema()
    password = _new_password()
    with database.transaction() as connection:
        row = connection.execute(
            """
            UPDATE user_account
            SET password_hash = %s
            WHERE login = %s
            RETURNING user_id
            """,
            (PasswordHasher().hash(password), login),
        ).fetchone()
        if row is None:
            raise SystemExit(f"Пользователь «{login}» не найден.")
        connection.execute(
            """
            INSERT INTO audit_log
                (user_id, entity_name, entity_id, action_type, new_data)
            VALUES (%s, 'user_account', %s, 'update', %s)
            """,
            (row["user_id"], row["user_id"], Jsonb({"password_reset": True})),
        )
    print(f"Пароль пользователя «{login}» обновлён.")


def import_geo_stores(login: str) -> None:
    from .config import geoapify_api_key
    from .geo_import import GeoImportError, import_geoapify_stores
    from .repository import Repository

    database = Database(database_url())
    database.verify_schema()
    with database.transaction() as connection:
        row = connection.execute(
            "SELECT user_id FROM user_account WHERE login = %s AND is_active", (login,)
        ).fetchone()
    if row is None:
        raise SystemExit(f"Активный пользователь «{login}» не найден.")
    try:
        report = import_geoapify_stores(Repository(database), geoapify_api_key(), row["user_id"])
    except GeoImportError as error:
        raise SystemExit(str(error))
    for item in report["cities"]:
        print(f"{item['city']}: добавлено {item['added']}, уже были {item['skipped']} ({item['status']})")
    print(f"Итого: добавлено {report['added']}, пропущено как дубликаты {report['skipped']}.")


def import_products_csv(login: str, path: str) -> None:
    from .product_csv import import_product_csv
    from .repository import Repository

    database = Database(database_url())
    database.verify_schema()
    with database.transaction() as connection:
        row = connection.execute(
            "SELECT user_id FROM user_account WHERE login = %s AND is_active", (login,)
        ).fetchone()
    if row is None:
        raise SystemExit(f"Активный пользователь «{login}» не найден.")
    try:
        report = import_product_csv(Repository(database), row["user_id"], path)
    except FileNotFoundError:
        raise SystemExit(f"Файл «{path}» не найден.")
    for error in report["errors"]:
        print("Ошибка:", error)
    print(f"Добавлено: {report['added']}, пропущено как дубликаты: {report['skipped']}.")


def import_stores_csv(login: str, path: str) -> None:
    from .repository import Repository
    from .store_csv import import_store_csv

    database = Database(database_url())
    database.verify_schema()
    with database.transaction() as connection:
        row = connection.execute(
            "SELECT user_id FROM user_account WHERE login = %s AND is_active", (login,)
        ).fetchone()
    if row is None:
        raise SystemExit(f"Активный пользователь «{login}» не найден.")
    try:
        report = import_store_csv(Repository(database), row["user_id"], path)
    except FileNotFoundError:
        raise SystemExit(f"Файл «{path}» не найден.")
    for error in report["errors"]:
        print("Ошибка:", error)
    print(f"Добавлено: {report['added']}, пропущено как дубликаты: {report['skipped']}.")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m komi_prices.cli",
        description="Утилиты настройки приложения «Мониторинг цен Коми».",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("db-check", help="проверить подключение и таблицы")
    commands.add_parser("create-admin", help="создать администратора")
    create = commands.add_parser(
        "create-user", help="создать оператора, аналитика или пользователя для просмотра"
    )
    create.add_argument(
        "--role",
        choices=("operator", "analyst", "viewer"),
        default="viewer",
        help="роль новой учётной записи (по умолчанию viewer)",
    )
    geo = commands.add_parser(
        "import-geo-stores",
        help="загрузить магазины из Geoapify Places в справочник (нужен GEOAPIFY_API_KEY)",
    )
    geo.add_argument("login", help="логин администратора, от имени которого пишется аудит")
    csv_stores = commands.add_parser(
        "import-stores-csv", help="загрузить магазины из CSV (разделитель «;», UTF-8)"
    )
    csv_stores.add_argument("login", help="логин администратора")
    csv_stores.add_argument("path", help="путь к CSV-файлу")
    csv_products = commands.add_parser(
        "import-products-csv", help="загрузить товары из CSV (разделитель «;», UTF-8)"
    )
    csv_products.add_argument("login", help="логин администратора")
    csv_products.add_argument("path", help="путь к CSV-файлу")
    reset = commands.add_parser("reset-password", help="сменить пароль")
    reset.add_argument("login", help="логин существующего пользователя")
    enc = commands.add_parser("encrypt-env", help="зашифровать секреты в .env (SRS 5.1): DATABASE_URL, API_TOKEN_SECRET, ключи API")
    enc.add_argument("--env", default=None, help="путь к .env (по умолчанию корневой .env проекта)")
    enc.add_argument("--create-key", action="store_true", help="создать мастер-ключ, если его ещё нет")
    commands.add_parser("encrypt-totp", help="зашифровать открытые секреты 2FA в базе (SRS 5.2)")
    commands.add_parser("decrypt-totp", help="расшифровать секреты 2FA (только перед откатом миграции 017)")
    commands.add_parser("migrate-status", help="показать версии схемы и применённость миграций")
    commands.add_parser("migrate", help="применить недостающие миграции (sql/)")
    down = commands.add_parser("migrate-down", help="откатить миграции новее указанной версии (sql/down/)")
    down.add_argument("version", type=int, help="версия, до которой откатить (например 6)")
    commands.add_parser("backup-full", help="полная копия базы (pg_dump) в KOMI_BACKUP_DIR или backups/")
    diff = commands.add_parser("backup-diff", help="дифференциальная копия относительно полной")
    diff.add_argument("base", help="файл манифеста полной копии (full_*.json)")
    verify = commands.add_parser("backup-verify", help="проверить копию: контрольная сумма и восстановление")
    verify.add_argument("manifest", help="файл манифеста копии (full_*.json)")
    args = parser.parse_args()

    if args.command == "db-check":
        db_check()
    elif args.command == "create-admin":
        create_admin()
    elif args.command == "create-user":
        create_user(args.role)
    elif args.command == "reset-password":
        reset_password(args.login)
    elif args.command == "import-products-csv":
        import_products_csv(args.login, args.path)
    elif args.command == "import-stores-csv":
        import_stores_csv(args.login, args.path)
    elif args.command == "import-geo-stores":
        import_geo_stores(args.login)
    elif args.command == "encrypt-env":
        from pathlib import Path
        from .paths import project_root
        from .secret_box import SecretError, encrypt_env_file, key_path
        target = Path(args.env) if args.env else project_root() / ".env"
        try:
            changed = encrypt_env_file(target, create_key=args.create_key)
        except (SecretError, OSError) as error:
            raise SystemExit(str(error)) from None
        print(f"Зашифровано: {', '.join(changed) or 'нечего менять'}. Ключ: {key_path()}")
    elif args.command in ("encrypt-totp", "decrypt-totp"):
        from .secret_box import SecretError, decrypt_value, encrypt_value, is_encrypted

        database = Database(database_url())
        changed = 0
        try:
            with database.transaction() as connection:
                rows = connection.execute(
                    "SELECT user_id, totp_secret FROM user_account WHERE totp_secret IS NOT NULL FOR UPDATE"
                ).fetchall()
                for row in rows:
                    value = row["totp_secret"]
                    if args.command == "encrypt-totp" and not is_encrypted(value):
                        new_value = encrypt_value(value)
                    elif args.command == "decrypt-totp" and is_encrypted(value):
                        new_value = decrypt_value(value)
                    else:
                        continue
                    connection.execute("UPDATE user_account SET totp_secret = %s WHERE user_id = %s",
                                       (new_value, row["user_id"]))
                    changed += 1
        except SecretError as error:
            raise SystemExit(str(error)) from None
        print(f"Секреты 2FA обработаны: изменено {changed} из {len(rows)}.")
    elif args.command in ("migrate-status", "migrate", "migrate-down"):
        run_migrations(args.command, getattr(args, "version", None))
    elif args.command in ("backup-full", "backup-diff", "backup-verify"):
        run_backup(args)


def run_migrations(command: str, version: int | None) -> None:
    from . import migrate

    dsn = database_url()
    if command == "migrate-status":
        for item in migrate.status(dsn):
            mark = "применена" if item["applied"] else "не применена"
            if item["changed"]:
                mark += ", ФАЙЛ ИЗМЕНЁН ПОСЛЕ ПРИМЕНЕНИЯ"
            print(f'{item["version"]:03d} {item["name"]}: {mark}')
    elif command == "migrate":
        applied = migrate.up(dsn)
        print("Применено версий: " + (", ".join(map(str, applied)) if applied else "нет, схема актуальна"))
    else:
        rolled = migrate.down_to(dsn, version)
        print("Откачено версий: " + (", ".join(map(str, rolled)) if rolled else "нет"))


def run_backup(args) -> None:
    import json
    from pathlib import Path

    from . import backup

    dsn = database_url()
    if args.command == "backup-full":
        manifest = backup.full_backup(dsn)
        print(f"Полная копия: {manifest['file']} ({manifest['size']} байт)")
    elif args.command == "backup-diff":
        base = json.loads(Path(args.base).read_text(encoding="utf-8"))
        manifest = backup.differential_backup(dsn, base, Path(args.base).parent)
        print(f"Дифференциальная копия: {manifest['file']} ({manifest['size']} байт)")
    else:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        result = backup.verify_full(dsn, manifest, Path(args.manifest).parent)
        if result["ok"]:
            print("Копия проверена: восстанавливается, счётчики совпадают.")
        else:
            print("Проверка не пройдена: " + "; ".join(result["problems"]))
            raise SystemExit(1)


if __name__ == "__main__":
    main()