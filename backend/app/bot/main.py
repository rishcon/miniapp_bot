"""Telegram-бот: python -m app.bot.main

/start — кнопка «Открыть приложение» (только для разрешённых Telegram ID).
/help  — краткая справка.
Фоново отправляет уведомления из notification_outbox.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from urllib.parse import urlencode, urlsplit, urlunsplit

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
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
    return telegram_id is not None and telegram_id in settings.allowed_telegram_ids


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


def build_dispatcher(settings: Settings) -> Dispatcher:
    dp = Dispatcher()

    @dp.message(CommandStart())
    async def start(message: Message) -> None:
        user_id = message.from_user.id if message.from_user else None
        if not is_allowed(settings, user_id):
            # ID показывается, чтобы владелец мог добавить его в ALLOWED_TELEGRAM_IDS
            await message.answer(f"Доступ к SPORTIQ закрыт.\nВаш Telegram ID: {user_id}")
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

    @dp.message(F.text)
    async def fallback(message: Message) -> None:
        if is_allowed(settings, message.from_user.id if message.from_user else None):
            await message.answer("Откройте приложение кнопкой ниже.", reply_markup=open_app_keyboard(app_url(settings)))

    return dp


WORKER_CHECK_EVERY = 300  # с


def _check_worker(settings: Settings) -> None:
    from app.services.monitoring import check_worker

    with SessionLocal() as db:
        check_worker(db, settings)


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
                markup = open_app_keyboard(link) if link else None
                try:
                    await bot.send_message(chat_id, text, reply_markup=markup)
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
