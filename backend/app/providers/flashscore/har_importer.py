"""Импорт сохранённых ответов Flashscore из HAR-файла (без сетевых запросов).

Из HAR берутся только тело ответа, адрес без лишних параметров и время запроса. Заголовки,
cookies, токены, параметры запроса вне белого списка не читаются и никуда не сохраняются.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.providers.flashscore.graphql_parser import categorize, has_errors, load_json
from app.providers.flashscore.text_parser import embedded_feeds, looks_like_feed

FLASHSCORE_HOST = re.compile(r"(^|\.)(flashscore\.ninja|lsapp\.eu)$")
PAGE_HOST = re.compile(r"(^|\.)flashscore[a-z]*\.(com|kz|ru|co\.uk|de|es|fr|it|pl)$")
# только идентификаторы сущностей; geoIp*, projectId и прочее отбрасываются
SAFE_PARAMS = ("_hash", "eventId", "tournamentId", "tournamentStageId", "bookmakerId", "betType", "betScope", "providerId")

FEED_PREFIXES = [  # порядок важен: более длинные префиксы раньше
    ("df_to_", "standings"), ("to_", "standings"), ("df_sui_", "summary"), ("df_st_", "team_stats"),
    ("df_lc_", "commentary"), ("df_hh_", "h2h"), ("dc_", "detail_header"), ("df_hi_", "highlights"),
    ("df_dos_", "streaming"), ("tx_", "hashes"), ("mc_", "service"), ("cmc_", "service"), ("r_", "service"),
]


@dataclass
class Document:
    kind: str  # feed | graphql | page_feed
    category: str
    url: str  # без query, кроме белого списка
    params: dict[str, str]
    fetched_at: datetime
    http_status: int
    body: str
    data: dict[str, Any] | None = None
    ref: str | None = None  # ID матча/турнира, к которому относится ответ
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        """Хеш тела вместе со ссылкой на матч/турнир: одинаковые ответы разных матчей — разные документы."""
        return hashlib.sha256(f"{self.ref or ''}\n{self.body}".encode("utf-8")).hexdigest()


def _body(entry: dict[str, Any]) -> str:
    c = entry.get("response", {}).get("content", {}) or {}
    text = c.get("text") or ""
    if c.get("encoding") == "base64" and text:
        try:
            return base64.b64decode(text).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return ""
    return text


def _when(entry: dict[str, Any]) -> datetime:
    raw = entry.get("startedDateTime")
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return datetime.now(timezone.utc)


def feed_category(name: str) -> tuple[str, str | None]:
    """Имя фида → категория и ссылка: ID матча (8 символов) или «турнир_стадия» для таблицы турнира."""
    for prefix, cat in FEED_PREFIXES:
        if name.startswith(prefix):
            ids = [p for p in name[len(prefix):].split("_") if len(p) == 8]
            if cat == "standings" and prefix == "to_":
                return cat, "_".join(ids) or None
            return cat, ids[0] if ids else None
    return "unknown", None


def classify(entry: dict[str, Any]) -> list[Document]:
    req = entry.get("request") or {}
    url = urlparse(req.get("url") or "")
    host = url.hostname or ""
    status = int((entry.get("response") or {}).get("status") or 0)
    body = _body(entry)
    if not body or status >= 400:
        return []
    q = {k: v[0] for k, v in parse_qs(url.query).items() if k in SAFE_PARAMS and v}
    clean_url = f"{url.scheme}://{host}{url.path}"
    when = _when(entry)
    if FLASHSCORE_HOST.search(host):
        if "/feed/" in url.path and looks_like_feed(body):
            name = url.path.rsplit("/", 1)[-1]
            cat, ref = feed_category(name)
            return [Document("feed", cat, clean_url, q, when, status, body, ref=ref, meta={"feed": name})]
        if url.path.endswith("pq_graphql"):
            data = load_json(body)
            if data is None or has_errors(data) or not data.get("data"):
                return []
            cat = categorize(q.get("_hash"), data)
            return [Document("graphql", cat, clean_url, q, when, status, body, data=data,
                             ref=q.get("eventId") or q.get("tournamentId"))]
        return []
    if PAGE_HOST.search(host) and "html" in ((entry.get("response") or {}).get("content", {}).get("mimeType") or ""):
        out = []
        for name, feed in embedded_feeds(body).items():
            cat = {"results": "results", "fixtures": "fixtures", "summary-results": "results_recent",
                   "summary-fixtures": "fixtures_recent"}.get(name, f"page_{name}")
            out.append(Document("page_feed", cat, clean_url, {}, when, status, feed, meta={"feed": name, "page": url.path}))
        return out
    return []


def read_har(path: str | Path) -> list[Document]:
    with open(path, encoding="utf-8") as f:
        har = json.load(f)
    docs: list[Document] = []
    for entry in (har.get("log") or {}).get("entries") or []:
        docs.extend(classify(entry))
    return dedupe(docs)


def dedupe(docs: list[Document]) -> list[Document]:
    """Одинаковые тела одной категории (повторные загрузки вкладок) — один документ (последний по времени)."""
    best: dict[tuple[str, str], Document] = {}
    for d in sorted(docs, key=lambda x: x.fetched_at):
        best[(d.category, d.content_hash)] = d
    return sorted(best.values(), key=lambda x: x.fetched_at)


def summarize(docs: list[Document]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for d in docs:
        c = out.setdefault(d.category, {"count": 0, "bytes": 0, "refs": set()})
        c["count"] += 1
        c["bytes"] += len(d.body)
        if d.ref:
            c["refs"].add(d.ref)
    return {k: {**v, "refs": sorted(v["refs"])} for k, v in sorted(out.items())}
