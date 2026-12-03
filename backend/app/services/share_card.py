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
    """«Футбол · Англия · Английская Премьер-лига» — вид спорта, страна и турнир события."""
    sport = SPORT_RU.get(leg.get("sport") or "", leg.get("sport") or "")
    country = leg.get("country")
    tournament = leg.get("tournament")
    if country and tournament and country.lower() in tournament.lower():
        country = None  # «Россия · Чемпионат России» — страна уже в названии
    return " · ".join(x for x in (sport, country, tournament) if x)


ASSETS = Path(__file__).resolve().parent.parent / "assets"
BOOK_ICONS = {"1xbet": "1xbet.png", "winline": "winline.png", "olimp": "olimpbet.png"}


@lru_cache(maxsize=256)
def _icon(path: str, size: int) -> Image.Image | None:
    try:
        im = Image.open(path).convert("RGBA")
    except (OSError, ValueError):
        return None
    im.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2), im)
    return canvas


def book_icon(name: str | None, size: int) -> Image.Image | None:
    key = (name or "").lower()
    file = next((f for prefix, f in BOOK_ICONS.items() if key.startswith(prefix)), None)
    if file is None:
        return None
    im = _icon(str(ASSETS / "bookmakers" / file), size)
    if im is None:
        return None
    mask = Image.new("L", (size, size), 0)  # скруглённые углы, как в приложении
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 4, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def team_logo(url: str | None, media_dir: str | None, size: int) -> Image.Image | None:
    """Эмблема из локального хранилища (/media/logos/…); внешние адреса не скачиваются при отрисовке."""
    if not url or not media_dir or not url.startswith("/media/"):
        return None
    path = Path(media_dir) / url[len("/media/"):]
    return _icon(str(path), size) if path.is_file() else None


def caption(payload: dict[str, Any], tz: str) -> str:
    """Текст к картинке (подпись сообщения и запасной текст)."""
    lines = [f"{payload['title']} · {_date(payload['date'])}"]
    for i, leg in enumerate(payload.get("legs") or [], start=1):
        lines.append(f"{i}) {leg['participantA']} — {leg['participantB']} ({where(leg)}): {leg['outcomeText']} — "
                     f"{leg['odds']:.2f}, {_time(leg['startTimeIso'], tz)}")
    book = _book(payload.get("bookmaker"))
    lines.append(f"Общий кэф {payload['totalOdds']:.2f}" + (f" ({book})" if book else ""))
    return "\n".join(lines)


