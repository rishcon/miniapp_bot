"""Telegram-бот: python -m app.bot.main

/start — кнопка «Открыть приложение» (только для разрешённых Telegram ID); посторонний получает свой ID,
         а администраторам приходит запрос доступа с кнопками «Дать доступ» / «Отклонить».
/help  — краткая справка.
Фоново отправляет уведомления из notification_outbox.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import time
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.services import notifications

logger = logging.getLogger("sportiq.bot")

POLL_INTERVAL_SEC = 10


def is_allowed(settings: Settings, telegram_id: int | None) -> bool:
    """Администраторы (.env) и доступы, выданные в приложении (таблица access_grants)."""
    from app.services.access import has_access

    with SessionLocal() as db:
        return has_access(db, settings, telegram_id)


def _request_access(settings: Settings, telegram_id: int, name: str | None, username: str | None) -> bool:
    from app.services.access import request

    with SessionLocal() as db:
        return request(db, settings, telegram_id, name, username)


def _decide(settings: Settings, telegram_id: int, admin_id: int, approve: bool) -> str:
    from app.services.access import AccessError, deny, grant

    with SessionLocal() as db:
        if approve:
            try:
                grant(db, settings, telegram_id, admin_id)
            except AccessError as exc:
                return str(exc)
            return "Доступ выдан"
        deny(db, telegram_id, admin_id)
        return "Запрос отклонён"


def access_request_keyboard(telegram_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Дать доступ", callback_data=f"acc:g:{telegram_id}"),
        InlineKeyboardButton(text="Отклонить", callback_data=f"acc:d:{telegram_id}"),
    ]])


def describe(name: str | None, username: str | None, telegram_id: int) -> str:
    parts = [p for p in (name, f"@{username}" if username else None) if p]
    return f"{' '.join(parts) or 'Без имени'} (ID {telegram_id})"


STARTED_AT = time.strftime("%Y%m%d%H%M%S")


def app_url(settings: Settings) -> str:
    """Адрес Mini App с версией запуска: новый адрес заставляет клиенты (Unigram/WebView2)
    загрузить свежую страницу, а не закешированную сборку со старым адресом туннеля."""
    version = os.environ.get("WEBAPP_VERSION", "").strip()
    if version == "auto":  # Docker: версия = время запуска процесса бота
        version = STARTED_AT
    if not version:
        return settings.webapp_url
    parts = urlsplit(settings.webapp_url)
    query = "&".join(q for q in (parts.query, urlencode({"v": version})) if q)
    return urlunsplit(parts._replace(query=query))


def open_app_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Открыть приложение", web_app=WebAppInfo(url=url))]]
    )


def notification_keyboard(link: str) -> InlineKeyboardMarkup:
    """Кнопка уведомления; ссылка на замену события (?replace=…) — «Заменить событие» и обычный вход."""
    parts = urlsplit(link)
    if "replace=" not in parts.query:
        return open_app_keyboard(link)
    plain_url = urlunsplit(parts._replace(query="&".join(
        q for q in parts.query.split("&") if not q.startswith(("replace=", "leg=")))))
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Заменить событие", web_app=WebAppInfo(url=link))],
        [InlineKeyboardButton(text="Открыть приложение", web_app=WebAppInfo(url=plain_url))]])


def build_dispatcher(settings: Settings) -> Dispatcher:
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def start(message: Message) -> None:
        user = message.from_user
        user_id = user.id if user else None
        if not await asyncio.to_thread(is_allowed, settings, user_id):
            if user_id is None:
                return
            name = " ".join(p for p in (user.first_name, user.last_name) if p) or None
            new = await asyncio.to_thread(_request_access, settings, user_id, name, user.username)
            await message.answer(
                f"Доступ к SPORTIQ закрыт.\nВаш Telegram ID: {user_id}\n"
                "Запрос отправлен администратору — когда доступ откроют, придёт сообщение.")
            if new:
                for admin in settings.allowed_telegram_ids:
                    try:
                        await message.bot.send_message(
                            admin, f"Запрос доступа к SPORTIQ: {describe(name, user.username, user_id)}",
                            reply_markup=access_request_keyboard(user_id))
                    except Exception as exc:  # noqa: BLE001 — один недоступный администратор не мешает остальным
                        logger.warning("Access request to %s failed: %s", admin, exc)
            return
        await message.answer(
            "SPORTIQ — спортивная аналитика.\n"
            "Отчёты и экспрессы доступны в приложении. Уведомления о новых отчётах "
            "и изменениях будут приходить сюда.",
            reply_markup=open_app_keyboard(app_url(settings)),
        )

    @dp.message(Command("help"))
    async def help_(message: Message) -> None:
        await message.answer(
            "/start — открыть приложение\n"
            "Прогнозы экспериментальные и не гарантируют результат. "
            "Бот не принимает ставки и не имеет доступа к букмекерским аккаунтам."
        )

    @dp.callback_query(F.data.startswith("acc:"))
    async def access_decision(callback: CallbackQuery) -> None:
        from app.services.access import is_admin

        if not is_admin(settings, callback.from_user.id):
            await callback.answer("Только для администратора", show_alert=True)
            return
        _, action, raw = (callback.data or "").split(":", 2)
        target = int(raw)
        result = await asyncio.to_thread(_decide, settings, target, callback.from_user.id, action == "g")
        await callback.answer(result)
        if callback.message:
            await callback.message.edit_text(f"{callback.message.text}\n\n{result}.", reply_markup=None)
        if action == "g" and result == "Доступ выдан":
            try:
                await callback.bot.send_message(target, "Вам открыт доступ к SPORTIQ.",
                                                reply_markup=open_app_keyboard(app_url(settings)))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Access granted message to %s failed: %s", target, exc)

    @dp.message(F.text)
    async def fallback(message: Message) -> None:
        if await asyncio.to_thread(is_allowed, settings, message.from_user.id if message.from_user else None):
            await message.answer("Откройте приложение кнопкой ниже.", reply_markup=open_app_keyboard(app_url(settings)))

    return dp


WORKER_CHECK_EVERY = 300  # с


def _check_worker(settings: Settings) -> None:
    from app.services.monitoring import check_worker

    with SessionLocal() as db:
        check_worker(db, settings)


_TAG = re.compile(r"</?(?:b|i|u|s|code|a)(?:\s[^>]*)?>")


def plain(text: str) -> str:
    """Тот же текст без разметки — если Telegram не принял HTML (например, «<» в тексте оповещения)."""
    return html.unescape(_TAG.sub("", text))


async def send_formatted(bot: Bot, chat_id: int, text: str, markup: Any = None) -> None:
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import LinkPreviewOptions

    try:
        await bot.send_message(chat_id, text, reply_markup=markup, parse_mode="HTML",
                               link_preview_options=LinkPreviewOptions(is_disabled=True))
    except TelegramBadRequest as exc:
        if "parse" not in str(exc).lower() and "entit" not in str(exc).lower():
            raise
        await bot.send_message(chat_id, plain(text), reply_markup=markup,
                               link_preview_options=LinkPreviewOptions(is_disabled=True))


async def deliver_notifications(bot: Bot, settings: Settings) -> None:
    """Отправка очереди. Повтор после сбоя безопасен: отправленные помечены sent.
    Здесь же — наблюдатель за worker: бот живёт в отдельном контейнере и может сообщить о его остановке."""
    last_check = 0.0
    while True:
        if asyncio.get_running_loop().time() - last_check >= WORKER_CHECK_EVERY:
            last_check = asyncio.get_running_loop().time()
            try:
                await asyncio.to_thread(_check_worker, settings)
            except Exception:  # noqa: BLE001
                logger.exception("Worker watchdog error")
        try:
            batch = await asyncio.to_thread(_load_pending)
            for item_id, chat_id, text, link in batch:
                markup = notification_keyboard(link) if link else None
                try:
                    await send_formatted(bot, chat_id, text, markup)
                    await asyncio.to_thread(_mark, item_id, None)
                except Exception as exc:  # noqa: BLE001 — регистрируем и идём дальше
                    logger.warning("Notification %s failed: %s", item_id, exc)
                    await asyncio.to_thread(_mark, item_id, str(exc))
        except Exception:  # noqa: BLE001
            logger.exception("Notification loop error")
        await asyncio.sleep(POLL_INTERVAL_SEC)


def _load_pending() -> list[tuple[int, int, str, str | None]]:
    with SessionLocal() as db:
        return [(n.id, n.telegram_id, n.text, n.deep_link) for n in notifications.pending(db)]


def _mark(item_id: int, error: str | None) -> None:
    with SessionLocal() as db:
        if error is None:
            notifications.mark_sent(db, item_id)
        else:
            notifications.mark_failed(db, item_id, error)


async def run() -> None:
    settings = get_settings()
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN не задан")
    if not settings.allowed_telegram_ids:
        logger.warning("ALLOWED_TELEGRAM_IDS пуст: бот никого не пустит")

    bot = Bot(settings.bot_token)
    url = app_url(settings)
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Открыть", web_app=WebAppInfo(url=url)))
    logger.info("Кнопка меню: %s", url)
    dp = build_dispatcher(settings)
    sender = asyncio.create_task(deliver_notifications(bot, settings))
    try:
        await dp.start_polling(bot)
    finally:
        sender.cancel()
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run())
