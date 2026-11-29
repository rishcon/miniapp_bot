"""Сбор новостей из RSS и привязка к матчам экспрессов.

Ленты опрашиваются раз в час; публикации старше RETENTION_DAYS удаляются
(хранится только заголовок, ссылка и описание из ленты). Сведения из новостей
извлекаются ИИ только для событий экспрессов — это ограничивает расход токенов.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.news import extract_match_news
from app.config import Settings
from app.models import Match, Publication, SyncRun, utcnow
from app.providers.base import ProviderError
from app.providers.rss import FEEDS, Feed, fetch_feed
from app.services.weather import express_match_ids

logger = logging.getLogger("sportiq.news")

RETENTION_DAYS = 14


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def collect_feeds(db: Session, feeds: list[Feed] | None = None, transport: Any = None) -> dict[str, int]:
    """Опрос лент; новые публикации сохраняются (дубли по URL исключены)."""
    result: dict[str, int] = {}
    known = set(db.scalars(select(Publication.url)))
    for feed in feeds or FEEDS:
        run = SyncRun(provider="rss", sport="all", kind="rss", params={"feed": feed.id})
        db.add(run)
        try:
            items = fetch_feed(feed, transport=transport)
        except ProviderError as exc:
            run.status, run.error = "error", str(exc)
            result[feed.id] = -1
        else:
            added = 0
            for item in items:
                if item.url in known:
                    continue
                db.add(Publication(source_id=feed.id, url=item.url[:1000], title=item.title, summary=item.summary,
                                   language=feed.language, published_at=item.published_at))
                known.add(item.url)
                added += 1
            run.status, run.items_received, run.items_saved = "ok", len(items), added
            result[feed.id] = added
        run.finished_at = utcnow()
        db.commit()
    db.execute(delete(Publication).where(Publication.published_at < utcnow() - timedelta(days=RETENTION_DAYS)))
    db.commit()
    return result


def refresh_express_news(db: Session, settings: Settings, now: datetime | None = None, client: Any = None) -> int:
    """Сведения из новостей для предстоящих событий экспрессов."""
    now = now or utcnow()
    done = 0
    for match_id in sorted(express_match_ids(db)):
        match = db.get(Match, match_id)
        if match is None or match.status != "upcoming" or _utc(match.start_time) < now:
            continue
        if extract_match_news(db, match, settings, client) is not None:
            done += 1
    return done