def render(payload: dict[str, Any], tz: str = "Asia/Almaty", fmt: str = "png", media_dir: str | None = None) -> bytes:
    """PNG (или JPEG) экспресса. payload — версия отчёта с итогами событий (`result`, как отдаёт API)."""
    legs = payload.get("legs") or []
    result = (payload.get("result") or {}).get("status") or "pending"
    totals = [t for t in payload.get("bookmakerTotals") or [] if t.get("available") and t.get("total")]
    head_h = 270 if totals else 210
    leg_h, gap, logo = 214, 16, 44
    height = PAD + head_h + len(legs) * (leg_h + gap) + PAD - gap - 8
    img = Image.new("RGB", (W, height), (255, 255, 255))
    d = ImageDraw.Draw(img)

    # Шапка: заливка по итогу экспресса
    d.rounded_rectangle((PAD - 24, PAD - 24, W - PAD + 24, PAD + head_h - 40), radius=36, fill=TINT.get(result, CARD))
    d.text((PAD, PAD), _fit(d, payload["title"], font(62, "Bold"), 600), font=font(62, "Bold"), fill=INK)
    d.text((PAD, PAD + 82), f"{_date(payload['date'])} · {LABEL.get(result, '')}", font=font(34, "Medium"), fill=(60, 60, 67))
    total = f"{payload['totalOdds']:.2f}"
    tf = font(96, "Bold")
    d.text((W - PAD - d.textlength(total, font=tf), PAD - 6), total, font=tf, fill=INK)
    lab = "общий кэф"
    d.text((W - PAD - d.textlength(lab, font=font(28, "Medium")), PAD + 106), lab, font=font(28, "Medium"), fill=MUTED)
    if totals:
        best = max(totals, key=lambda t: t["total"])
        x, y0 = PAD, PAD + 160
        for t in totals:
            icon = book_icon(t["bookmaker"], 40)
            if icon is not None:
                img.paste(icon, (x, y0 - 2), icon)
                x += 50
            text = f"{t['total']:.2f}"
            f = font(34, "Bold" if t is best else "Medium")
            d.text((x, y0), text, font=f, fill=INK if t is best else MUTED)
            x += int(d.textlength(text, font=f)) + 44

    # События
    y = PAD + head_h
    for leg in legs:
        st = (leg.get("result") or {}).get("status") or "pending"
        d.rounded_rectangle((PAD - 24, y, W - PAD + 24, y + leg_h), radius=30, fill=TINT.get(st, CARD))
        d.text((PAD, y + 22), _fit(d, where(leg), font(27, "SemiBold"), W - 2 * PAD), font=font(27, "SemiBold"), fill=MUTED)

        # коэффициент со значком конторы — справа
        odds = f"{leg['odds']:.2f}"
        of = font(42, "Bold")
        ow = int(d.textlength(odds, font=of))
        d.text((W - PAD - ow, y + 66), odds, font=of, fill=INK)
        bicon = book_icon((leg.get("oddsQuote") or {}).get("bookmaker"), 40)
        right_block = ow + (52 if bicon is not None else 0)
        if bicon is not None:
            img.paste(bicon, (W - PAD - ow - 52, y + 72), bicon)

        # команды с эмблемами
        nf = font(36, "Bold")
        x, ty = PAD, y + 70
        avail = W - 2 * PAD - right_block - 30
        la = team_logo(leg.get("participantALogoUrl"), media_dir, logo)
        lb = team_logo(leg.get("participantBLogoUrl"), media_dir, logo)
        dash = " — "
        names_w = avail - (logo + 12) * ((la is not None) + (lb is not None)) - d.textlength(dash, font=nf)
        wa, wb = d.textlength(leg["participantA"], font=nf), d.textlength(leg["participantB"], font=nf)
        if wa + wb <= names_w:
            limits = (wa, wb)
        elif min(wa, wb) <= names_w / 2:  # короткое — целиком, длинному — остаток
            limits = (wa, names_w - wa) if wa <= wb else (names_w - wb, wb)
        else:
            limits = (names_w / 2, names_w / 2)
        for i, (lg, name) in enumerate(((la, leg["participantA"]), (lb, leg["participantB"]))):
            if i == 1:
                d.text((x, ty), dash, font=nf, fill=INK)
                x += int(d.textlength(dash, font=nf))
            if lg is not None:
                img.paste(lg, (x, ty - 2), lg)
                x += logo + 12
            text = _fit(d, name, nf, int(limits[i]) + 1)
            d.text((x, ty), text, font=nf, fill=INK)
            x += int(d.textlength(text, font=nf))

        right = (leg.get("result") or {}).get("actualScore") or _time(leg["startTimeIso"], tz)
        rf = font(32, "Medium")
        rw = int(d.textlength(right, font=rf))
        d.text((PAD, y + 136), _fit(d, leg["outcomeText"], font(32), W - 2 * PAD - rw - 40), font=font(32), fill=(60, 60, 67))
        d.text((W - PAD - rw, y + 138), right, font=rf, fill=MUTED)
        y += leg_h + gap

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


def public_url(base: str, report_id: str, secret: str, ext: str = "jpg", version: str | None = None) -> str:
    """version — отпечаток содержимого картинки: Telegram кэширует фото по адресу, поэтому при изменении экспресса
    или оформления адрес меняется (параметр ?v=), и в пересылку уходит новая картинка."""
    from urllib.parse import quote, urlsplit

    parts = urlsplit(base)
    url = f"{parts.scheme}://{parts.netloc}/api/v1/share/{quote(report_id)}/{share_sig(report_id, secret)}.{ext}"
    return f"{url}?v={version}" if version else url


def fingerprint(data: bytes) -> tuple[str, int, int]:
    """(отпечаток, ширина, высота) готовой картинки."""
    import hashlib

    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
    return hashlib.sha1(data).hexdigest()[:12], w, h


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


def prepare_message(token: str, user_id: int, photo_url: str, text: str, width: int | None = None,
                    height: int | None = None) -> str:
    """Сообщение для окна Telegram «выберите чат» (WebApp.shareMessage): фото экспресса, подпись, кнопка бота.
    Возвращает id подготовленного сообщения."""
    import json
    import uuid

    result = {"type": "photo", "id": uuid.uuid4().hex[:32], "photo_url": photo_url, "thumbnail_url": photo_url,
              "caption": text[:1024],
              "reply_markup": {"inline_keyboard": [[{"text": "Открыть SPORTIQ", "url": bot_link(token)}]]}}
    if width and height:  # размеры заранее — Telegram сразу показывает фото в нужной пропорции
        result.update(photo_width=width, photo_height=height)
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
