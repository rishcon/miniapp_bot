"""Автоматическая синхронизация футбольных данных Flashscore (только технически открытые категории).

Порядок цикла:
1. соревнования: страницы стран → ссылки турниров → сопоставление с каталогом SPORTIQ;
2. текущие сезоны: страница турнира (встроенные results/fixtures), раз в сутки — список сезонов (GraphQL lph);
3. новые и изменившиеся матчи → архив (football_matches) через существующие нормализаторы;
4. подробности матчей (GraphQL): сводная статистика, составы и схемы, отсутствующие, статистика игроков;
5. история: страницы прошлых сезонов (последние ~109 матчей каждого — больше без закрытых фидов не отдаётся);
6. карточки матчей SPORTIQ создаются/обновляются из архива; расчётные показатели — football_metrics.

Запуск — только при наличии права на автоматизированное использование данных (settings.flashscore_network_allowed).
Ресурсы, ответившие 401/403/429/CAPTCHA, больше не запрашиваются (журнал sync_runs kind=flashscore_blocked).
Прогресс (что уже получено) хранится в БД: source_documents, seasons.availability, football_matches.details.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Competition, DataSource, ExternalEntityLink, Match, SyncRun, utcnow
from app.models.football import FootballMatch, MatchLineup, MatchPlayerStat, MatchTeamStat, Season
from app.providers.flashscore.client import (
    FlashscoreAccessDenied,
    FlashscoreAccessNotPermitted,
    FlashscoreBudgetExhausted,
    FlashscoreClient,
    links_from_html,
)
from app.providers.flashscore.har_importer import Document
from app.providers.flashscore.text_parser import embedded_feeds
from app.services import entity_matching as em
from app.services import flashscore_sync as fs
from app.services.gameday import game_day_iso

log = logging.getLogger("sportiq.flashscore.net")
PROVIDER = "flashscore"
TZ = ZoneInfo("Asia/Almaty")
CARD_WINDOW_BACK = timedelta(days=3)
CARD_WINDOW_AHEAD = timedelta(days=7)
SEASONS_REFRESH = timedelta(days=1)
DISCOVERY_REFRESH = timedelta(days=7)
REGULAR_FINISH = "3"  # стадия Flashscore «Завершён» (без доп. времени и пенальти)
SPORT_PREFIX = {"football": "/football/", "hockey": "/hockey/", "tennis": "/tennis/", "basketball": "/basketball/",
                "volleyball": "/volleyball/"}
# Виды спорта, у которых каталог — турниры с постоянной страницей (теннис: категории, страницы — у каждого турнира)
LEAGUE_SPORTS = {"football", "hockey", "basketball", "volleyball"}
# Части подробностей, которые есть у вида спорта (HAR 01.12.2026: у хоккея нет вероятных составов,
# бомбардиров и статистики игроков в открытом GraphQL)
SPORT_PARTS = {"football": None, "hockey": {"odds", "missing", "form", "lineups", "summary_stats"},
               "tennis": {"odds", "form", "summary_stats"},
               "basketball": {"odds", "missing", "form", "lineups", "summary_stats"},
               # волейбол (HAR 01.12.2026): у завершённого матча открыты только коэффициенты, у предстоящего — форма
               "volleyball": {"odds", "form"}}
TENNIS_RESULT_WINDOW = timedelta(days=2)  # после матча коэффициенты запрашиваются, пока источник не рассчитает итоги
TENNIS_RESULT_POLL = timedelta(hours=1)
HOCKEY_PERIODS = ("1-й период", "2-й период", "3-й период")
BASKETBALL_PERIODS = ("1-я четверть", "2-я четверть", "3-я четверть", "4-я четверть")


# Страницы турниров, которые автоматический поиск находит неверно или не находит (проверено вручную 01.12.2026):
# AmeriCup — в разделе «Мир», а не у страны «Америка»; женский Евробаскет автоматически совпадал с
# «Чемпионатом малых государств Европы»; женские лиги Австралии и Турции — сокращения (WNBL, TKBL).
MANUAL_PAGES = {
    "bk-americup-men": "/basketball/world/americup/",
    "bk-americup-women": "/basketball/world/americup-women/",
    "bk-eurobasket-women": "/basketball/europe/eurobasket-women/",
    "bk-aus-wnbl": "/basketball/australia/wnbl-women/",
    "bk-tur-kbsl": "/basketball/turkey/tkbl-women/",
    # волейбол: континентальные чемпионаты в каталоге со страной «Мир», у Flashscore — в разделах континентов;
    # PlusLiga переименована в TAURON Liga
    "vb-continental-europe-men": "/volleyball/europe/european-championships/",
    "vb-continental-europe-women": "/volleyball/europe/european-championships-women/",
    "vb-continental-asia-men": "/volleyball/asia/asian-championship/",
    "vb-continental-asia-women": "/volleyball/asia/asian-championship-women/",
    "vb-continental-africa-men": "/volleyball/africa/african-championship/",
    "vb-continental-africa-women": "/volleyball/africa/african-championship-women/",
    "vb-continental-south-america-men": "/volleyball/south-america/south-american-championship/",
    "vb-continental-south-america-women": "/volleyball/south-america/south-american-championship-women/",
    "vb-continental-norceca-men": "/volleyball/north-central-america/norceca-championship/",
    "vb-continental-norceca-women": "/volleyball/north-central-america/norceca-championship-women/",
    "vb-world-championship-women": "/volleyball/world/world-championship-women/",
    "vb-pol-top-men": "/volleyball/poland/tauron-liga/",
}


def ensure_manual_pages(db: Session) -> None:
    for comp_id, path in MANUAL_PAGES.items():
        link = page_link(db, comp_id)
        if link is not None and link.status == "manual" and link.external_id == path:
            continue
        comp = db.get(Competition, comp_id)
        if comp is None:
            continue
        em.set_link(db, PROVIDER, "competition_page", comp_id, path, "manual", name=comp.name, sport=comp.sport,
                    evidence={"rule": "MANUAL_PAGES (проверено вручную 01.12.2026)"})
    db.commit()


def network_sports(settings: Settings) -> tuple[str, ...]:
    """Виды спорта, которые собираются из Flashscore по сети."""
    return tuple(s for s in settings.flashscore_sport_list if s in SPORT_PREFIX and settings.flashscore_for(s))


def _enabled_comps(db: Session, sports: tuple[str, ...]) -> list[Competition]:
    return list(db.scalars(select(Competition).where(Competition.sport.in_(sports), Competition.enabled.is_(True))))


def _sport_of(db: Session, fm: FootballMatch) -> str:
    comp = db.get(Competition, fm.competition_id) if fm.competition_id else None
    return comp.sport if comp else "football"


def _allowed(sport: str, parts: tuple[str, ...]) -> tuple[str, ...]:
    allowed = SPORT_PARTS.get(sport)
    return parts if allowed is None else tuple(p for p in parts if p in allowed)
DENIED_RETRY = {429: timedelta(hours=24)}  # 401/403 — без повторов до ручного сброса


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class NetReport:
    requests: int = 0
    lines: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)

    def add(self, text: str) -> None:
        self.lines.append(text)
        log.info(text)

    def inc(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n


# --- клиент, блокировки, квота -------------------------------------------------------------------


def blocked_resources(db: Session, now: datetime | None = None) -> set[str]:
    now = now or utcnow()
    out = set()
    for run in db.scalars(select(SyncRun).where(SyncRun.provider == PROVIDER, SyncRun.kind == "flashscore_blocked")):
        status = int((run.params or {}).get("status") or 0)
        retry = DENIED_RETRY.get(status)
        if (run.details or {}).get("cleared"):
            continue
        if retry is None or now - _utc(run.started_at) < retry:
            out.add((run.params or {}).get("resource"))
    return out - {None}


def requests_today(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.coalesce(func.sum(SyncRun.requests_made), 0)).where(
        SyncRun.provider == PROVIDER, SyncRun.kind.like("flashscore_net%"), SyncRun.started_at >= start)) or 0)


def make_client(db: Session, settings: Settings, max_requests: int | None = None, interval_sec: float | None = None,
                **kw: Any) -> FlashscoreClient:
    left = max(0, settings.flashscore_daily_request_limit - requests_today(db))
    limit = min(max_requests if max_requests is not None else settings.flashscore_cycle_request_limit, left)
    interval = settings.flashscore_request_interval_sec if interval_sec is None else interval_sec
    return FlashscoreClient(site_url=settings.flashscore_site_url, graphql_url=settings.flashscore_graphql_url,
                            project_id=settings.flashscore_project_id, permission=settings.flashscore_usage_permission,
                            enabled=settings.flashscore_network_allowed, interval_sec=interval,
                            max_requests=limit, blocked=blocked_resources(db), geo_code=settings.flashscore_geo_code,
                            geo_subdivision=settings.flashscore_geo_subdivision,
                            extra_odds_geos=settings.flashscore_extra_odds_geo_list,
                            max_media=settings.flashscore_media_per_cycle, **kw)


def record_denied(db: Session, exc: FlashscoreAccessDenied, report: NetReport) -> None:
    if exc.status == 0:
        return  # ресурс уже был заблокирован ранее — запрос не выполнялся
    db.add(SyncRun(provider=PROVIDER, sport="all", kind="flashscore_blocked", status="error", finished_at=utcnow(),
                   params={"resource": exc.resource, "status": exc.status}, error=f"HTTP {exc.status}: {exc.url[:200]}"))
    db.commit()
    report.blocked.append(f"{exc.resource}: HTTP {exc.status}")
    report.add(f"Ресурс «{exc.resource}» ответил {exc.status} — обращения к нему прекращены")


# --- соревнования ---------------------------------------------------------------------------------


def _compact(text: str | None) -> str:
    return em.normalize(text).replace(" ", "")


def _api_name(comp: Competition) -> str | None:
    return ((comp.coverage or {}).get("api-sports") or {}).get("providerName")


def page_link(db: Session, comp_id: str) -> ExternalEntityLink | None:
    return db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "competition_page",
        ExternalEntityLink.internal_ref == comp_id, ExternalEntityLink.status.in_(("confirmed", "probable", "manual"))))


def score_candidate(comp: Competition, path: str, name: str) -> int:
    """Признаки: русское название (точное — 2, вложенное — 1) и латинский адрес, совпадающий с названием
    API-Sports целиком или его окончанием («UEFA Champions League» ↔ champions-league) — 2.
    Связь подтверждается (confirmed), только если совпали оба признака (сумма ≥ 3)."""
    slug = path.rstrip("/").rsplit("/", 1)[-1]
    tn, tc = em.tokens(name), em.tokens(comp.name)
    by_name = 2 if tn and em.normalize(name) == em.normalize(comp.name) else 1 if tn and (tn <= tc or tc <= tn) else 0
    api, cs = _compact(_api_name(comp)), _compact(slug)
    by_slug = 2 if api and (cs == api or (len(cs) >= 8 and api.endswith(cs))) else 0
    women = "жен" in name.lower() or "women" in slug
    if women != (comp.gender == "women"):
        return 0
    return by_name + by_slug


def discover(db: Session, client: FlashscoreClient, report: NetReport, comps: list[Competition] | None = None) -> None:
    """Страница стран вида спорта → страницы нужных стран → ссылки турниров → сопоставление с каталогом."""
    comps = comps if comps is not None else _enabled_comps(db, ("football",))
    todo = [c for c in comps if page_link(db, c.id) is None and c.sport in LEAGUE_SPORTS]
    if not todo:
        return
    by_country: dict[str, list[Competition]] = {}
    country_pages: dict[str, dict[str, str]] = {}
    for c in todo:
        root = SPORT_PREFIX[c.sport]
        if root not in country_pages:
            country_pages[root] = dict((em.normalize(name), path) for path, name in links_from_html(client.page(root), root))
        path = country_pages[root].get(em.normalize(c.country))
        if path is None:
            em.set_link(db, PROVIDER, "competition_page", c.id, None, "ambiguous", name=c.name,
                        evidence={"reason": f"страна «{c.country}» не найдена на {root}"})
            report.inc("discover_country_missing")
            continue
        by_country.setdefault(path, []).append(c)
    for cpath, items in by_country.items():
        leagues = links_from_html(client.page(cpath), cpath)
        report.inc("country_pages")
        for comp in items:
            scored = sorted(((score_candidate(comp, p, n), p, n) for p, n in leagues), reverse=True)
            best = [x for x in scored if x[0] == scored[0][0] and x[0] > 0] if scored else []
            if len(best) == 1:
                s, p, n = best[0]
                em.set_link(db, PROVIDER, "competition_page", comp.id, p, "confirmed" if s >= 3 else "probable", name=n,
                            evidence={"rule": "name+slug" if s >= 3 else "name_or_slug", "score": s, "country": cpath})
                report.inc("discovered")
            else:
                em.set_link(db, PROVIDER, "competition_page", comp.id, None, "ambiguous", name=comp.name,
                            evidence={"candidates": [(p, n) for _, p, n in (best or scored[:5])]})
                report.inc("discover_ambiguous")
    db.commit()


# --- сезон турнира ------------------------------------------------------------------------------


def _link_template(db: Session, comp: Competition, docs: list[Document], status: str) -> dict[str, str] | None:
    from app.providers.flashscore.matches import parse_event_list
    from app.providers.flashscore.tournaments import parse_list_header

    for d in docs:
        hdr = parse_list_header(parse_event_list(d.body, d.category)[0])
        if hdr and hdr.get("templateId"):
            em.set_link(db, PROVIDER, "competition", comp.id, hdr["templateId"], status, name=hdr.get("name"),
                        evidence={"page": d.meta.get("page"), "country": hdr.get("country")})
            if status in ("confirmed", "manual"):
                comp.provider_ids = {**(comp.provider_ids or {}), PROVIDER: hdr["templateId"]}
            return hdr
    return None


PAGE_REFRESH_ACTIVE = timedelta(minutes=55)  # у турнира матчи сейчас/скоро — расписание и результаты меняются
PAGE_REFRESH_IDLE = timedelta(hours=12)
ACTIVE_WINDOW = (timedelta(hours=3), timedelta(hours=36))


def comp_active(db: Session, comp: Competition, now: datetime) -> bool:
    """У турнира есть матчи рядом (−3 ч…+36 ч): статусы, счета и результаты меняются."""
    return db.scalar(select(FootballMatch.id).where(
        FootballMatch.competition_id == comp.id, FootballMatch.start_time >= now - ACTIVE_WINDOW[0],
        FootballMatch.start_time <= now + ACTIVE_WINDOW[1]).limit(1)) is not None


def page_due(db: Session, comp: Competition, link: ExternalEntityLink, now: datetime) -> bool:
    """Страница турнира запрашивается раз в час, только пока у турнира есть матчи рядом (−3 ч…+36 ч);
    иначе — раз в 12 часов (новые матчи календаря появляются заранее)."""
    fetched = (link.evidence or {}).get("pageFetchedAt")
    if not fetched:
        return True
    active = comp_active(db, comp, now)
    return now - _utc(datetime.fromisoformat(fetched)) >= (PAGE_REFRESH_ACTIVE if active else PAGE_REFRESH_IDLE)


def sync_competition(db: Session, client: FlashscoreClient, comp: Competition, report: NetReport, now: datetime,
                     force: bool = False) -> None:
    link = page_link(db, comp.id)
    if link is None or not link.external_id:
        return
    if not force and not page_due(db, comp, link, now):
        report.inc("league_pages_fresh")
        return
    docs = client.page_documents(link.external_id)
    link.evidence = {**(link.evidence or {}), "pageFetchedAt": now.isoformat()}
    hdr = _link_template(db, comp, docs, "confirmed" if link.status in ("confirmed", "manual") else "probable")
    fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
    report.inc("league_pages")
    if hdr and hdr.get("tournamentId"):
        cur = fs.season_by_tournament(db, hdr["tournamentId"])
        checked = (cur.availability or {}).get("listCheckedAt") if cur else None
        if cur is None or checked is None or now - datetime.fromisoformat(checked) > SEASONS_REFRESH:
            d = client.seasons(hdr["tournamentId"], hdr["stageId"])
            if d is not None:
                fs.import_documents(db, [d], source_file=None, kind="flashscore_net_import", refresh=False)
                report.inc("season_lists")
            cur = fs.season_by_tournament(db, hdr["tournamentId"])
            if cur is not None:
                cur.availability = {**(cur.availability or {}), "listCheckedAt": now.isoformat()}
                db.commit()
        # матчи страницы без сезона (если список сезонов пришёл позже) — привязать к текущему сезону
        season = fs.season_by_tournament(db, hdr["tournamentId"])
        if season is not None:
            if season.competition_id is None:
                season.competition_id = comp.id
            db.query(FootballMatch).filter(FootballMatch.competition_id == comp.id, FootballMatch.season_id.is_(None),
                                           FootballMatch.source == PROVIDER).update({"season_id": season.id})
            db.commit()


def season_path(page_path: str, season: Season) -> str:
    base = page_path.rstrip("/")
    tail = f"{season.start_year}-{season.end_year}" if season.end_year and season.end_year != season.start_year else f"{season.start_year}"
    return f"{base}-{tail}/results/"


def sync_history(db: Session, client: FlashscoreClient, comp: Competition, report: NetReport, seasons_n: int) -> int:
    """Прошлые сезоны: по одной странице результатов на сезон, прогресс — seasons.availability."""
    link = page_link(db, comp.id)
    if link is None or not link.external_id:
        return 0
    done = 0
    seasons = list(db.scalars(select(Season).where(Season.competition_id == comp.id, Season.is_current.is_(False))
                              .order_by(Season.start_year.desc()).limit(seasons_n)))
    for season in seasons:
        if (season.availability or {}).get("historyFetched"):
            continue
        path = season_path(link.external_id, season)
        try:
            docs = client.page_documents(path)
        except Exception as exc:  # 404 и т. п. — сезон отмечается, повтор не нужен
            if isinstance(exc, (FlashscoreAccessDenied, FlashscoreBudgetExhausted)):
                raise
            season.availability = {**(season.availability or {}), "historyFetched": True, "error": str(exc)[:200]}
            db.commit()
            continue
        fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
        n = db.scalar(select(func.count()).select_from(FootballMatch).where(FootballMatch.season_id == season.id)) or 0
        season.availability = {**(season.availability or {}), "historyFetched": True, "matches": n, "partial": True,
                               "note": "Страница сезона отдаёт только последние матчи; полный список — через закрытые фиды"}
        db.commit()
        report.inc("history_seasons")
        done += 1
    return done


# --- подробности матчей -------------------------------------------------------------------------


def _odds_settled(db: Session, fm: FootballMatch) -> bool:
    from app.models.football import OddsOpenLatest

    return db.scalar(select(OddsOpenLatest.id).where(OddsOpenLatest.football_match_id == fm.id,
                                                     OddsOpenLatest.result.in_(("WON", "LOST", "RETURN", "VOID")))
                     .limit(1)) is not None


def _has(db: Session, model: Any, fm_id: int) -> bool:
    return db.scalar(select(model.id).where(model.football_match_id == fm_id).limit(1)) is not None


# Лестница обновлений предстоящего матча (по времени до начала) — запросы только тогда, когда данные меняются
LADDER = [
    # (до начала не больше, части, как часто)
    (timedelta(minutes=150), ("odds", "predicted", "missing"), timedelta(hours=1)),  # последние часы
    (timedelta(hours=9), ("odds", "predicted", "missing"), timedelta(hours=3)),  # день матча, перед сборкой
    (timedelta(days=2), ("predicted", "missing", "form", "scorers", "odds"), timedelta(hours=6)),
    (CARD_WINDOW_AHEAD, ("form", "scorers", "odds"), timedelta(hours=24)),  # календарь на неделю
]
LINEUP_WINDOW = timedelta(minutes=75)  # официальный состав публикуется примерно за час до начала
LINEUP_POLL = timedelta(minutes=10)
LINEUP_AFTER_START = timedelta(hours=2)  # после начала состав ещё запрашивается, но «до игры» уже не доказано
CLOSE_ODDS_REFRESH = timedelta(minutes=30)
CLOSE_MISSING_REFRESH = timedelta(hours=1)
NEAR_WINDOW = timedelta(minutes=150)  # быстрый цикл (каждые 5 минут) — только эти матчи


def _stale(fetched: dict[str, str], part: str, every: timedelta, now: datetime) -> bool:
    last = fetched.get(part)
    return last is None or now - _utc(datetime.fromisoformat(last)) >= every


def official_lineups(db: Session, fm: FootballMatch) -> bool:
    """Официальный состав обеих команд получен до начала матча — больше запрашивать не нужно."""
    rows = fs.latest_lineups(db, fm)
    return all(rows.get(side) is not None and rows[side].status == "confirmed" and rows[side].known_before_kickoff
               for side in ("home", "away"))


def upcoming_parts(db: Session, fm: FootballMatch, now: datetime) -> tuple[str, ...]:
    """Что запросить у предстоящего (или только что начавшегося) матча сейчас."""
    fetched = (fm.details or {}).get("netFetched") or {}
    to_start = _utc(fm.start_time) - now
    if to_start <= LINEUP_WINDOW:
        parts = []
        if to_start > -LINEUP_AFTER_START and not official_lineups(db, fm) and _stale(fetched, "lineups", LINEUP_POLL, now):
            parts.append("lineups")
        if to_start > timedelta(0) and _stale(fetched, "odds", CLOSE_ODDS_REFRESH, now):
            parts.append("odds")
        if to_start > timedelta(0) and _stale(fetched, "missing", CLOSE_MISSING_REFRESH, now):
            parts.append("missing")
        return tuple(parts)
    for horizon, parts, every in LADDER:
        if to_start <= horizon:
            return tuple(p for p in parts if _stale(fetched, p, every, now))
    return ()


def _express_match_ids(db: Session, now: datetime) -> set[str]:
    """Матчи из экспрессов последних 3 дней (бот и свои)."""
    from app.models import ExpressItem, ExpressReport, ExpressReportVersion

    since = (now - timedelta(days=3)).date().isoformat()
    return set(db.scalars(select(ExpressItem.match_id).join(ExpressReportVersion, ExpressItem.version_id == ExpressReportVersion.id)
                          .join(ExpressReport, ExpressReportVersion.report_id == ExpressReport.id)
                          .where(ExpressReport.date >= since)))


def detail_plan(db: Session, now: datetime, settings: Settings, *, near_only: bool = False
                ) -> list[tuple[FootballMatch, tuple[str, ...]]]:
    """План запросов подробностей. Предстоящие — по лестнице LADDER (чем ближе начало, тем чаще и уже набор);
    за 75 минут — опрос состава каждые 10 минут до официального; завершённые за N дней — недостающее, один раз.
    near_only — только матчи ближайших 2,5 часов (быстрый цикл)."""
    sports = network_sports(settings) or ("football",)
    comps = {c.id: c.sport for c in _enabled_comps(db, sports)}
    express_ids = set() if near_only else _express_match_ids(db, now)
    back = now - (LINEUP_AFTER_START if near_only else timedelta(days=settings.flashscore_details_days_back))
    ahead = now + (NEAR_WINDOW if near_only else CARD_WINDOW_AHEAD)
    plan = []
    for fm in db.scalars(select(FootballMatch).where(FootballMatch.source == PROVIDER, FootballMatch.start_time >= back,
                                                     FootballMatch.start_time <= ahead).order_by(FootballMatch.start_time)):
        if fm.competition_id not in comps:
            continue
        fetched = (fm.details or {}).get("netFetched") or {}
        if fm.status == "finished":
            if near_only:
                continue
            parts = []
            if not _has(db, MatchTeamStat, fm.id) and "summary_stats" not in fetched:
                parts.append("summary_stats")
            if "lineups" not in fetched or not _has(db, MatchLineup, fm.id):
                parts.append("lineups")
            if not _has(db, MatchPlayerStat, fm.id) and "player_stats" not in fetched:
                parts.append("player_stats")
            if "odds" not in fetched:
                parts.append("odds")  # начальный и последний коэффициент — один раз после матча
            elif ((comps[fm.competition_id] == "tennis" or fm.match_id in express_ids)
                  and now - _utc(fm.start_time) <= TENNIS_RESULT_WINDOW
                  and _stale(fetched, "odds", TENNIS_RESULT_POLL, now) and not _odds_settled(db, fm)):
                # итог котировок — для расчёта экспресса: теннис (отказ) и события экспрессов, у которых
                # нет данных для собственного расчёта (например, очков по партиям в волейболе)
                parts.append("odds")
            parts = list(_allowed(comps[fm.competition_id], tuple(parts)))
            if parts:
                plan.append((fm, tuple(parts)))
        elif fm.status in ("upcoming", "live"):
            parts = _allowed(comps[fm.competition_id], upcoming_parts(db, fm, now))
            if parts:
                plan.append((fm, parts))
    # сначала ближайшие предстоящие (составы и коэффициенты меняются), затем завершённые — от свежих к старым
    plan.sort(key=lambda x: (x[0].status == "finished", abs((_utc(x[0].start_time) - now).total_seconds())))
    return plan


# Итог матча: на странице турнира идущих и только что сыгранных матчей нет, результат появляется после
# окончания. Пока матч должен был уже закончиться, а итога нет, страница его турнира читается раз в 10 минут.
EXPECTED_DURATION = {"football": timedelta(minutes=110), "hockey": timedelta(minutes=140),
                     "basketball": timedelta(minutes=125), "volleyball": timedelta(minutes=95)}
FINISH_WATCH_FOR = timedelta(hours=8)
FINISH_PAGE_EVERY = timedelta(minutes=10)


FINAL_STAGES = {"3", "10", "11", "8", "9", "54"}  # завершён (в т. ч. после ОТ/буллитов, отказ, неявка) — со страницы турнира


def result_incomplete(fm: FootballMatch) -> bool:
    """Итог пришёл не со страницы турнира (например, из формы команд: только счёт, без партий и периодов) —
    подробности для расчёта (очки партий, основное время) появятся, когда матч попадёт в результаты страницы."""
    return fm.status == "finished" and str(fm.stage_code or "") not in FINAL_STAGES


def finishing_competitions(db: Session, now: datetime) -> dict[str, list[int]]:
    """Турниры, у которых матч уже должен был закончиться, а итога в архиве ещё нет: id турнира → матчи."""
    out: dict[str, list[int]] = {}
    sports: dict[str, str] = {}
    for fm in db.scalars(select(FootballMatch).where(
            FootballMatch.source == PROVIDER, FootballMatch.status.in_(("live", "upcoming", "finished")),
            FootballMatch.competition_id.is_not(None), FootballMatch.start_time >= now - FINISH_WATCH_FOR,
            FootballMatch.start_time <= now)):
        if fm.status == "finished" and not result_incomplete(fm):
            continue
        cid = fm.competition_id
        if cid not in sports:
            comp = db.get(Competition, cid)
            sports[cid] = comp.sport if comp is not None else ""
        duration = EXPECTED_DURATION.get(sports[cid])
        if duration is not None and now - _utc(fm.start_time) >= duration:
            out.setdefault(cid, []).append(fm.id)
    return out


def update_linked_card(db: Session, fm: FootballMatch, comp: Competition) -> bool:
    """Обновить связанную карточку одного матча из архива (как sync_cards, без обхода окна)."""
    if not fm.match_id:
        return False
    m = db.get(Match, fm.match_id)
    if m is None:
        return False
    fresh = card_payload(db, fm, comp, m.id)
    m.payload = {**m.payload, **{k: fresh[k] for k in PROVIDER_FIELDS}}
    m.status, m.start_time, m.date = fm.status, _utc(fm.start_time), fresh["date"]
    return True


def refresh_finishing(db: Session, client: FlashscoreClient, now: datetime) -> int:
    """Страницы турниров, где ждём итог матча, — не чаще раза в 10 минут; карточки этих матчей — сразу."""
    done = 0
    for cid, fm_ids in finishing_competitions(db, now).items():
        link = page_link(db, cid)
        comp = db.get(Competition, cid)
        if link is None or comp is None or comp.sport not in LEAGUE_SPORTS:
            continue
        fetched = (link.evidence or {}).get("pageFetchedAt")
        if fetched and now - _utc(datetime.fromisoformat(fetched)) < FINISH_PAGE_EVERY:
            continue
        _soft(db, NetReport(), f"Итоги {cid}", sync_competition, db, client, comp, NetReport(), now, True)
        # страница приносит итоги всех матчей турнира — карточки обновляются у всех, не только у ожидаемых
        for fm in db.scalars(select(FootballMatch).where(
                FootballMatch.source == PROVIDER, FootballMatch.competition_id == cid,
                FootballMatch.match_id.is_not(None), FootballMatch.start_time >= now - FINISH_WATCH_FOR,
                FootballMatch.start_time <= now + timedelta(hours=36))):
            update_linked_card(db, fm, comp)
        db.commit()
        done += 1
    return done


def heal_cards(db: Session, now: datetime) -> int:
    """Самопроверка без запросов: в архиве матч завершён (или перенесён), а карточка — нет; подтянуть карточку."""
    fixed = 0
    comps: dict[str, Competition | None] = {}
    for fm in db.scalars(select(FootballMatch).where(
            FootballMatch.source == PROVIDER, FootballMatch.status.in_(("finished", "postponed", "cancelled")),
            FootballMatch.match_id.is_not(None), FootballMatch.start_time >= now - timedelta(days=3))):
        m = db.get(Match, fm.match_id)
        if m is None or m.status == fm.status:
            continue
        if fm.competition_id not in comps:
            comps[fm.competition_id] = db.get(Competition, fm.competition_id) if fm.competition_id else None
        comp = comps[fm.competition_id]
        if comp is not None and update_linked_card(db, fm, comp):
            fixed += 1
    if fixed:
        db.commit()
    return fixed


def run_prematch_cycle(db: Session, settings: Settings, now: datetime | None = None,
                       client: FlashscoreClient | None = None) -> int:
    """Быстрый цикл (раз в 5 минут): матчи ближайших 2,5 часов — состав до официального, коэффициенты;
    итоги матчей, которые уже должны были закончиться. Без плана — ни одного запроса."""
    now = now or utcnow()
    heal_cards(db, now)
    plan = detail_plan(db, now, settings, near_only=True)
    finishing = finishing_competitions(db, now)
    if not plan and not finishing:
        return 0
    own = client is None
    if own:
        try:
            client = make_client(db, settings, max_requests=30)
        except FlashscoreAccessNotPermitted:
            return 0
    done = 0
    try:
        if finishing:
            done += refresh_finishing(db, client, now)
        for fm, parts in plan:
            run = fetch_match_parts(db, settings, fm, parts, kind="prematch", client=client, now=now)
            done += 1
            if run.status != "ok":
                break
    finally:
        if own:
            client.close()
    return done


SOFT_ERRORS = (httpx.TransportError, httpx.HTTPStatusError)  # сеть/5xx/404 — пропуск элемента, цикл продолжается


def _soft(db: Session, report: NetReport, label: str, fn: Any, *args: Any) -> None:
    """Сбой одного турнира/матча не останавливает цикл; отказ доступа и лимит — останавливают (пробрасываются)."""
    try:
        fn(*args)
    except SOFT_ERRORS as exc:
        db.rollback()
        report.inc("soft_errors")
        report.add(f"{label}: {type(exc).__name__} — пропущено, повтор в следующем цикле")


def sync_details(db: Session, client: FlashscoreClient, report: NetReport, now: datetime, settings: Settings,
                 statuses: tuple[str, ...] | None = None) -> None:
    for fm, parts in detail_plan(db, now, settings):
        if statuses is not None and fm.status not in statuses:
            continue
        try:
            docs = client.match_documents(fm.external_id, parts)
        except SOFT_ERRORS as exc:
            report.inc("soft_errors")
            report.add(f"Матч {fm.external_id}: {type(exc).__name__} — пропущено")
            continue
        fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
        fresh = db.get(FootballMatch, fm.id)
        fetched = dict((fresh.details or {}).get("netFetched") or {})
        for p in parts:
            fetched[p] = now.isoformat()
        fresh.details = {**(fresh.details or {}), "netFetched": fetched}
        db.commit()
        report.inc("match_details")


# --- запросы по отдельным матчам (сборка, повторная проверка, кнопка «Обновить») -----------------


ALL_MATCH_PARTS = ("predicted", "lineups", "missing", "form", "scorers", "odds", "summary_stats", "player_stats")


def parts_for(fm: FootballMatch, sport: str = "football") -> tuple[str, ...]:
    """Что имеет смысл запрашивать у матча в его текущем состоянии."""
    if fm.status == "upcoming":
        parts: tuple[str, ...] = ("predicted", "lineups", "missing", "form", "scorers", "odds")
    elif fm.status == "live":
        parts = ("lineups", "summary_stats", "odds")
    else:
        parts = ("lineups", "summary_stats", "player_stats", "odds")
    return _allowed(sport, parts)


BACKFILL_PARTS = ("form", "odds")  # dsof даёт стороны участников — без них котировки не разобрать


def backfill_plan(db: Session, settings: Settings, since: datetime, until: datetime | None = None) -> list[FootballMatch]:
    """Сыгранные матчи включённых турниров без рассчитанных коэффициентов — от новых к старым."""
    from app.models.football import OddsOpenLatest

    comps = {c.id for c in _enabled_comps(db, network_sports(settings) or ("football",))}
    settled = select(OddsOpenLatest.football_match_id).where(OddsOpenLatest.result.is_not(None))
    q = (select(FootballMatch).where(FootballMatch.source == PROVIDER, FootballMatch.status == "finished",
                                     FootballMatch.start_time >= since, ~FootballMatch.id.in_(settled))
         .order_by(FootballMatch.start_time.desc()))
    if until is not None:
        q = q.where(FootballMatch.start_time < until)
    # oddsFinal — коэффициенты уже запрошены после матча (итогов у источника может не быть)
    return [fm for fm in db.scalars(q) if fm.competition_id in comps
            and "oddsFinal" not in ((fm.details or {}).get("netFetched") or {})]


def backfill_history_odds(db: Session, settings: Settings, since: datetime, *, until: datetime | None = None,
                          max_requests: int = 3000, reserve: int = 1500, now: datetime | None = None) -> SyncRun:
    """Догрузка начальных/последних коэффициентов и их итогов у сыгранных матчей (для оценки методики).
    Оставляет `reserve` запросов суточного лимита штатному циклу; расход пишется в sync_runs по ходу."""
    now = now or utcnow()
    run = SyncRun(provider=PROVIDER, sport="all", kind="flashscore_net_backfill_odds",
                  params={"since": since.isoformat(), "maxRequests": max_requests, "reserve": reserve}, requests_made=0)
    db.add(run)
    db.commit()
    left = settings.flashscore_daily_request_limit - requests_today(db) - reserve
    budget = max(0, min(max_requests, left))
    plan = backfill_plan(db, settings, since, until)
    done = no_odds = errors = 0
    client = make_client(db, settings, max_requests=budget)
    try:
        for fm in plan:
            if client.requests + len(BACKFILL_PARTS) > budget:
                break
            before = client.requests
            try:
                docs = client.match_documents(fm.external_id, _allowed(_sport_of(db, fm), BACKFILL_PARTS))
            except SOFT_ERRORS:
                errors += 1
                continue
            fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
            fresh = db.get(FootballMatch, fm.id)
            fetched = dict((fresh.details or {}).get("netFetched") or {})
            for p in (*BACKFILL_PARTS, "oddsFinal"):
                fetched[p] = now.isoformat()
            fresh.details = {**(fresh.details or {}), "netFetched": fetched}
            done += 1
            no_odds += not any(d.category == "odds" for d in docs)
            run = db.get(SyncRun, run.id)
            run.requests_made = (run.requests_made or 0) + client.requests - before
            run.items_received = done
            db.commit()
        run.status = "ok"
    except FlashscoreAccessDenied as exc:
        record_denied(db, exc, NetReport())
        run.status, run.error = "error", str(exc)
    except FlashscoreBudgetExhausted as exc:
        run.status, run.error = "ok", f"Лимит запросов: {exc}"
    finally:
        client.close()
    run = db.get(SyncRun, run.id)
    run.details = {"matches": done, "withoutOdds": no_odds, "softErrors": errors, "planned": len(plan), "budget": budget}
    run.finished_at = utcnow()
    db.commit()
    return run


def fetch_match_parts(db: Session, settings: Settings, fm: FootballMatch, parts: tuple[str, ...], *, kind: str,
                      client: FlashscoreClient | None = None, interval_sec: float | None = None,
                      now: datetime | None = None) -> SyncRun:
    """Запрашивает части одного матча, импортирует ответы, обновляет карточку и общие снимки коэффициентов.
    Ошибки источника не бросаются наружу: результат — в журнале sync_runs (kind=flashscore_net_<kind>)."""
    now = now or utcnow()
    sport = _sport_of(db, fm)
    parts = _allowed(sport, parts)
    run = SyncRun(provider=PROVIDER, sport=sport, kind=f"flashscore_net_{kind}",
                  params={"matchId": fm.match_id, "eventId": fm.external_id, "parts": list(parts)})
    db.add(run)
    db.commit()
    own = client is None
    before = 0
    try:
        client = client or make_client(db, settings, max_requests=len(parts) + 2, interval_sec=interval_sec)
        before = client.requests
        docs = client.match_documents(fm.external_id, parts)
        result = fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
        fresh = db.get(FootballMatch, fm.id)
        fetched = dict((fresh.details or {}).get("netFetched") or {})
        for p in parts:
            fetched[p] = now.isoformat()
        fresh.details = {**(fresh.details or {}), "netFetched": fetched}
        run.status, run.items_received = "ok", len(docs)
        run.details = {"counts": result.get("counts") or {}, "errors": (result.get("errors") or [])[:5]}
    except FlashscoreAccessDenied as exc:
        record_denied(db, exc, NetReport())
        run.status, run.error = "error", str(exc)
    except FlashscoreBudgetExhausted as exc:
        run.status, run.error = "skipped", f"Лимит запросов Flashscore: {exc}"
    except Exception as exc:  # noqa: BLE001 — сеть/разбор: фиксируем, не роняем вызывающий шаг
        log.warning("Flashscore %s %s: %s", kind, fm.external_id, exc)
        run.status, run.error = "error", str(exc)[:500]
    finally:
        if client is not None:
            run.requests_made = client.requests - before
            if own:
                client.close()
    run = db.get(SyncRun, run.id)
    run.finished_at = utcnow()
    db.commit()
    if run.status == "ok" and fm.match_id:
        from app.services.flashscore_odds import mirror_to_snapshots

        mirror_to_snapshots(db, db.get(FootballMatch, fm.id))
        refresh_card(db, db.get(FootballMatch, fm.id))
        db.commit()
    if "odds" in parts and fm.match_id:
        try:  # коэффициенты Olimpbet — вместе с коэффициентами Flashscore (только ближайшие матчи со ссылкой)
            from app.services.olimpbet_sync import refresh_match_odds

            refresh_match_odds(db, settings, fm.match_id, now=now)
        except Exception as exc:  # noqa: BLE001 — дополнительный поставщик не должен ломать основной
            log.warning("Olimpbet %s: %s", fm.match_id, exc)
            db.rollback()
        try:  # и Winline.kz (1 небольшой запрос, не чаще раза в минуту на матч)
            from app.services.winline_sync import refresh_match_odds as winline_odds

            winline_odds(db, settings, fm.match_id, now=now)
        except Exception as exc:  # noqa: BLE001
            log.warning("Winline %s: %s", fm.match_id, exc)
            db.rollback()
    return run


def refresh_card(db: Session, fm: FootballMatch) -> None:
    """Блоки карточки одного матча (состав, отсутствующие, форма, счёт) и движение коэффициентов."""
    from app.services.match_context import completeness, odds_history

    m = db.get(Match, fm.match_id) if fm.match_id else None
    comp = db.get(Competition, fm.competition_id) if fm.competition_id else None
    if m is None:
        return
    if comp is not None and comp.sport == "tennis":
        from app.services.flashscore_tennis import apply_names

        apply_names(db, m, fm)  # карточку ведёт Tennis API; из Flashscore — русские имена и фото
    elif comp is not None and fm.home_team_id and fm.away_team_id:
        fresh = card_payload(db, fm, comp, m.id)
        m.payload = {**m.payload, **{k: fresh[k] for k in PROVIDER_FIELDS}}
        m.status, m.start_time, m.date = fm.status, _utc(fm.start_time), fresh["date"]
    payload = fs.apply_card_blocks(db, m, dict(m.payload))
    payload["oddsHistory"] = odds_history(db, m)
    m.payload = {**payload, "limitations": completeness(fs._PayloadView(m, payload))}


# --- карточки SPORTIQ ---------------------------------------------------------------------------


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def card_payload(db: Session, fm: FootballMatch, comp: Competition, match_id: str) -> dict[str, Any]:
    from app.models.football import Team
    from app.services.sync import UNAVAILABLE

    home, away = db.get(Team, fm.home_team_id), db.get(Team, fm.away_team_id)
    fetched = _iso(fm.fetched_at)
    # Живого счёта у источника нет: у идущего матча на странице турнира — снимок на момент её загрузки
    # (обычно 0:0 у начала). Показывать его как текущий счёт нельзя — только итог завершённого матча.
    score = f"{fm.home_score}:{fm.away_score}" if fm.status == "finished" and fm.home_score is not None else None
    if comp.sport == "hockey":
        periods = hockey_periods(fm)
    elif comp.sport == "basketball":
        periods = hockey_periods(fm, BASKETBALL_PERIODS)
    elif comp.sport == "volleyball":
        periods = [{"label": f"{i}-я партия", "home": h, "away": a}
                   for i, (h, a) in enumerate((fm.extra or {}).get("sets") or [], 1)]
    else:
        periods = [{"label": "1-й тайм", "home": fm.ht_home, "away": fm.ht_away}] if fm.ht_home is not None else []
        if fm.status == "finished" and fm.stage_code == REGULAR_FINISH and fm.home_score is not None:
            # «Завершён» в основное время: итоговый счёт = счёт основного времени (нужен для расчёта экспресса).
            # После доп. времени/пенальти (10/11) счёт основного времени из списка не известен — расчёт ждёт.
            periods.append({"label": "Основное время", "home": fm.home_score, "away": fm.away_score})
    return {
        "id": match_id, "sport": comp.sport, "country": comp.country, "countryCode": comp.country_code,
        "competitionId": comp.id, "tournament": comp.name, "round": fm.round or "", "gender": comp.gender,
        "date": game_day_iso(fm.start_time), "startTimeIso": _iso(fm.start_time),
        "lastUpdatedIso": fetched, "participantA": home.name if home else "—", "participantB": away.name if away else "—",
        "venue": fm.venue or "", "city": fm.city or "", "status": fm.status, "score": score,
        "periodScores": periods if fm.status == "finished" else [],
        "provider": {"name": PROVIDER, "externalId": fm.external_id, "status": fm.stage_code, "fetchedAt": fetched},
        "predictionStatus": "pending_analysis",
        "prediction": {"outcomeText": "Анализ не выполнен", "outcomeType": "win", "gamePeriod": "—", "odds": None,
                       "calculatedProbabilityPct": None, "status": "pending_analysis", "generatedAt": fetched,
                       "reasoning": "Матч не входит в экспресс: анализ не выполнялся.",
                       "limitations": "Прогноз не формируется без проверенных входных данных.", "changeHistory": []},
        "analyticsAvailable": False, "standings": [], "recentA": [], "recentB": [], "headToHead": [],
        "lineups": {"sideAName": home.name if home else "—", "sideBName": away.name if away else "—", "confirmed": False,
                    "sideAPlayers": [], "sideBPlayers": []},
        "upcomingSchedule": [],
        "weather": {"applicable": False, "noteIfNotApplicable": UNAVAILABLE},
        "oddsHistory": {"available": False, "timeline": [], "movementSummary": "Коэффициенты по матчу ещё не запрашивались."},
        "bettingVolume": {"available": False, "unavailableReason": "У источника нет данных об объёмах ставок"},
        "news": [], "externalOpinions": {"available": False, "publicationsStudied": 0, "outcomeDistribution": [],
                                         "alignedCount": 0, "opposingCount": 0, "neutralCount": 0, "sources": []},
        "sources": [], "reports": {},
        "limitations": {"completenessPct": 0, "missingBlocks": [], "notes": ""},
    }


def hockey_periods(fm: FootballMatch, labels: tuple[str, ...] = HOCKEY_PERIODS) -> list[dict[str, Any]]:
    """Счёт по периодам/четвертям (+ овертайм) и основное время. Сумма частей — основа расчёта экспресса
    по основному времени (FULL_TIME у Flashscore; в баскетболе FULL_TIME_OVER_TIME — с овертаймом, по счёту матча)."""
    extra = fm.extra or {}
    out = []
    for label, pair in zip(labels, extra.get("periods") or [], strict=False):
        if pair and pair[0] is not None and pair[1] is not None:
            out.append({"label": label, "home": pair[0], "away": pair[1]})
    ot = extra.get("overtime")
    if ot and ot[0] is not None and ot[1] is not None:
        out.append({"label": "Овертайм", "home": ot[0], "away": ot[1]})
    n = len(labels)
    if fm.status == "finished" and len([x for x in out if x["label"] in labels]) == n:
        reg = extra.get("regular") or [sum(x["home"] for x in out[:n]), sum(x["away"] for x in out[:n])]
        out.append({"label": "Основное время", "home": reg[0], "away": reg[1]})
    return out


PROVIDER_FIELDS = ("status", "score", "periodScores", "startTimeIso", "date", "round", "venue", "city", "lastUpdatedIso")


def sync_cards(db: Session, now: datetime, sports: tuple[str, ...] = ("football",)) -> dict[str, int]:
    """Карточки матчей каталога из архива Flashscore (окно −3…+7 дней). Связанная карточка
    (тот же матч, ранее созданный API-Sports) обновляется, новая не создаётся — без дублей."""
    stats = {"created": 0, "updated": 0}
    comps = {c.id: c for c in _enabled_comps(db, tuple(s for s in sports if s in LEAGUE_SPORTS))}
    for fm in db.scalars(select(FootballMatch).where(FootballMatch.source == PROVIDER,
                                                     FootballMatch.start_time >= now - CARD_WINDOW_BACK,
                                                     FootballMatch.start_time <= now + CARD_WINDOW_AHEAD)):
        comp = comps.get(fm.competition_id or "")
        if comp is None or fm.home_team_id is None or fm.away_team_id is None or fm.status == "unknown":
            continue
        if (fm.extra or {}).get("startPrecision") == "day":
            continue  # точное время неизвестно — карточку не создаём
        if fm.match_id:
            m = db.get(Match, fm.match_id)
            if m is None:
                continue
            fresh = card_payload(db, fm, comp, m.id)
            m.payload = {**m.payload, **{k: fresh[k] for k in PROVIDER_FIELDS}}
            m.status, m.start_time, m.date = fm.status, _utc(fm.start_time), fresh["date"]
            stats["updated"] += 1
            continue
        mid = f"fs-{comp.sport}-{fm.external_id}"
        m = db.get(Match, mid)
        payload = card_payload(db, fm, comp, mid)
        if m is None:
            m = Match(id=mid, sport=comp.sport, competition_id=comp.id, date=payload["date"], start_time=_utc(fm.start_time),
                      status=fm.status, is_demo=False, payload=payload)
            db.add(m)
            stats["created"] += 1
        else:
            m.payload = {**m.payload, **{k: payload[k] for k in PROVIDER_FIELDS}}
            m.status, m.start_time, m.date = fm.status, _utc(fm.start_time), payload["date"]
            stats["updated"] += 1
        fm.match_id = mid
    db.commit()
    return stats


# --- эмблемы -----------------------------------------------------------------------------------


def media_dir(settings: Settings) -> Path:
    return Path(settings.media_dir) / "logos"


def download_logos(db: Session, client: FlashscoreClient, settings: Settings, now: datetime) -> int:
    """Эмблемы команд из карточек (окно карточек) и таблиц скачиваются один раз и хранятся локально;
    в карточке — путь /media/logos/<файл>. Файлы, уже лежащие на диске, повторно не запрашиваются."""
    from app.models.football import Team

    folder = media_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    wanted: list[Team] = []
    seen: set[int] = set()
    for fm in db.scalars(select(FootballMatch).where(FootballMatch.match_id.is_not(None),
                                                     FootballMatch.start_time >= now - CARD_WINDOW_BACK,
                                                     FootballMatch.start_time <= now + CARD_WINDOW_AHEAD)):
        for tid in (fm.home_team_id, fm.away_team_id):
            if tid and tid not in seen:
                seen.add(tid)
                t = db.get(Team, tid)
                if t is not None and t.logo_url and not t.logo_url.startswith("/media/"):
                    wanted.append(t)
    done = 0
    for team in wanted:
        name = team.logo_url
        target = folder / name
        if not target.exists():
            try:
                body = client.media(name)
            except ValueError:
                continue
            if not body or len(body) > 2_000_000:
                continue
            target.write_bytes(body)
            done += 1
        team.logo_url = f"/media/logos/{name}"
        db.commit()
    return done


# --- цикл -----------------------------------------------------------------------------------------


def update_source_status(db: Session, settings: Settings, report: NetReport | None = None) -> None:
    src = db.get(DataSource, fs.DATA_SOURCE_ID) or DataSource(id=fs.DATA_SOURCE_ID, name="Flashscore", scope="", status="offline")
    db.add(src)
    hockey = "hockey" in network_sports(settings)
    if not settings.flashscore_network_allowed:
        src.status = "offline"
        src.scope = ("Футбол: единственный источник. Сетевой сбор выключен — нет подтверждённого права на "
                     "автоматизированное использование данных")
    elif report is not None and report.blocked:
        src.status = "degraded"
        src.scope = "Футбол: часть ресурсов отвечает отказом (" + "; ".join(report.blocked) + ")"
    else:
        src.status = "online" if report is not None else src.status
        src.scope = ("Футбол: расписание, результаты, сезоны, составы и схемы, отсутствующие, сводная статистика, "
                     "статистика игроков, коэффициенты 1xBet.kz. Недоступны: таблица поставщика, "
                     "статистика по таймам, события, H2H"
                     + ("; хоккей: расписание, результаты по периодам, составы (звенья), отсутствующие, броски, "
                        "форма, коэффициенты на основное время" if hockey else "")
                     + ("; баскетбол: расписание, результаты по четвертям, составы, отсутствующие, броски и подборы, "
                        "форма, коэффициенты (матч с овертаймом и основное время), в т. ч. Единая лига ВТБ"
                        if "basketball" in network_sports(settings) else "")
                     + ("; волейбол: расписание, результаты по партиям, форма, коэффициенты (победитель, тотал и фора "
                        "по очкам)" if "volleyball" in network_sports(settings) else "")
                     + ("; теннис (матчи Tennis API ATP/WTA): коэффициенты на победителя, тотал и фору по геймам, "
                        "счёт по сетам, статистика подачи, форма, русские имена" if "tennis" in network_sports(settings) else ""))
        if report is not None:
            src.last_sync = utcnow()
    db.commit()


def run_cycle(db: Session, settings: Settings, now: datetime | None = None, *, competition_ids: list[str] | None = None,
              history: bool = True, max_requests: int | None = None, client: FlashscoreClient | None = None) -> NetReport:
    now = now or utcnow()
    report = NetReport()
    own = client is None
    client = client or make_client(db, settings, max_requests)
    sports = network_sports(settings) or ("football",)
    run = SyncRun(provider=PROVIDER, sport=",".join(sports), kind="flashscore_net_cycle",
                  params={"competitions": competition_ids})
    db.add(run)
    db.commit()
    comps = _enabled_comps(db, sports)
    if competition_ids:
        comps = [c for c in comps if c.id in competition_ids]
    ensure_manual_pages(db)
    try:
        last_discovery = db.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.kind == "flashscore_net_cycle",
                                                                             SyncRun.details["discovered"].as_boolean()))
        if any(page_link(db, c.id) is None for c in comps) and (
                last_discovery is None or now - _utc(last_discovery) > DISCOVERY_REFRESH or competition_ids):
            _soft(db, report, "Поиск турниров", discover, db, client, report, comps)
            run.details = {"discovered": True}
        # Порядок по важности (лимит цикла не должен уходить на второстепенное):
        # 1) страницы турниров с матчами рядом — статусы, счета, результаты (нужны расчёту экспрессов);
        # 2) коэффициенты и составы предстоящих матчей; 3) страницы остальных турниров (раз в 12 ч);
        # 4) подробности сыгранных матчей — на остаток лимита.
        league = [c for c in comps if c.sport in LEAGUE_SPORTS]
        active = [c for c in league if comp_active(db, c, now)]
        for comp in active:
            _soft(db, report, f"Турнир {comp.id}", sync_competition, db, client, comp, report, now)
        if "tennis" in sports and any(c.sport == "tennis" for c in comps):
            from app.services.flashscore_tennis import sync_tennis

            _soft(db, report, "Теннис", sync_tennis, db, client, report, now)
        sync_details(db, client, report, now, settings, statuses=("upcoming", "live"))
        for comp in league:
            if comp not in active:
                _soft(db, report, f"Турнир {comp.id}", sync_competition, db, client, comp, report, now)
        sync_details(db, client, report, now, settings)  # новые матчи страниц и сыгранные — на остаток
        if history:
            for comp in comps:
                if comp.sport in LEAGUE_SPORTS:
                    _soft(db, report, f"История {comp.id}", sync_history, db, client, comp, report,
                          settings.flashscore_history_seasons)
    except FlashscoreAccessDenied as exc:
        record_denied(db, exc, report)
    except FlashscoreBudgetExhausted as exc:
        report.add(f"Остановлено: {exc}; продолжение — в следующем цикле (прогресс сохранён)")
    report.counts.update({f"cards_{k}": v for k, v in sync_cards(db, now, sports).items()})
    report.counts.update({f"merge_{k}": v for k, v in fs.merge_api_cards(db, sports).items()})
    from app.services.flashscore_odds import mirror_all

    report.inc("odds_mirrored", mirror_all(db))  # котировки новых карточек — в общие снимки (без запросов)
    try:  # эмблемы — до закрытия клиента, со своим лимитом на цикл
        report.inc("logos", download_logos(db, client, settings, now))
    except (FlashscoreAccessDenied, FlashscoreBudgetExhausted) as exc:
        if isinstance(exc, FlashscoreAccessDenied):
            record_denied(db, exc, report)
    finally:
        report.requests = client.requests
        if own:
            client.close()
    report.inc("cards_refreshed", fs.refresh_cards(db, sports))
    run = db.get(SyncRun, run.id)
    run.status = "partial" if report.blocked else "ok"
    run.finished_at, run.requests_made = utcnow(), report.requests
    run.details = {**(run.details or {}), "counts": report.counts, "blocked": report.blocked, "lines": report.lines[-20:]}
    db.commit()
    update_source_status(db, settings, report)
    return report


# --- полный сезон со страниц команд (для расчётной таблицы) -----------------------------------------


def _season_start(season: Season) -> datetime:
    """Начало сезона: «2026/2027» → 1 июля 2026, «2026» → 1 января 2026."""
    name = season.name or ""
    years = [int(x) for x in name.replace("-", "/").split("/") if x.strip().isdigit()]
    if season.start_at is not None:
        return _utc(season.start_at)
    if len(years) >= 2:
        return datetime(years[0], 7, 1, tzinfo=timezone.utc)
    if years:
        return datetime(years[0], 1, 1, tzinfo=timezone.utc)
    return datetime(1970, 1, 1, tzinfo=timezone.utc)


def fill_from_team_pages(db: Session, client: FlashscoreClient, comp_id: str, season: Season,
                         now: datetime | None = None) -> dict[str, int]:
    """Страница турнира отдаёт ~105 последних результатов — ранние туры сезона выпадают, и расчётная таблица
    неполна. Страница каждой команды (`/team/<slug>/<id>/results/`) отдаёт её ~40 последних матчей: по всем командам
    лиги это весь сезон. Добавляются только недостающие матчи ЭТОГО турнира (то же название, обе команды из лиги,
    даты сезона); существующие матчи не меняются. После всех команд сезон помечается teamPagesFilledAt."""
    from collections import Counter

    from app.models.football import Team
    from app.providers.flashscore.matches import parse_event_list

    now = now or utcnow()
    rows = list(db.scalars(select(FootballMatch).where(FootballMatch.competition_id == comp_id,
                                                       FootballMatch.season_id == season.id)))
    names = Counter(r.tournament_name for r in rows if r.tournament_name)
    if not rows or not names:
        return {"teams": 0, "added": 0}
    league_name = names.most_common(1)[0][0]
    teams = {t for r in rows for t in (r.home_team_id, r.away_team_id) if t}
    ext_of: dict[str, tuple[int, str]] = {}
    for tid in teams:
        link = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER,
                                                          ExternalEntityLink.entity_type == "team",
                                                          ExternalEntityLink.internal_ref == f"team:{tid}"))
        team = db.get(Team, tid)
        if link is not None and team is not None and team.slug:
            ext_of[link.external_id] = (tid, team.slug)
    start, done, added = _season_start(season), 0, 0
    for ext, (_tid, slug) in ext_of.items():
        try:
            html = client.page(f"/team/{slug}/{ext}/results/")
        except SOFT_ERRORS:
            continue
        feed = embedded_feeds(html).get("results")
        if not feed:
            continue
        _, events = parse_event_list(feed, "results")
        for e in events:
            if e.tournament_name != league_name or e.status != "finished" or e.start_ts is None:
                continue
            when = datetime.fromtimestamp(e.start_ts, timezone.utc)
            h, a = ext_of.get(e.home.id or ""), ext_of.get(e.away.id or "")
            if when < start or when > now or h is None or a is None or e.score.home is None or e.score.away is None:
                continue
            if db.scalar(select(FootballMatch.id).where(FootballMatch.source == PROVIDER, FootballMatch.external_id == e.id)):
                continue
            db.add(FootballMatch(source=PROVIDER, external_id=e.id, competition_id=comp_id, season_id=season.id,
                                 tournament_name=league_name, start_time=when, status="finished", stage_code=e.stage_code,
                                 home_team_id=h[0], away_team_id=a[0], home_score=e.score.home, away_score=e.score.away,
                                 ht_home=e.score.ht_home, ht_away=e.score.ht_away, format_version="team-page"))
            added += 1
        done += 1
        db.commit()
    if done and done == len(ext_of) and len(ext_of) == len(teams):
        season.availability = {**(season.availability or {}), "teamPagesFilledAt": now.isoformat(), "teamPagesTeams": done}
        db.commit()
    return {"teams": len(teams), "pages": done, "added": added}


def adopt_orphan_matches(db: Session, comp_id: str, season: Season) -> int:
    """Матчи лиги, уже лежащие в архиве без турнира/сезона (из «последних матчей» и очных встреч), привязываются
    к турниру: то же название, обе команды из лиги, дата в сезоне. Без запросов."""
    from collections import Counter

    rows = list(db.scalars(select(FootballMatch).where(FootballMatch.competition_id == comp_id,
                                                       FootballMatch.season_id == season.id)))
    names = Counter(r.tournament_name for r in rows if r.tournament_name)
    if not names:
        return 0
    teams = {t for r in rows for t in (r.home_team_id, r.away_team_id) if t}
    start = _season_start(season)
    orphans = db.scalars(select(FootballMatch).where(
        FootballMatch.source == PROVIDER, FootballMatch.status == "finished",
        FootballMatch.tournament_name == names.most_common(1)[0][0], FootballMatch.start_time >= start,
        FootballMatch.home_team_id.in_(teams), FootballMatch.away_team_id.in_(teams),
        (FootballMatch.competition_id.is_(None)) | (FootballMatch.season_id.is_(None))))
    n = 0
    for fm in orphans:
        if fm.competition_id not in (None, comp_id):
            continue
        fm.competition_id, fm.season_id = comp_id, season.id
        n += 1
    db.commit()
    return n


def current_league_seasons(db: Session) -> list[tuple[str, Season]]:
    out = []
    for comp in db.scalars(select(Competition).where(Competition.sport == "football", Competition.enabled.is_(True),
                                                     Competition.kind == "league")):
        season_id = db.scalar(select(FootballMatch.season_id).where(FootballMatch.competition_id == comp.id,
                                                                    FootballMatch.season_id.is_not(None))
                              .order_by(FootballMatch.start_time.desc()).limit(1))
        season = db.get(Season, season_id) if season_id else None
        if season is not None:
            out.append((comp.id, season))
    return out


def leagues_needing_fill(db: Session) -> list[tuple[str, Season]]:
    """Футбольные лиги текущего сезона, у которых расчётная таблица неполна и сезон ещё не догружался со страниц команд."""
    from app.services.football_metrics import compute_table

    # только национальные лиги: у еврокубков и турниров сборных групповой формат — одна общая таблица неверна
    out = []
    for comp_id, season in current_league_seasons(db):
        if (season.availability or {}).get("teamPagesFilledAt"):
            continue
        t = compute_table(db, comp_id, season.id)
        if t is not None and not t["complete"]:
            out.append((comp_id, season))
    return out


def fill_tables_step(db: Session, settings: Settings, max_leagues: int = 1) -> list[dict[str, Any]]:
    """Догрузка сезона со страниц команд для лиг с неполной таблицей (по одной за цикл, ~20 запросов)."""
    done = []
    adopted = sum(adopt_orphan_matches(db, c, s) for c, s in current_league_seasons(db))
    if adopted:
        fs.refresh_cards(db)
        db.commit()
    for comp_id, season in leagues_needing_fill(db)[:max_leagues]:
        client = make_client(db, settings, max_requests=30)
        run = SyncRun(provider=PROVIDER, sport="football", kind="flashscore_net_fill_table",
                      params={"competitionId": comp_id, "seasonId": season.id})
        db.add(run)
        db.commit()
        try:
            res = fill_from_team_pages(db, client, comp_id, season)
            run.status, run.details = "ok", res
        except (FlashscoreAccessDenied, FlashscoreBudgetExhausted) as exc:
            run.status, run.error = "error", str(exc)[:300]
        finally:
            run.requests_made = client.requests
            client.close()
        run = db.get(SyncRun, run.id)
        run.finished_at = utcnow()
        db.commit()
        done.append({"competition": comp_id, **(run.details or {})})
    if done:
        fs.refresh_cards(db)
        db.commit()
    return done
