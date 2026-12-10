"""Шифрование секретов в файле .env (SRS 5.1 REC, 4.4 REC).

Секреты (DATABASE_URL, API_TOKEN_SECRET, GEOAPIFY_API_KEY, DADATA_API_KEY) хранятся в .env
в виде `enc:<токен Fernet>`. Ключ шифрования лежит ОТДЕЛЬНО от .env — в файле мастер-ключа
(по умолчанию ~/.komi_prices/master.key, права 600 на Linux/macOS). Копия .env без файла ключа
бесполезна, а сам ключ нельзя класть в репозиторий или в архив вместе с .env.

Переменная KOMI_MASTER_KEY_FILE задаёт другой путь к ключу.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:"
SECRET_NAMES = ("DATABASE_URL", "API_TOKEN_SECRET", "GEOAPIFY_API_KEY", "DADATA_API_KEY")


class SecretError(RuntimeError):
    """Ключ не найден или значение не удаётся расшифровать."""


def key_path() -> Path:
    custom = os.environ.get("KOMI_MASTER_KEY_FILE", "").strip()
    return Path(custom) if custom else Path.home() / ".komi_prices" / "master.key"


def _load_key(create: bool = False) -> bytes:
    path = key_path()
    if path.exists():
        key = path.read_bytes().strip()
        if not key:
            raise SecretError(f"Файл ключа пуст: {path}")
        return key
    if not create:
        raise SecretError(
            f"Не найден файл мастер-ключа {path}. Скопируйте его с компьютера, "
            "где зашифрован .env, или задайте KOMI_MASTER_KEY_FILE."
        )
    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(key + b"\n")
    if os.name == "posix":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return key


def is_encrypted(value: str) -> bool:
    return value.startswith(PREFIX)


def encrypt_value(plain: str, create_key: bool = False) -> str:
    if is_encrypted(plain):
        return plain
    return PREFIX + Fernet(_load_key(create=create_key)).encrypt(plain.encode("utf-8")).decode("ascii")


def encrypt_bytes(data: bytes) -> bytes:
    """Шифрует файл копии целиком (SRS 5.2 REC). Ключ тот же, что у секретов .env."""
    return Fernet(_load_key()).encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    try:
        return Fernet(_load_key()).decrypt(token)
    except InvalidToken:
        raise SecretError("Не удалось расшифровать копию: ключ не подходит к этому файлу.") from None


def decrypt_value(value: str) -> str:
    """Возвращает открытое значение. Строки без префикса считаются открытыми (совместимость)."""
    if not is_encrypted(value):
        return value
    try:
        return Fernet(_load_key()).decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise SecretError("Не удалось расшифровать секрет: ключ не подходит к .env.") from None


def encrypt_env_file(path: Path, create_key: bool = False) -> list[str]:
    """Шифрует секреты в .env на месте. Возвращает имена зашифрованных переменных."""
    lines = path.read_text(encoding="utf-8").splitlines()
    changed: list[str] = []
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        name, sep, value = line.partition("=")
        if sep and not stripped.startswith("#") and name.strip() in SECRET_NAMES:
            raw = value.strip().strip('"').strip("'")
            if raw and not is_encrypted(raw):
                line = f"{name.strip()}={encrypt_value(raw, create_key=create_key)}"
                changed.append(name.strip())
        out.append(line)
    if changed:
        tmp = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        os.replace(tmp, path)
    return changed
