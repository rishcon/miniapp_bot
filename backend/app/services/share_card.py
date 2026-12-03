"""Картинка экспресса для пересылки (PNG): название, дата, события, коэффициенты, общий кэф у контор, итог.

Стиль — как в приложении: белый фон, серые скруглённые блоки, заливка по итогу, шрифт Manrope (OFL, в
`app/assets/fonts`). Без служебных данных (проверка ИИ, источники, версии). Внизу — «не гарантия результата».
"""

from __future__ import annotations

import io
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Manrope.ttf"
W, PAD = 1080, 64
INK, MUTED, CARD = (17, 17, 17), (142, 142, 147), (242, 242, 247)
TINT = {"won": (220, 243, 226), "lost": (253, 228, 226), "live": (255, 236, 210), "pending": (255, 248, 222)}
LABEL = {"won": "Прошёл", "lost": "Не прошёл", "live": "Идёт", "pending": "Ждёт начала", "refund": "Возврат",
         "cancelled": "Отменён"}
SPORT_RU = {"football": "Футбол", "hockey": "Хоккей", "basketball": "Баскетбол", "volleyball": "Волейбол",
            "tennis": "Теннис"}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


@lru_cache(maxsize=32)
def font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_name(weight)
    except (OSError, ValueError):  # нет вариаций — обычное начертание
        pass
    return f


def _fit(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, width: int) -> str:
    if draw.textlength(text, font=f) <= width:
        return text
    while text and draw.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _date(iso_date: str) -> str:
    d = datetime.fromisoformat(iso_date)
    return f"{d.day} {MONTHS[d.month - 1]}"


def _time(iso: str, tz: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo(tz)).strftime("%H:%M")


def _book(name: str | None) -> str:
    return (name or "").split(".")[0]


def where(leg: dict[str, Any]) -> str:
    """«Футбол · Английская Премьер-лига» — вид спорта и турнир события."""
    return " · ".join(x for x in (SPORT_RU.get(leg.get("sport") or "", leg.get("sport") or ""), leg.get("tournament")) if x)


def caption(payload: dict[str, Any], tz: str) -> str:
    """Текст к картинке (подпись сообщения и запасной текст)."""
    lines = [f"{payload['title']} · {_date(payload['date'])}"]
    for i, leg in enumerate(payload.get("legs") or [], start=1):
        lines.append(f"{i}) {leg['participantA']} — {leg['participantB']} ({where(leg)}): {leg['outcomeText']} — "
                     f"{leg['odds']:.2f}, {_time(leg['startTimeIso'], tz)}")
    book = _book(payload.get("bookmaker"))
    lines.append(f"Общий кэф {payload['totalOdds']:.2f}" + (f" ({book})" if book else ""))
    lines.append("Аналитика SPORTIQ — не гарантия результата.")
    return "\n".join(lines)


