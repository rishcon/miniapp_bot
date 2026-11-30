"""Проверка Telegram initData и сессии Mini App.

initData проверяется на сервере по официальному протоколу:
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
  secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
  hash       = hex(HMAC_SHA256(key=secret_key, msg=data_check_string))
initDataUnsafe на клиенте не используется.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


class InitDataError(ValueError):
    """initData не прошла проверку (подпись, срок, формат)."""


@dataclass(frozen=True)
class TelegramUser:
    id: int
    first_name: str | None = None
    username: str | None = None


CLOCK_SKEW_SEC = 300


def _secret_key(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()


def sign_init_data(fields: dict[str, str], bot_token: str) -> str:
    """Собирает initData с корректной подписью (для тестов и dev-инструментов)."""
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    digest = hmac.new(_secret_key(bot_token), check_string.encode(), hashlib.sha256).hexdigest()
    from urllib.parse import urlencode

    return urlencode({**fields, "hash": digest})


def validate_init_data(
    init_data: str,
    bot_token: str,
    max_age_sec: int,
    now: float | None = None,
) -> TelegramUser:
    if not bot_token:
        raise InitDataError("Сервер не настроен: отсутствует BOT_TOKEN")
    if not init_data:
        raise InitDataError("Пустой initData")

    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise InitDataError("Повторяющиеся поля initData")

    received_hash = fields.pop("hash", None)
    if not received_hash:
        raise InitDataError("В initData нет подписи")

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    expected = hmac.new(_secret_key(bot_token), check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise InitDataError("Подпись initData неверна")

    try:
        auth_date = int(fields["auth_date"])
    except (KeyError, ValueError) as exc:
        raise InitDataError("Некорректный auth_date") from exc
    current = time.time() if now is None else now
    # Допуск на расхождение часов компьютера и Telegram (служба времени Windows бывает выключена)
    if auth_date > current + CLOCK_SKEW_SEC:
        raise InitDataError("auth_date в будущем")
    if current - auth_date > max_age_sec:
        raise InitDataError("initData устарела")

    try:
        user = json.loads(fields["user"])
        return TelegramUser(
            id=int(user["id"]),
            first_name=user.get("first_name"),
            username=user.get("username"),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise InitDataError("В initData нет пользователя") from exc


# ---------------------------------------------------------------------------
# Сессия: компактный подписанный токен {uid, tid, exp}. Без хранения на сервере.
# ---------------------------------------------------------------------------


class SessionError(ValueError):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_session(user_id: int, telegram_id: int, secret: str, ttl_sec: int, now: float | None = None) -> tuple[str, int]:
    exp = int((time.time() if now is None else now) + ttl_sec)
    body = _b64(json.dumps({"uid": user_id, "tid": telegram_id, "exp": exp}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}", exp


def read_session(token: str, secret: str, now: float | None = None) -> dict[str, int]:
    try:
        body, sig = token.split(".", 1)
    except ValueError as exc:
        raise SessionError("Некорректный токен") from exc
    expected = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, sig):
        raise SessionError("Подпись токена неверна")
    try:
        claims = json.loads(_unb64(body))
    except ValueError as exc:
        raise SessionError("Некорректный токен") from exc
    if int(claims.get("exp", 0)) < (time.time() if now is None else now):
        raise SessionError("Сессия истекла")
    return claims


def ephemeral_secret() -> str:
    """Секрет для dev-режима без SESSION_SECRET: сессии сбрасываются при перезапуске."""
    return secrets.token_urlsafe(48)
