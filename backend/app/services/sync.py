"""Синхронизация расписания и результатов из API-Sports в БД.

Один запрос на вид спорта и дату UTC возвращает все матчи дня; сохраняются только
матчи включённых турниров каталога. Блоки, для которых нет подключённого источника,
помечаются «Данные недоступны» с причиной — без вымышленных значений (раздел 5 ТЗ).
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.gameday import game_day_iso
from app.models import Competition, Match, ProviderMatchLink, SyncRun, utcnow
from app.providers.api_sports import PROVIDER, ApiSportsClient, map_status
from app.providers.base import NormalizedMatch, ProviderError, QuotaExceeded

logger = logging.getLogger("sportiq.sync")

UNAVAILABLE = "Данные недоступны: источник не подключён"
WEATHER_SPORTS = {"football", "tennis"}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _score_text(m: NormalizedMatch) -> str | None:
    if m.status in ("live", "finished") and m.score_home is not None and m.score_away is not None:
        return f"{m.score_home}:{m.score_away}"
    return None


def build_match_payload(m: NormalizedMatch, competition: Competition, match_id: str, local_date: str, fetched_at: datetime) -> dict[str, Any]:
    """Структура MatchItem (src/types/analytics.ts) только из подтверждённых данных поставщика."""
    fetched = _iso(fetched_at)
    missing = ["Аналитика", "Составы", "Статистика", "Коэффициенты", "Новости", "Мнения аналитиков", "Положение в таблице"]
    if m.sport in WEATHER_SPORTS:
        missing.append("Погода")
    return {
        "id": match_id,
        "sport": m.sport,
        "country": competition.country,
        "countryCode": competition.country_code,
        "competitionId": competition.id,
        "tournament": competition.name,
        "leagueLogoUrl": m.league_logo_url,
        "round": m.round or "",
        "gender": competition.gender,
        "date": local_date,
        "startTimeIso": _iso(m.start_time),
        "lastUpdatedIso": fetched,
        "participantA": m.home.name,
        "participantB": m.away.name,
        "participantALogoUrl": m.home.logo_url,
        "participantBLogoUrl": m.away.logo_url,
        "venue": m.venue or "",
        "city": m.city or "",
        "status": m.status,
        "score": _score_text(m),
        "periodScores": m.periods,
        "provider": {"name": PROVIDER, "externalId": m.external_id, "status": m.provider_status, "season": m.season,
                     "fetchedAt": fetched, "homeId": m.home.external_id, "awayId": m.away.external_id},
        "predictionStatus": "pending_analysis",
        "prediction": {
            "outcomeText": "Анализ не выполнен",
            "outcomeType": "win",
            "gamePeriod": "—",
            "odds": None,
            "calculatedProbabilityPct": None,
            "status": "pending_analysis",
            "generatedAt": fetched,
            "reasoning": "Аналитический модуль ещё не подключён.",
            "limitations": "Прогноз не формируется без проверенных входных данных.",
            "changeHistory": [],
        },
        "analyticsAvailable": False,
        "standings": [],
        "recentA": [],
        "recentB": [],
        "headToHead": [],
        "lineups": {
            "sideAName": m.home.name,
            "sideBName": m.away.name,
            "confirmed": False,
            "sideAPlayers": [],
            "sideBPlayers": [],
        },
        "upcomingSchedule": [],
        "weather": {
            "applicable": False,
            "noteIfNotApplicable": UNAVAILABLE if m.sport in WEATHER_SPORTS else "Для этого вида спорта погода не учитывается.",
        },
        "oddsHistory": {"available": False, "timeline": []},
        "bettingVolume": {"available": False, "unavailableReason": UNAVAILABLE},
        "news": [],
        "externalOpinions": {
            "available": False,
            "publicationsStudied": 0,
            "outcomeDistribution": [],
            "alignedCount": 0,
            "opposingCount": 0,
            "neutralCount": 0,
            "sources": [],
        },
        "sources": [
            {
                "id": f"{PROVIDER}-{m.external_id}",
                "name": "API-Sports",
                "category": "Расписание и счёт",
                "url": "https://api-sports.io",
                "updatedAt": fetched,
                "reliability": "medium",
            }
        ],
        "reports": {},
        "limitations": {
            "completenessPct": 10,
            "missingBlocks": missing,
            "notes": "Доступны расписание, статус и счёт от поставщика. Остальные блоки появятся после подключения источников.",
        },
    }


def known_remaining(db: Session, sport: str) -> int | None:
    """Последний известный остаток квоты за текущие сутки UTC (квота API-Sports сбрасывается в 00:00 UTC)."""
    today_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    run = db.scalar(
        select(SyncRun)
        .where(SyncRun.provider == PROVIDER, SyncRun.sport == sport, SyncRun.quota_remaining.is_not(None), SyncRun.started_at >= today_start)
        .order_by(SyncRun.id.desc())
        .limit(1)
    )
    return run.quota_remaining if run else None


# Поля, которые принадлежат поставщику расписания и обновляются при каждой синхронизации.
# Остальное (прогноз, отчёты, погода, новости, статистика) добавляется позже и не затирается.
PROVIDER_KEYS = {
    "id", "sport", "country", "countryCode", "competitionId", "tournament", "leagueLogoUrl", "round", "gender",
    "date", "startTimeIso", "lastUpdatedIso", "participantA", "participantB", "participantALogoUrl",
    "participantBLogoUrl", "venue", "city", "status", "score", "periodScores", "provider",
}


def merge_payload(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    if not old:
        return new
    merged = dict(old)
    merged.update({k: new[k] for k in PROVIDER_KEYS if k in new})
    return merged


def _mapped_competitions(db: Session, sport: str) -> dict[str, Competition]:
    """Внешний ID лиги → включённый турнир каталога."""
    result = {}
    for comp in db.scalars(select(Competition).where(Competition.sport == sport, Competition.enabled.is_(True))):
        ext = (comp.provider_ids or {}).get(PROVIDER)
        if ext:
            result[str(ext)] = comp
    return result


def sync_games_by_date(db: Session, client: ApiSportsClient, day: date, local_tz: str = "Asia/Almaty") -> SyncRun:
    sport = client.sport
    run = SyncRun(provider=PROVIDER, sport=sport, kind="games_by_date", params={"date": day.isoformat()})
    db.add(run)
    db.commit()

    competitions = _mapped_competitions(db, sport)
    if not competitions:
        run.status, run.finished_at, run.error = "skipped", utcnow(), "Нет включённых турниров с привязкой к поставщику"
        db.commit()
        return run

    tz = ZoneInfo(local_tz)
    requests_before = client.requests_made
    try:
        matches, problems = client.games_by_date(day)
    except QuotaExceeded as exc:
        run.status, run.error = "skipped", str(exc)
    except ProviderError as exc:
        run.status, run.error = "error", str(exc)
    else:
        fetched_at = utcnow()
        saved = 0
        unknown_status: dict[str, int] = {}
        for m in matches:
            comp = competitions.get(m.league_external_id)
            if comp is None:
                continue
            if map_status(m.provider_status) is None:
                unknown_status[m.provider_status] = unknown_status.get(m.provider_status, 0) + 1
            link = db.scalar(
                select(ProviderMatchLink).where(
                    ProviderMatchLink.provider == PROVIDER,
                    ProviderMatchLink.sport == sport,
                    ProviderMatchLink.external_id == m.external_id,
                )
            )
            match_id = link.match_id if link else f"as-{sport}-{m.external_id}"
            local_date = game_day_iso(m.start_time, local_tz)  # игровой день 06:00–06:00
            payload = build_match_payload(m, comp, match_id, local_date, fetched_at)

            row = db.get(Match, match_id)
            if row is None:
                row = Match(id=match_id, is_demo=False)
                db.add(row)
            row.sport, row.competition_id, row.date = sport, comp.id, local_date
            row.start_time, row.status = m.start_time, m.status
            row.payload = merge_payload(row.payload, payload)
            if link is None:
                db.add(ProviderMatchLink(provider=PROVIDER, sport=sport, external_id=m.external_id, match_id=match_id, source_updated_at=fetched_at))
            else:
                link.source_updated_at = fetched_at
            saved += 1

        run.items_received, run.items_saved = len(matches), saved
        run.details = {"parseProblems": problems[:20], "unknownStatusCodes": unknown_status}
        run.status = "partial" if problems or unknown_status else "ok"

    run.requests_made = client.requests_made - requests_before
    run.quota_remaining = client.remaining_today
    run.finished_at = utcnow()
    db.commit()
    logger.info("sync %s %s: %s, сохранено %s из %s, остаток %s", sport, day, run.status, run.items_saved, run.items_received, run.quota_remaining)
    return run
