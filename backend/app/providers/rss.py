"""RSS-ленты спортивных СМИ (разрешённые источники, раздел 7 ТЗ).

Проверены 29.11.2026: лента отвечает 200 и содержит элементы <item>.
Сохраняются только заголовок, ссылка на конкретную публикацию и краткое
описание из самой ленты — полный текст статей не загружается.
XML разбирается через defusedxml (лента — недоверенные данные).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from defusedxml import ElementTree as SafeET

from app.providers.base import ProviderError


@dataclass(frozen=True)
class Feed:
    id: str
    name: str
    url: str
    language: str
    sports: tuple[str, ...]


FEEDS: list[Feed] = [
    Feed("bbc-football", "BBC Sport", "https://feeds.bbci.co.uk/sport/football/rss.xml", "en", ("football",)),
    Feed("bbc-basketball", "BBC Sport", "https://feeds.bbci.co.uk/sport/basketball/rss.xml", "en", ("basketball",)),
    Feed("bbc-tennis", "BBC Sport", "https://feeds.bbci.co.uk/sport/tennis/rss.xml", "en", ("tennis",)),
    Feed("espn-soccer", "ESPN", "https://www.espn.com/espn/rss/soccer/news", "en", ("football",)),
    Feed("espn-nba", "ESPN", "https://www.espn.com/espn/rss/nba/news", "en", ("basketball",)),
    Feed("espn-nhl", "ESPN", "https://www.espn.com/espn/rss/nhl/news", "en", ("hockey",)),
    Feed("guardian-football", "The Guardian", "https://www.theguardian.com/football/rss", "en", ("football",)),
    Feed("sports-ru", "Sports.ru", "https://www.sports.ru/rss/topnews.xml", "ru", ("football", "hockey", "basketball", "volleyball", "tennis")),
    Feed("championat", "Чемпионат", "https://www.championat.com/rss/news/", "ru", ("football", "hockey", "basketball", "volleyball", "tennis")),
    Feed("sport-express", "Спорт-Экспресс", "https://www.sport-express.ru/services/materials/news/se/", "ru", ("football", "hockey", "basketball", "volleyball", "tennis")),
    Feed("rsport", "РИА Спорт", "https://rsport.ria.ru/export/rss2/index.xml", "ru", ("football", "hockey", "basketball", "volleyball", "tennis")),
]
FEEDS_BY_ID = {f.id: f for f in FEEDS}

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
MAX_SUMMARY = 600


def clean(text: str | None) -> str:
    return _SPACE.sub(" ", html.unescape(_TAG.sub(" ", text or ""))).strip()


@dataclass(frozen=True)
class Item:
    url: str
    title: str
    summary: str
    published_at: datetime | None


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def parse_feed(content: bytes) -> list[Item]:
    try:
        root = SafeET.fromstring(content)
    except Exception as exc:  # noqa: BLE001 — любой сбой разбора = ошибка источника
        raise ProviderError(f"RSS не разобран: {type(exc).__name__}") from exc
    items = []
    for node in root.iter("item"):
        link = clean(node.findtext("link")) or clean(node.findtext("guid"))
        title = clean(node.findtext("title"))
        if not link.startswith(("http://", "https://")) or not title:
            continue
        items.append(Item(url=link, title=title[:500], summary=clean(node.findtext("description"))[:MAX_SUMMARY],
                          published_at=_date(node.findtext("pubDate"))))
    return items


def fetch_feed(feed: Feed, transport: httpx.BaseTransport | None = None) -> list[Item]:
    try:
        with httpx.Client(timeout=20.0, transport=transport, follow_redirects=True,
                          headers={"User-Agent": "SPORTIQ-RSS/0.1 (personal use)"}) as http:
            response = http.get(feed.url)
    except httpx.HTTPError as exc:
        raise ProviderError(f"{feed.id}: сетевая ошибка {type(exc).__name__}", retryable=True) from exc
    if response.status_code != 200:
        raise ProviderError(f"{feed.id}: HTTP {response.status_code}")
    if len(response.content) > 5_000_000:
        raise ProviderError(f"{feed.id}: слишком большой ответ")
    return parse_feed(response.content)
