"""Сетевой клиент Flashscore — только технически открытые ресурсы и только при наличии прав.

Право на автоматизированное использование данных (30.11.2026): публичного API или опубликованной
лицензии не найдено; условия Flashscore (https://www.flashscore.com/terms) запрещают встраивание,
агрегацию, скрапинг и воссоздание содержимого без явного согласия. Поэтому клиент создаётся только
при FLASHSCORE_NETWORK_ENABLED=true и непустом FLASHSCORE_USAGE_PERMISSION (ссылка на разрешение).

Проверено обычными запросами без cookies и токенов (30.11.2026):
- страницы www.flashscorekz.com: /football/ (страны), /football/<страна>/ (турниры),
  /football/<страна>/<турнир>/ (встроенные фиды results/fixtures текущего сезона),
  /football/<страна>/<турнир>-<сезон>/results/ (последние ~109 матчей прошлого сезона) — 200;
- GraphQL 46.ds.lsapp.eu/pq_graphql: lph (сезоны), dsos2 (сводная статистика матча), dlie2 (составы),
  dmpe2 (отсутствующие), epmsse/epmsd (статистика игроков) — 200;
- текстовые фиды *.flashscore.ninja (таблица, статистика по таймам, события, H2H) — 401 без x-fsign.
  Заголовок x-fsign — механизм контроля доступа; клиент его не отправляет, к фидам не обращается;
- коэффициенты global.ds.lsapp.eu — 400 (не используются).
Любой ответ 401/403/429 или страница CAPTCHA останавливает обращения к этому типу ресурса.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import httpx

from app.providers.flashscore.graphql_parser import categorize, has_errors, load_json
from app.providers.flashscore.har_importer import Document
from app.providers.flashscore.text_parser import embedded_feeds

USER_AGENT = "SPORTIQ/0.2 (+https://github.com/rishcon/miniapp_bot)"
DENIED = {401, 403, 429}
# Разрешённый набор GraphQL-запросов (проверены без заголовков доступа)
GRAPHQL_HASHES = {"lph": "seasons", "dsos2": "event_stats_summary", "dlie2": "lineups", "dmpe2": "missing_players",
                  "epmsse": "player_stats_meta", "epmsd": "player_stats_values",
                  # из HAR предстоящего матча (30.11.2026): вероятные составы, место в таблице и форма, бомбардиры
                  "dplie": "predicted_lineups", "dsof": "form_positions", "dtsce": "top_scorers"}
# Коэффициенты: открытый GraphQL с теми же параметрами региона, что передаёт браузер (не заголовок доступа)
ODDS_HASHES = {"oce": "odds"}
MEDIA_PREFIX = "https://static.flashscore.com/res/image/data/"


class FlashscoreAccessNotPermitted(RuntimeError):
    """Нет права на автоматизированное использование данных — сетевой сбор не запускается."""


class FlashscoreAccessDenied(RuntimeError):
    """Источник ответил отказом (401/403/429/CAPTCHA) — обращения к ресурсу прекращаются."""

    def __init__(self, resource: str, status: int, url: str) -> None:
        super().__init__(f"{resource}: HTTP {status} ({url})")
        self.resource, self.status, self.url = resource, status, url


class FlashscoreBudgetExhausted(RuntimeError):
    pass


class FlashscoreClient:
    def __init__(self, *, site_url: str, graphql_url: str, project_id: str, permission: str, enabled: bool,
                 interval_sec: float = 3.0, max_requests: int = 40, blocked: set[str] | None = None,
                 odds_url: str = "https://global.ds.lsapp.eu/odds/pq_graphql", geo_code: str = "KZ",
                 geo_subdivision: str = "KZ71", max_media: int = 0,
                 extra_odds_geos: tuple[tuple[str, str], ...] = (),
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if not enabled or not permission.strip():
            raise FlashscoreAccessNotPermitted(
                "Сетевой сбор Flashscore выключен: нет подтверждённого права на автоматизированное использование данных "
                "(FLASHSCORE_NETWORK_ENABLED и FLASHSCORE_USAGE_PERMISSION).")
        self.site_url, self.graphql_url, self.project_id = site_url.rstrip("/"), graphql_url, project_id
        self.odds_url, self.geo_code, self.geo_subdivision = odds_url, geo_code, geo_subdivision
        # Набор контор зависит от региона: KZ — 1xBet.kz/Fonbet.kz/Oinabet, RU — Winline.ru (проверено 02.12.2026)
        self.extra_odds_geos = tuple(extra_odds_geos)
        self.max_media, self.media_requests = max_media, 0
        self.interval, self.max_requests = interval_sec, max_requests
        self.blocked = set(blocked or ())
        self.requests = 0
        self._sleep, self._clock, self._last = sleep, clock, None
        self._http = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept-Language": "ru"}, timeout=25,
                                  follow_redirects=True, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> FlashscoreClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # --- низкий уровень -------------------------------------------------------------------

    def _get(self, resource: str, url: str, params: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> httpx.Response:
        if resource in self.blocked:
            raise FlashscoreAccessDenied(resource, 0, url)
        media = resource == "media"  # эмблемы — отдельный лимит, данные не расходуют
        if media and self.media_requests >= self.max_media:
            raise FlashscoreBudgetExhausted(f"лимит эмблем цикла ({self.max_media})")
        if not media and self.requests >= self.max_requests:
            raise FlashscoreBudgetExhausted(f"лимит запросов цикла ({self.max_requests})")
        if self._last is not None:
            wait = self.interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        if media:
            self.media_requests += 1
        else:
            self.requests += 1
        try:
            try:
                r = self._http.get(url, params=params, headers=headers)
            except httpx.TransportError:  # тайм-аут/обрыв — один повтор после паузы (запрос учтён один раз)
                self._sleep(self.interval)
                r = self._http.get(url, params=params, headers=headers)
        finally:
            self._last = self._clock()
        text_head = "" if media else r.text[:20000].lower()
        if r.status_code in DENIED or "captcha" in text_head:
            self.blocked.add(resource)
            raise FlashscoreAccessDenied(resource, r.status_code, url)
        r.raise_for_status()
        return r

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    # --- страницы --------------------------------------------------------------------------

    def page(self, path: str) -> str:
        return self._get("page", self.site_url + path).text

    def page_documents(self, path: str) -> list[Document]:
        """Встроенные фиды страницы турнира/сезона → документы для существующих нормализаторов."""
        html = self.page(path)
        when = self._now()
        out = []
        for name, feed in embedded_feeds(html).items():
            cat = {"results": "results", "fixtures": "fixtures", "summary-results": "results_recent",
                   "summary-fixtures": "fixtures_recent"}.get(name)
            if cat:
                out.append(Document("page_feed", cat, self.site_url + path, {}, when, 200, feed, meta={"feed": name, "page": path}))
        return out

    # --- GraphQL ---------------------------------------------------------------------------

    def graphql(self, hash_value: str, ref: str, **params: str) -> Document | None:
        if hash_value not in GRAPHQL_HASHES:
            raise ValueError(f"запрос {hash_value} не входит в проверенный набор")
        q = {"_hash": hash_value, **params}
        if hash_value != "epmsd":
            q.setdefault("projectId", self.project_id)
        r = self._get("graphql", self.graphql_url, params=q,
                      headers={"Origin": self.site_url, "Referer": self.site_url + "/"})
        data = load_json(r.text)
        if data is None or has_errors(data) or not data.get("data"):
            return None
        safe = {k: v for k, v in q.items() if k in ("_hash", "eventId", "tournamentId", "tournamentStageId", "providerId")}
        return Document("graphql", categorize(hash_value, data), self.graphql_url, safe, self._now(), r.status_code,
                        r.text, data=data, ref=ref)

    def _odds_raw(self, event_id: str, geo: str, subdivision: str) -> dict[str, Any] | None:
        q = {"_hash": "oce", "eventId": event_id, "projectId": self.project_id, "geoIpCode": geo,
             "geoIpSubdivisionCode": subdivision}
        r = self._get("odds", self.odds_url, params=q, headers={"Origin": self.site_url, "Referer": self.site_url + "/"})
        data = load_json(r.text)
        if data is None or has_errors(data):
            return None
        return data

    def odds(self, event_id: str) -> Document | None:
        """Коэффициенты основного региона + конторы дополнительных регионов одним ответом.
        Если запрос дополнительного региона не удался, ответ помечается `_partialGeos`: котировки тех контор
        не считаются снятыми с линии."""
        data = self._odds_raw(event_id, self.geo_code, self.geo_subdivision)
        if data is None or not (data.get("data") or {}).get("findOddsByEventId"):
            return None
        missing = []
        for geo, sub in self.extra_odds_geos:
            try:
                extra = self._odds_raw(event_id, geo, sub)
            except (httpx.HTTPError, FlashscoreBudgetExhausted):
                extra = None
            if extra is None:
                missing.append(geo)
                continue
            merge_odds(data, extra)
        if missing:
            data["_partialGeos"] = missing
        return Document("graphql", "odds", self.odds_url, {"_hash": "oce", "eventId": event_id}, self._now(),
                        200, json.dumps(data, ensure_ascii=False), data=data, ref=event_id)

    def media(self, path: str) -> bytes:
        """Эмблема по имени файла из ответов (OA/OB, IPU, images[].path). Отдельный лимит на цикл."""
        import re

        if not re.fullmatch(r"[A-Za-z0-9_-]+\.(png|svg|jpg|webp)", path or ""):
            raise ValueError(f"недопустимое имя файла эмблемы: {path!r}")
        return self._get("media", MEDIA_PREFIX + path).content

    def seasons(self, tournament_id: str, stage_id: str) -> Document | None:
        return self.graphql("lph", tournament_id, tournamentId=tournament_id, tournamentStageId=stage_id)

    def match_documents(self, event_id: str, parts: tuple[str, ...]) -> list[Document]:
        out = []
        for part in parts:
            if part == "player_stats":
                for h, extra in (("epmsse", {}), ("epmsd", {"providerId": "7"})):
                    d = self.graphql(h, event_id, eventId=event_id, **extra)
                    if d:
                        out.append(d)
                continue
            if part == "odds":
                d = self.odds(event_id)
                if d:
                    out.append(d)
                continue
            h = {"summary_stats": "dsos2", "lineups": "dlie2", "missing": "dmpe2", "predicted": "dplie",
                 "form": "dsof", "scorers": "dtsce"}[part]
            d = self.graphql(h, event_id, eventId=event_id)
            if d:
                out.append(d)
        return out


def links_from_html(html: str, prefix: str) -> list[tuple[str, str]]:
    """Ссылки вида <a ... href="/football/...">Название — (путь, название)."""
    import re

    pat = re.compile(r'<a[^>]*href="(' + re.escape(prefix) + r'[a-z0-9-]+/)"[^>]*>\s*([^<]{1,80})')
    seen: dict[str, str] = {}
    for path, name in pat.findall(html):
        seen.setdefault(path, name.strip())
    return list(seen.items())


def describe(resp: Any) -> str:  # pragma: no cover — для логов
    return f"{getattr(resp, 'status_code', '?')}"


def merge_odds(base: dict[str, Any], extra: dict[str, Any]) -> None:
    """Добавляет в ответ oce конторы и котировки другого региона (без повторов по ID конторы)."""
    root = base["data"]["findOddsByEventId"]
    other = ((extra.get("data") or {}).get("findOddsByEventId")) or {}
    have = {g.get("bookmakerId") for g in root.get("odds") or []}
    have |= {(b.get("bookmaker") or {}).get("id") for b in (root.get("settings") or {}).get("bookmakers") or []}
    new_books = [b for b in (other.get("settings") or {}).get("bookmakers") or []
                 if (b.get("bookmaker") or {}).get("id") not in have]
    if new_books:
        root.setdefault("settings", {}).setdefault("bookmakers", []).extend(new_books)
    root.setdefault("odds", []).extend(g for g in other.get("odds") or [] if g.get("bookmakerId") not in have)

