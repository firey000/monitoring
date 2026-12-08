"""Одноразовые коды TOTP (RFC 6238, HMAC-SHA1, 6 цифр, шаг 30 секунд).

Код проверяется в окне ±1 шаг (компенсация небольшого расхождения часов).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

ISSUER = "Мониторинг цен Коми"
DIGITS = 6
STEP_SECONDS = 30
WINDOW = 1


def new_secret() -> str:
    """Секрет 160 бит в base32, как ожидают приложения-аутентификаторы."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    cleaned += "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned)


def code_at(secret: str, timestamp: float) -> str:
    counter = int(timestamp // STEP_SECONDS)
    digest = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 10 ** DIGITS:0{DIGITS}d}"


def verify(secret: str | None, code: str | None, now: float | None = None) -> bool:
    if not secret or not code:
        return False
    candidate = code.strip().replace(" ", "")
    if len(candidate) != DIGITS or not candidate.isdigit():
        return False
    moment = time.time() if now is None else now
    return any(
        hmac.compare_digest(code_at(secret, moment + shift * STEP_SECONDS), candidate)
        for shift in range(-WINDOW, WINDOW + 1)
    )


def otpauth_uri(login: str, secret: str) -> str:
    label = quote(f"{ISSUER}:{login}")
    return (
        f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
        f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}"
    )
