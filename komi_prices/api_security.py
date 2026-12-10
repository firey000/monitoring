from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any


TOKEN_LIFETIME_SECONDS = 8 * 60 * 60


def _encode_segment(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode_segment(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def issue_access_token(user_id: int, secret: str, now: int | None = None, token_version: int = 1) -> str:
    issued_at = int(time.time()) if now is None else int(now)
    header = _encode_segment(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()
    )
    payload = _encode_segment(
        json.dumps(
            {
                "sub": int(user_id),
                "iat": issued_at,
                "exp": issued_at + TOKEN_LIFETIME_SECONDS,
                # версия сеанса: завершение сеансов и сброс пароля увеличивают её в БД (SRS 4.2)
                "ver": int(token_version),
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}"
    signature = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_encode_segment(signature)}"


def read_access_token(
    token: str, secret: str, now: int | None = None
) -> dict[str, Any] | None:
    try:
        header, payload, signature = token.split(".")
        signing_input = f"{header}.{payload}"
        expected = hmac.new(
            secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
        ).digest()
        supplied = _decode_segment(signature)
        if not hmac.compare_digest(expected, supplied):
            return None
        header_data = json.loads(_decode_segment(header))
        payload_data = json.loads(_decode_segment(payload))
        if header_data != {"alg": "HS256", "typ": "JWT"}:
            return None
        if not isinstance(payload_data, dict):
            return None
        user_id = payload_data.get("sub")
        expires_at = payload_data.get("exp")
        current_time = int(time.time()) if now is None else int(now)
        if (
            isinstance(user_id, bool)
            or not isinstance(user_id, int)
            or user_id < 1
            or isinstance(expires_at, bool)
            or not isinstance(expires_at, int)
            or expires_at <= current_time
        ):
            return None
        return payload_data
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return None