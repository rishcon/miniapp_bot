"""Резервный поиск фактов через Google Search API (SerpApi, engine=google), раздел 6 задачи.

Используется только если у основных источников нет сведений (нет новостей/травм по событию
экспресса) и есть свободная квота. Результаты — заголовок, ссылка на первоисточник, сниппет,
дата публикации (если указана) и дата получения — сохраняются как публикации источника
«google-search» и проходят через существующее ИИ-извлечение (app/ai/news.py).
Сниппет не считается подтверждённым фактом: степень подтверждения для таких публикаций
ограничена «сообщают СМИ».
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, Publication, utcnow
from app.providers.serpapi import SerpApiClient
from app.services.google_sports_sync import Fetched, fetch

SOURCE_ID = "google-search"

TOPICS = {
    "injuries": "{home} vs {away} injury news team news",
    "lineups": "{home} vs {away} confirmed lineup",
    "coach": "{team} coach sacked appointed",
    "postponed": "{home} vs {away} postponed",
    "prize": "{tournament} prize money",
    "stadium": "{venue} stadium",
}

_REL = re.compile(r"(\d+)\s+(minute|hour|day|week)s?\s+ago", re.IGNORECASE)


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """«3 days ago», «Nov 27, 2026», «2026-11-27» → UTC. Неизвестный формат — None (дата не выдумывается)."""
    if not text:
        return None
    now = now or utcnow()
    m = _REL.search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        return now - timedelta(**{f"{unit}s": n})
    for fmt in ("%b %d, %Y", "%d %b %Y", "%Y-%m-%d", "%B %d, %Y"):
        try:
            return datetime.strptime(text.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def query_for(match: Match, topic: str) -> str:
    p = match.payload
    return TOPICS[topic].format(home=p["participantA"], away=p["participantB"], team=p["participantA"],
                                tournament=p.get("tournament", ""), venue=p.get("venue", ""))


def results(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Новости и органическая выдача: title, link, snippet, source, date."""
    items = []
    for r in (body.get("top_stories") or []) + (body.get("news_results") or []) + (body.get("organic_results") or []):
        link = r.get("link")
        if not link or not link.startswith(("http://", "https://")):
            continue
        items.append({"title": (r.get("title") or "")[:500], "link": link, "snippet": (r.get("snippet") or "")[:600],
                      "source": r.get("source") or (r.get("displayed_link") or "").split("/")[0], "date": r.get("date")})
    return items


def search_match(db: Session, client: SerpApiClient | None, settings: Settings, match: Match, topic: str = "injuries",
                 *, dry_run: bool = False, recent: str = "qdr:w") -> tuple[int, Fetched]:
    """Один поиск; новые результаты сохраняются как публикации. Возвращает число новых."""
    params = {"engine": "google", "q": query_for(match, topic), "hl": settings.serpapi_hl, "gl": settings.serpapi_gl,
              "num": 10, "tbs": recent}
    got = fetch(db, client, settings, params, "search", timedelta(hours=settings.serpapi_ttl_news_hours), dry_run=dry_run)
    if not got.data:
        return 0, got
    known = set(db.scalars(select(Publication.url)))
    added = 0
    for r in results(got.data):
        if r["link"] in known:
            continue
        summary = r["snippet"] + (f" [Источник: {r['source']}]" if r["source"] else "")
        db.add(Publication(source_id=SOURCE_ID, url=r["link"][:1000], title=r["title"] or r["link"], summary=summary,
                           language=settings.serpapi_hl[:5], published_at=parse_date(r["date"], got.fetched_at)))
        known.add(r["link"])
        added += 1
    db.commit()
    return added, got


def sports_results_summary(body: dict[str, Any]) -> dict[str, Any]:
    """Что вернул блок sports_results обычного поиска (для проверки волейбола и тенниса)."""
    sr = body.get("sports_results") or {}
    league = sr.get("league") or {}
    return {"present": bool(sr), "title": sr.get("title"), "games": len(sr.get("games") or []),
            "standings_rows": len(league.get("standings") or []), "keys": sorted(sr)}
