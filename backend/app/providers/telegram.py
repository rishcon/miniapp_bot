"""Чтение Telegram-каналов прогнозистов через аккаунт Telegram (Telethon, MTProto).

Бот так не умеет (бот читает канал, только если он там администратор), поэтому сервер входит как обычный
пользователь: api_id/api_hash с my.telegram.org, файл сессии после разового входа (`app.cli telegram-login`).
Аккаунт должен состоять в каналах: открытые читаются по имени, закрытые — по ссылке-приглашению t.me/+<код>
(после вступления CheckChatInvite возвращает сам канал). Аккаунт лучше отдельный — Telegram может ограничить
аккаунт, который читают программой.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import unquote


class TelegramError(Exception):
    pass


class TelegramAuthError(TelegramError):
    """Нет входа: файл сессии отсутствует или вход сброшен."""


@dataclass
class ChannelRef:
    raw: str
    kind: str  # username | invite
    value: str


@dataclass
class Post:
    channel_id: int
    channel: str
    ref: str
    msg_id: int
    date: datetime
    text: str
    photo: bytes | None
    url: str


_INVITE = re.compile(r"(?:t(?:elegram)?\.me/)?(?:\+|joinchat/)([A-Za-z0-9_-]{8,})")
_NAME = re.compile(r"(?:t(?:elegram)?\.me/(?:s/)?)?@?([A-Za-z][A-Za-z0-9_]{3,})/?$")


def parse_ref(raw: str) -> ChannelRef | None:
    """«https://t.me/game_begins7», «@name», «t.me/+код», «telegram.me/joinchat/код». Пробел вместо «+»
    (ссылка прошла через URL-кодирование: «%20код» или « код») тоже понимается как приглашение."""
    s = unquote(raw).strip()
    s = re.sub(r"^https?://", "", s)
    s = re.sub(r"^(t(?:elegram)?\.me/)\s+", r"\1+", s)  # «t.me/ C_Fg…» — потерянный «+»
    m = _INVITE.search(s)
    if m and ("+" in s or "joinchat/" in s):
        return ChannelRef(raw, "invite", m.group(1))
    m = _NAME.search(s.split("?")[0])
    if m:
        return ChannelRef(raw, "username", m.group(1))
    return None


def parse_refs(text: str) -> list[ChannelRef]:
    return [r for part in text.split(",") if part.strip() and (r := parse_ref(part)) is not None]


def session_path(path: str) -> str:
    """Telethon сам дописывает «.session» к имени без него — путь к файлу должен совпадать."""
    return path if path.endswith(".session") else path + ".session"


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class TelegramReader:
    def __init__(self, api_id: int, api_hash: str, session_file: str) -> None:
        if not api_id or not api_hash:
            raise TelegramAuthError("Не заданы TELEGRAM_API_ID и TELEGRAM_API_HASH")
        self.api_id, self.api_hash, self.session_file = api_id, api_hash, session_path(session_file)

    def _client(self) -> Any:
        from telethon import TelegramClient

        return TelegramClient(self.session_file, self.api_id, self.api_hash)

    def fetch(self, refs: list[ChannelRef], since: datetime, limit: int,
              want_photo: Callable[[str], bool]) -> tuple[list[Post], dict[str, str]]:
        """Посты каналов новее since (до limit на канал). Картинка скачивается, только если want_photo(текст)."""
        if not os.path.exists(self.session_file):
            raise TelegramAuthError("Нет файла сессии — выполните вход: python -m app.cli telegram-login")
        return asyncio.run(self._fetch(refs, since, limit, want_photo))

    async def _fetch(self, refs: list[ChannelRef], since: datetime, limit: int,
                     want_photo: Callable[[str], bool]) -> tuple[list[Post], dict[str, str]]:
        client = self._client()
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise TelegramAuthError("Вход в Telegram сброшен — повторите python -m app.cli telegram-login")
            posts: list[Post] = []
            errors: dict[str, str] = {}
            for ref in refs:
                try:
                    posts.extend(await self._channel_posts(client, ref, since, limit, want_photo))
                except TelegramAuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 — один канал не мешает остальным
                    errors[ref.raw] = f"{type(exc).__name__}: {exc}"[:300]
            return posts, errors
        finally:
            await client.disconnect()

    async def _entity(self, client: Any, ref: ChannelRef) -> Any:
        if ref.kind == "username":
            return await client.get_entity(ref.value)
        from telethon.tl.functions.messages import CheckChatInviteRequest
        from telethon.tl.types import ChatInviteAlready, ChatInvitePeek

        res = await client(CheckChatInviteRequest(ref.value))
        if isinstance(res, (ChatInviteAlready, ChatInvitePeek)):
            return res.chat
        raise TelegramError("аккаунт не состоит в канале — вступите по ссылке (или дождитесь одобрения заявки)")

    async def _channel_posts(self, client: Any, ref: ChannelRef, since: datetime, limit: int,
                             want_photo: Callable[[str], bool]) -> list[Post]:
        entity = await self._entity(client, ref)
        title = getattr(entity, "title", "") or ref.value
        username = getattr(entity, "username", None)
        groups: dict[Any, list[Any]] = {}
        order: list[Any] = []
        async for msg in client.iter_messages(entity, limit=limit):
            if msg.date is None or _utc(msg.date) < since:
                break
            key = msg.grouped_id or ("m", msg.id)  # альбом — несколько сообщений с одним grouped_id
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(msg)
        out: list[Post] = []
        for key in order:
            msgs = sorted(groups[key], key=lambda m: m.id)
            text = "\n".join(m.message for m in msgs if m.message).strip()
            first = msgs[0]
            photo_msg = next((m for m in msgs if m.photo), None)
            photo = None
            if photo_msg is not None and want_photo(text):
                photo = await client.download_media(photo_msg, file=bytes)
            if not text and photo is None:
                continue
            url = f"https://t.me/{username}/{first.id}" if username else f"https://t.me/c/{entity.id}/{first.id}"
            out.append(Post(entity.id, title, ref.raw, first.id, _utc(first.date), text, photo, url))
        return out


def login(api_id: int, api_hash: str, session_file: str) -> str:
    """Разовый вход: телефон, код из Telegram и пароль (если включён) вводятся в терминале. Возвращает имя аккаунта."""
    from telethon import TelegramClient

    session_file = session_path(session_file)

    async def run() -> str:
        client = TelegramClient(session_file, api_id, api_hash)
        await client.start()
        me = await client.get_me()
        await client.disconnect()
        return " ".join(x for x in (getattr(me, "first_name", ""), getattr(me, "last_name", "")) if x) or "аккаунт"

    name = asyncio.run(run())
    if os.path.exists(session_file):
        os.chmod(session_file, 0o600)
    return name


def check(api_id: int, api_hash: str, session_file: str, refs: list[ChannelRef]) -> dict[str, str]:
    """Доступ к каждому каналу: название или причина ошибки (для telegram-check)."""
    reader = TelegramReader(api_id, api_hash, session_file)

    async def run() -> dict[str, str]:
        client = reader._client()
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise TelegramAuthError("Нет входа — python -m app.cli telegram-login")
            out = {}
            for ref in refs:
                try:
                    ent = await reader._entity(client, ref)
                    out[ref.raw] = f"ok: {getattr(ent, 'title', '') or ref.value}"
                except Exception as exc:  # noqa: BLE001
                    out[ref.raw] = f"ошибка: {exc}"[:300]
            return out
        finally:
            await client.disconnect()

    return asyncio.run(run())
