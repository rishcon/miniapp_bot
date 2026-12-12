"""Прогнозы из Telegram-каналов (с 12.12.2026): посты → ставки (ИИ читает текст и купон-картинку) → ExpertTip
site=telegram, автор — канал.

Режим наблюдения (EXPERTS_OBSERVE_SITES, заморозка правил до конца декабря): прогнозы видны в «Мнениях экспертов»,
рассчитываются и попадают в experts-stats, но не влияют ни на отбор экспрессов, ни на вывод ИИ по мнениям.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import DataSource, TelegramPost, utcnow
from app.providers.telegram import TelegramAuthError, TelegramError, TelegramReader, parse_refs
from app.services.expert_ai import VideoPicks, _ai_budget, _log_call, _reasoning, _utc, save_picks

log = logging.getLogger(__name__)
SITE = "telegram"
TEXT_LIMIT = 6000

# пост похож на прогноз: ставочные слова или обозначения рынков (П1, ТБ 2.5, Ф1(-1.5), ИТБ…)
_TIP = re.compile(
    r"прогноз|ставк|ставим|кэф|коэф|экспресс|ординар|купон|тотал|фора|\bп[12]\b|\bх2\b|\b1х\b|\bит?[бм]\d?\b|"
    r"\b[тф][бм12]\b|обе\s+забьют|победа|исход", re.IGNORECASE)
_LIVE = re.compile(r"\bлайв\b|\blive\b", re.IGNORECASE)

EXTRACT_PROMPT = (
    "Ты разбираешь пост Telegram-канала с прогнозами на спорт: текст поста и, если приложена, картинка "
    "(чаще всего скриншот купона букмекера: команды, ставка, коэффициент). Выпиши только ставки, которые автор "
    "рекомендует до начала матча; в купоне-экспрессе — каждое событие отдельно. Лайв-ставки (сделанные по ходу "
    "матча, «лайв», текущий счёт на купоне) не выписывай. Не добавляй ставки от себя. Команды пиши по-русски в "
    "общепринятом написании, первой — хозяев (как в купоне). Ставки на угловые, карточки, статистику игроков, "
    "точный счёт и таймы записывай как есть словами. Если в посте нет прогноза (новости, реклама, итоги, "
    "розыгрыши) — пустой список. Доводы — только из текста поста; если их нет, напиши «Без пояснений».")


def is_tip(text: str, has_photo: bool) -> bool:
    """Кандидат в прогноз: ставочные слова в тексте или картинка без текста (купон без подписи)."""
    if text and _TIP.search(text):
        return True
    return has_photo and len(text.strip()) < 15


def _media_dir(settings: Settings) -> Path:
    path = Path(settings.media_dir) / "telegram"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _drop_image(post: TelegramPost) -> None:
    if post.image_path and os.path.exists(post.image_path):
        try:
            os.remove(post.image_path)
        except OSError:
            pass
    post.image_path = None


def collect_posts(db: Session, settings: Settings, now: datetime | None = None, reader: Any = None) -> dict[str, Any]:
    """Новые посты каналов → telegram_posts (картинки — только у постов-кандидатов, на диск до разбора)."""
    now = now or utcnow()
    refs = parse_refs(settings.telegram_channels)
    counts: dict[str, Any] = {"channels": len(refs), "posts": 0, "new": 0, "skipped": 0}
    if not refs:
        return counts
    try:
        reader = reader or TelegramReader(settings.telegram_api_id, settings.telegram_api_hash,
                                          settings.telegram_session_file)
        since = now - timedelta(hours=settings.telegram_max_age_hours)
        posts, errors = reader.fetch(refs, since, settings.telegram_posts_per_channel,
                                     lambda text: is_tip(text, True))
    except TelegramAuthError as exc:
        counts["authError"] = str(exc)
        _source(db, counts)
        return counts
    except TelegramError as exc:
        counts["error"] = str(exc)
        _source(db, counts)
        return counts
    if errors:
        counts["errors"] = errors
    for p in posts:
        counts["posts"] += 1
        pid = f"{p.channel_id}:{p.msg_id}"
        if db.get(TelegramPost, pid) is not None:
            continue
        candidate = is_tip(p.text, p.photo is not None) and not (_LIVE.search(p.text or "") and p.photo is None)
        row = TelegramPost(id=pid, channel=p.channel[:200], channel_ref=p.ref[:200], url=p.url[:300],
                           published_at=p.date, text=(p.text or "")[:TEXT_LIMIT], created_at=now,
                           status="new" if candidate else "skipped")
        if candidate and p.photo:
            path = _media_dir(settings) / f"{pid.replace(':', '_')}.jpg"
            path.write_bytes(p.photo)
            row.image_path = str(path)
        db.add(row)
        counts["new" if candidate else "skipped"] += 1
    db.commit()
    _source(db, counts)
    return counts


def _source(db: Session, counts: dict[str, Any]) -> None:
    src = db.get(DataSource, SITE) or DataSource(id=SITE, name="Telegram-каналы", scope="", status="offline")
    if src not in db:
        db.add(src)
    if counts.get("authError") or counts.get("error"):
        src.status = "offline"
    else:
        src.status = "degraded" if counts.get("errors") else "online"
        src.last_sync = utcnow()
    src.scope = f"Каналов: {counts.get('channels', 0)}"
    db.commit()


def _input(post: TelegramPost, settings: Settings) -> Any:
    published = _utc(post.published_at)
    head = (f"Канал: {post.channel}\nОпубликован: {published:%Y-%m-%d %H:%M} UTC\n\n"
            f"Текст поста:\n{post.text or '(без текста)'}")
    if not post.image_path or not os.path.exists(post.image_path):
        return head
    data = base64.b64encode(Path(post.image_path).read_bytes()).decode()
    return [{"role": "user", "content": [
        {"type": "input_text", "text": head + "\n\nК посту приложена картинка (ниже)."},
        {"type": "input_image", "image_url": f"data:image/jpeg;base64,{data}"}]}]


def extract_post(db: Session, settings: Settings, post: TelegramPost, client: Any = None,
                 now: datetime | None = None) -> int:
    """Ставки поста → ExpertTip(site=telegram). Возвращает число привязанных к матчам ставок."""
    from app.ai.explainer import make_client

    now = now or utcnow()
    client = client or make_client(settings)
    model = (settings.telegram_vision_model or settings.ai_model) if post.image_path else settings.ai_model
    post.attempts += 1
    try:
        resp = client.responses.parse(model=model, instructions=EXTRACT_PROMPT, input=_input(post, settings),
                                      text_format=VideoPicks, max_output_tokens=4000, reasoning=_reasoning(settings))
    except Exception as exc:  # noqa: BLE001 — сеть/лимит: повтор в следующем цикле (до 3 попыток)
        _log_call(db, "telegram_extract", post.id, "error", error=str(exc))
        post.status = "error" if post.attempts >= 3 else "new"
        post.error = str(exc)[:500]
        if post.status == "error":
            _drop_image(post)
        db.commit()
        return 0
    parsed: VideoPicks | None = getattr(resp, "output_parsed", None)
    _log_call(db, "telegram_extract", post.id, "ok" if parsed else "error", getattr(resp, "usage", None))
    if parsed is None:
        post.status = "error" if post.attempts >= 3 else "new"
        if post.status == "error":
            _drop_image(post)
        db.commit()
        return 0
    post.picks = [p.model_dump() for p in parsed.picks]
    linked = save_picks(db, SITE, post.id, post.channel or post.channel_ref, SITE, post.url,
                        _utc(post.published_at) or now, parsed.picks, now, prematch_only=True)
    post.status = "done" if parsed.picks else "no_picks"
    post.processed_at, post.error = now, None
    _drop_image(post)
    db.commit()
    return linked


def extract_pending(db: Session, settings: Settings, client: Any = None) -> dict[str, int]:
    out = {"posts": 0, "linked": 0}
    rows = db.scalars(select(TelegramPost).where(TelegramPost.status == "new")
                      .order_by(TelegramPost.published_at.desc()).limit(settings.telegram_max_images_per_cycle)).all()
    for post in rows:
        if not _ai_budget(db, settings):
            break
        out["posts"] += 1
        out["linked"] += extract_post(db, settings, post, client)
    return out


def cleanup(db: Session, now: datetime | None = None) -> int:
    """Картинки старых непрочитанных постов (ИИ не успел за 3 суток) — удалить; пост больше не разбирается."""
    now = now or utcnow()
    rows = db.scalars(select(TelegramPost).where(TelegramPost.status == "new",
                                                 TelegramPost.published_at < now - timedelta(days=3))).all()
    for post in rows:
        post.status = "skipped"
        _drop_image(post)
    db.commit()
    return len(rows)


def run(db: Session, settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    report: dict[str, Any] = {"collect": collect_posts(db, settings, now)}
    if settings.ai_key:
        report["extract"] = extract_pending(db, settings)
    report["cleanup"] = cleanup(db, now)
    return report