def render(payload: dict[str, Any], tz: str = "Asia/Almaty", fmt: str = "png") -> bytes:
    """PNG экспресса. payload — версия отчёта с итогами событий (`result`, как отдаёт API)."""
    legs = payload.get("legs") or []
    result = (payload.get("result") or {}).get("status") or "pending"
    totals = [t for t in payload.get("bookmakerTotals") or [] if t.get("available") and t.get("total")]
    head_h = 300 if totals else 250
    leg_h, gap = 206, 16
    height = PAD + head_h + len(legs) * (leg_h + gap) + 110
    img = Image.new("RGB", (W, height), (255, 255, 255))
    d = ImageDraw.Draw(img)

    # Шапка: заливка по итогу экспресса
    d.rounded_rectangle((PAD - 24, PAD - 24, W - PAD + 24, PAD + head_h - 40), radius=36,
                        fill=TINT.get(result, CARD))
    d.text((PAD, PAD), "SPORTIQ", font=font(28, "Bold"), fill=MUTED)
    d.text((PAD, PAD + 44), _fit(d, payload["title"], font(62, "Bold"), 600), font=font(62, "Bold"), fill=INK)
    sub = f"{_date(payload['date'])} · {LABEL.get(result, '')}"
    d.text((PAD, PAD + 124), sub, font=font(34, "Medium"), fill=(60, 60, 67))
    total = f"{payload['totalOdds']:.2f}"
    tf = font(96, "Bold")
    d.text((W - PAD - d.textlength(total, font=tf), PAD + 20), total, font=tf, fill=INK)
    lab = "общий кэф"
    d.text((W - PAD - d.textlength(lab, font=font(28, "Medium")), PAD + 132), lab, font=font(28, "Medium"), fill=MUTED)
    if totals:
        best = max(totals, key=lambda t: t["total"])
        x = PAD
        for t in totals:
            text = f"{_book(t['bookmaker'])} {t['total']:.2f}"
            f = font(32, "Bold" if t is best else "Medium")
            d.text((x, PAD + 196), text, font=f, fill=INK if t is best else MUTED)
            x += int(d.textlength(text, font=f)) + 40

    # События
    y = PAD + head_h
    for leg in legs:
        st = (leg.get("result") or {}).get("status") or "pending"
        d.rounded_rectangle((PAD - 24, y, W - PAD + 24, y + leg_h), radius=30, fill=TINT.get(st, CARD))
        teams = f"{leg['participantA']} — {leg['participantB']}"
        odds = f"{leg['odds']:.2f}"
        of = font(42, "Bold")
        ow = int(d.textlength(odds, font=of))
        d.text((PAD, y + 22), _fit(d, where(leg), font(27, "SemiBold"), W - 2 * PAD), font=font(27, "SemiBold"), fill=MUTED)
        d.text((PAD, y + 62), _fit(d, teams, font(38, "Bold"), W - 2 * PAD - ow - 40), font=font(38, "Bold"), fill=INK)
        d.text((W - PAD - ow, y + 58), odds, font=of, fill=INK)
        right = (leg.get("result") or {}).get("actualScore") or _time(leg["startTimeIso"], tz)
        rf = font(32, "Medium")
        rw = int(d.textlength(right, font=rf))
        d.text((PAD, y + 124), _fit(d, leg["outcomeText"], font(32), W - 2 * PAD - rw - 40), font=font(32), fill=(60, 60, 67))
        d.text((W - PAD - rw, y + 126), right, font=rf, fill=MUTED)
        y += leg_h + gap

    d.text((PAD, y + 30), "Аналитика SPORTIQ — не гарантия результата · время — Алматы", font=font(28, "Medium"), fill=MUTED)
    out = io.BytesIO()
    if fmt == "jpeg":  # Telegram принимает в пересылаемом сообщении-фото только JPEG
        img.save(out, "JPEG", quality=92, optimize=True)
    else:
        img.save(out, "PNG", optimize=True)
    return out.getvalue()


# --- пересылка ----------------------------------------------------------------------------------------------


def share_sig(report_id: str, secret: str) -> str:
    """Подпись публичной ссылки на картинку экспресса: Telegram скачивает картинку без входа в приложение."""
    import hashlib
    import hmac

    return hmac.new(secret.encode(), f"share:{report_id}".encode(), hashlib.sha256).hexdigest()[:24]


def public_url(base: str, report_id: str, secret: str, ext: str = "jpg") -> str:
    from urllib.parse import quote, urlsplit

    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}/api/v1/share/{quote(report_id)}/{share_sig(report_id, secret)}.{ext}"


class TelegramShareError(RuntimeError):
    pass


_bot_username: dict[str, str] = {}


def _bot(token: str, method: str, **kw: Any) -> Any:
    import httpx

    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", timeout=20, **kw)
        body = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise TelegramShareError(f"Telegram не ответил: {type(exc).__name__}") from exc
    if not body.get("ok"):
        raise TelegramShareError(body.get("description") or "Telegram вернул ошибку")
    return body["result"]


def bot_link(token: str) -> str:
    if token not in _bot_username:
        _bot_username[token] = _bot(token, "getMe")["username"]
    return f"https://t.me/{_bot_username[token]}"


def prepare_message(token: str, user_id: int, photo_url: str, text: str) -> str:
    """Сообщение для окна Telegram «выберите чат» (WebApp.shareMessage): фото экспресса, подпись, кнопка бота.
    Возвращает id подготовленного сообщения."""
    import json
    import uuid

    result = {"type": "photo", "id": uuid.uuid4().hex[:32], "photo_url": photo_url, "thumbnail_url": photo_url,
              "caption": text[:1024],
              "reply_markup": {"inline_keyboard": [[{"text": "Открыть SPORTIQ", "url": bot_link(token)}]]}}
    res = _bot(token, "savePreparedInlineMessage", data={
        "user_id": str(user_id), "result": json.dumps(result, ensure_ascii=False),
        "allow_user_chats": "true", "allow_bot_chats": "true", "allow_group_chats": "true", "allow_channel_chats": "true"})
    return res["id"]


def send_to_user(token: str, user_id: int, png: bytes, text: str, webapp_url: str, filename: str) -> None:
    """Картинка экспресса пользователю в чат с ботом — оттуда обычное «Переслать»/«Поделиться» в любые приложения."""
    import json

    markup = {"inline_keyboard": [[{"text": "Открыть приложение", "web_app": {"url": webapp_url}}]]}
    _bot(token, "sendPhoto", data={"chat_id": str(user_id), "caption": text[:1024], "reply_markup": json.dumps(markup)},
         files={"photo": (filename, png, "image/png")})
