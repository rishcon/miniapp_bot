"""Синхронизация и обогащение теннисных матчей (docs.tennis-api.com).

Поддерживает ATP, WTA и турниры Большого шлема.
Парные и микст-матчи в список прогнозов не включаются (раздел 4 ТЗ),
но учитываются в истории активности игроков и блоке дополнительной нагрузки.
При отсутствии данных ничего не выдумывается; квота (50 req/day) и кеш контролируются.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.gameday import game_day_iso
from app.config import Settings
from app.db import SessionLocal
from app.models import (
    Competition,
    DataSource,
    HeadToHeadCache,
    Match,
    OddsSnapshot,
    ProviderMatchLink,
    SyncRun,
    TennisPlayerCache,
    TennisRankingCache,
    utcnow,
)
from app.providers.base import ProviderError, QuotaExceeded
from app.providers.open_meteo import OpenMeteoClient
from app.providers.tennis import (
    PROVIDER,
    NormalizedTennisMatch,
    TennisApiClient,
    TennisQuote,
    ioc_to_iso2,
    surface_label_ru,
)
from app.services.sync import PROVIDER_KEYS, merge_payload

logger = logging.getLogger("sportiq.tennis_sync")

TENNIS_PROVIDER_KEYS = PROVIDER_KEYS | {
    "participantACountry",
    "participantBCountry",
    "participantACountryCode",
    "participantBCountryCode",
    "surface",
    "surfaceId",
    "surfaceLabel",
    "isIndoor",
    "tennisTour",
}

_ATP_500_KEYWORDS = (
    "500", "rotterdam", "rio open", "acapulco", "dubai", "doha", "qatar exxonmobil",
    "dallas", "munich", "barcelona", "queen's", "queens", "halle", "hamburg",
    "washington", "citi open", "tokyo", "japan open", "beijing", "china open",
    "vienna", "erste bank", "basel", "swiss indoors",
)
_WTA_500_KEYWORDS = (
    "500", "brisbane", "adelaide", "linz", "abu dhabi", "merida", "charleston",
    "stuttgart", "strasbourg", "berlin", "bad homburg", "eastbourne", "washington",
    "monterrey", "guadalajara", "seoul", "ningbo", "tokyo", "pan pacific",
)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def _local_date(dt: datetime, tz: str) -> str:
    return _utc(dt).astimezone(ZoneInfo(tz)).date().isoformat()


def _score_text(home: int | None, away: int | None) -> str | None:
    if home is not None and away is not None:
        return f"{home}:{away}"
    return None


def map_tennis_competition(tm: NormalizedTennisMatch) -> str | None:
    """Определяет competition_id каталога для ATP, WTA и Большого шлема.

    Challenger (rank_id=1), ITF (rank_id=0) и Davis/Fed Cup не включаются
    в основной список матчей для прогнозов (раздел 4 ТЗ).
    """
    name = (tm.match.league_name or "").lower()
    gender = "men" if tm.tour == "atp" else "women"

    # Турниры Большого шлема
    if tm.rank_id == 4 or any(s in name for s in ("australian open", "roland garros", "french open", "wimbledon", "us open")):
        if "australian open" in name:
            return f"tn-australian-open-{gender}"
        if "roland garros" in name or "french open" in name:
            return f"tn-roland-garros-{gender}"
        if "wimbledon" in name:
            return f"tn-wimbledon-{gender}"
        if "us open" in name:
            return f"tn-us-open-{gender}"

    if "olympic" in name:
        return f"tn-olympics-{gender}"

    # Итоговые турниры
    if tm.rank_id == 7 or "atp finals" in name or "wta finals" in name:
        return "tn-atp-finals" if gender == "men" else "tn-wta-finals"

    # Masters 1000 / WTA 1000
    if tm.rank_id == 3 or "masters" in name or "1000" in name:
        return "tn-atp-masters-1000" if gender == "men" else "tn-wta-1000"

    # Main tour: 500 и 250 объединены у поставщика под rank_id=2
    if tm.rank_id == 2:
        keywords = _ATP_500_KEYWORDS if gender == "men" else _WTA_500_KEYWORDS
        if any(k in name for k in keywords):
            return "tn-atp-500" if gender == "men" else "tn-wta-500"
        return "tn-atp-250" if gender == "men" else "tn-wta-250"

    return None


def known_tennis_remaining(db: Session) -> int | None:
    """Последний известный остаток квоты tennis-api за текущие сутки UTC."""
    today_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    run = db.scalar(
        select(SyncRun)
        .where(
            SyncRun.provider == PROVIDER,
            SyncRun.sport == "tennis",
            SyncRun.quota_remaining.is_not(None),
            SyncRun.started_at >= today_start,
        )
        .order_by(SyncRun.id.desc())
        .limit(1)
    )
    return run.quota_remaining if run else None


def record_tennis_quota_checkpoint(remaining: int | None) -> None:
    """Сохраняет остаток после каждого реального HTTP-вызова.

    Так worker и CLI после перезапуска не начинают со старого остатка, если
    последние запросы были сделаны при обогащении профилей, H2H или рейтингов.
    """
    now = utcnow()
    with SessionLocal() as db:
        db.add(SyncRun(
            provider=PROVIDER,
            sport="tennis",
            kind="quota_checkpoint",
            params={},
            started_at=now,
            finished_at=now,
            status="ok",
            requests_made=1,
            quota_remaining=remaining,
        ))
        db.commit()


def _update_data_source(db: Session, status: str, now: datetime) -> None:
    # SyncRun uses operational statuses; the public API exposes a smaller,
    # stable vocabulary consumed by the frontend.
    public_status = {
        "ok": "online",
        "partial": "degraded",
        "skipped": "degraded",
        "error": "offline",
        "online": "online",
        "degraded": "degraded",
        "offline": "offline",
    }.get(status, "offline")
    src = db.get(DataSource, "src-tennis-api")
    if src is None:
        src = DataSource(
            id="src-tennis-api",
            name="Tennis API (ATP / WTA / Grand Slam)",
            scope="Теннис: расписание, результаты, рейтинги, история, H2H, покрытия, профили",
            status=public_status,
            last_sync=now,
        )
        db.add(src)
    else:
        src.status = public_status
        src.last_sync = now


def _build_tennis_payload(
    tm: NormalizedTennisMatch,
    comp: Competition,
    match_id: str,
    local_date: str,
    fetched_at: datetime,
) -> dict[str, Any]:
    m = tm.match
    fetched = _iso(fetched_at)
    surf_ru = surface_label_ru(tm.surface_name)
    weather_block: dict[str, Any]
    if tm.is_indoor:
        weather_block = {
            "applicable": False,
            "noteIfNotApplicable": f"Крытый корт ({surf_ru or tm.surface_name}) — погодные условия не влияют.",
            "surfaceCondition": surf_ru or tm.surface_name,
        }
    else:
        weather_block = {
            "applicable": False,
            "noteIfNotApplicable": "Данные недоступны: прогноз погоды ещё не запрашивался.",
            "surfaceCondition": surf_ru or tm.surface_name,
        }

    missing = ["Аналитика", "Коэффициенты", "Последние матчи", "Личные встречи", "Участие в паре и миксте", "Новости"]
    if not tm.is_indoor:
        missing.append("Погода")

    return {
        "id": match_id,
        "sport": "tennis",
        "country": comp.country if comp.country != "Мир" else (m.country or comp.country),
        "countryCode": comp.country_code or m.country_code,
        "competitionId": comp.id,
        "tournament": m.league_name or comp.name,
        "leagueLogoUrl": None,
        "round": m.round or "",
        "gender": comp.gender,
        "date": local_date,
        "startTimeIso": _iso(m.start_time),
        "lastUpdatedIso": fetched,
        "participantA": m.home.name,
        "participantB": m.away.name,
        "participantALogoUrl": None,
        "participantBLogoUrl": None,
        "participantACountry": tm.player1_country,
        "participantBCountry": tm.player2_country,
        "participantACountryCode": ioc_to_iso2(tm.player1_country),
        "participantBCountryCode": ioc_to_iso2(tm.player2_country),
        "venue": m.venue or surf_ru or "",
        # Страна не является городом. Если поставщик не указал город,
        # weather service честно покажет «Данные недоступны».
        "city": m.city or "",
        "surface": tm.surface_name,
        "surfaceId": tm.surface_id,
        "surfaceLabel": surf_ru,
        "isIndoor": tm.is_indoor,
        "tennisTour": tm.tour,
        "status": m.status,
        "score": _score_text(m.score_home, m.score_away),
        "periodScores": m.periods,
        "provider": {
            "name": PROVIDER,
            "externalId": m.external_id,
            "liveMatchId": tm.live_match_id,
            "status": m.provider_status,
            "season": m.season,
            "fetchedAt": fetched,
            "homeId": m.home.external_id,
            "awayId": m.away.external_id,
            "tour": tm.tour,
            "resultType": tm.result_type,
        },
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
        "standingsSource": "Турнирная таблица для тенниса не применяется; рейтинги ATP/WTA отражаются в теннисных факторах.",
        "recentA": [],
        "recentB": [],
        "headToHead": [],
        "lineups": {
            "sideAName": m.home.name,
            "sideBName": m.away.name,
            "confirmed": False,
            "sideAPlayers": [],
            "sideBPlayers": [],
            "source": "Для одиночного тенниса командные составы не применяются.",
        },
        "upcomingSchedule": [],
        "weather": weather_block,
        "oddsHistory": {"available": False, "timeline": []},
        "bettingVolume": {"available": False, "unavailableReason": "Данные недоступны: источник объёмов ставок не подключён"},
        "tennisDoublesParticipation": {
            "available": False,
            "playerADoubles": "Данные недоступны",
            "playerBDoubles": "Данные недоступны",
            "extraLoadNote": "История парных и микст-матчей ещё не проверялась.",
            "source": "Tennis API",
        },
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
                "name": "Tennis API",
                "category": "Расписание, результаты и профили",
                "url": "https://docs.tennis-api.com",
                "updatedAt": fetched,
                "reliability": "medium",
            }
        ],
        "reports": {},
        "limitations": {
            "completenessPct": 15,
            "missingBlocks": missing,
            "notes": "Доступны расписание и покрытие корта; профили, история и H2H загружаются при обогащении.",
        },
    }


def _merge_tennis_payload(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    if not old:
        return new
    merged = merge_payload(old, new)
    for k in TENNIS_PROVIDER_KEYS - PROVIDER_KEYS:
        if k in new:
            merged[k] = new[k]
    if old.get("namesSource") == "flashscore":
        # русские имена и турнир из Flashscore не затираются английскими; английские — для связки
        for key, en in (("participantA", "participantAEn"), ("participantB", "participantBEn"), ("tournament", "tournamentEn")):
            if key in new:
                merged[en] = new[key]
                merged[key] = old.get(key, new[key])
        for key in ("participantALogoUrl", "participantBLogoUrl"):
            if old.get(key):
                merged[key] = old[key]
    return merged


def store_tennis_odds(db: Session, match_id: str, quotes: list[TennisQuote], fetched_at: datetime) -> int:
    if not quotes:
        return 0
    latest: dict[tuple[str, str, str], Decimal] = {}
    for snap in db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == match_id).order_by(OddsSnapshot.id)):
        latest[(snap.bookmaker, snap.provider_bet_id, snap.provider_label)] = Decimal(snap.value)
    inserted = 0
    for q in quotes:
        label = f"{q.market}:{q.period}:{q.side}" + (f":{q.line}" if q.line is not None else "")
        bet_id = f"{q.market}_{q.period}"
        key = (q.bookmaker, bet_id, label)
        if latest.get(key) == q.value:
            continue
        db.add(OddsSnapshot(
            match_id=match_id,
            provider=PROVIDER,
            bookmaker=q.bookmaker,
            market=q.market,
            period=q.period,
            side=q.side,
            line=q.line,
            value=q.value,
            provider_bet_id=bet_id,
            provider_label=label,
            source_updated_at=None,
            fetched_at=fetched_at,
        ))
        latest[key] = q.value
        inserted += 1
    return inserted


def _record_doubles_upcoming(
    doubles_map: dict[tuple[str, str], list[dict[str, Any]]],
    tm: NormalizedTennisMatch,
    tz: str,
) -> None:
    """Фиксирует предстоящий парный/микст матч для обоих участников каждой пары."""
    match_date = _local_date(tm.match.start_time, tz)
    base = {
        "date": match_date,
        "startTimeIso": _iso(tm.match.start_time),
        "tournament": tm.match.league_name,
        "round": tm.match.round or "",
        "surface": surface_label_ru(tm.surface_name) or tm.surface_name,
        "isDoubles": True,
    }
    for members, pair_name, opp_name in (
        (tm.player1_members, tm.match.home.name, tm.match.away.name),
        (tm.player2_members, tm.match.away.name, tm.match.home.name),
    ):
        for member in members:
            pid = str(member.get("id") or "")
            if not pid:
                continue
            doubles_map.setdefault((tm.tour, pid), []).append({
                **base,
                "pair": pair_name,
                "opponentPair": opp_name,
            })


def sync_tennis_upcoming(
    db: Session,
    client: TennisApiClient,
    settings: Settings,
    *,
    days_ahead: int = 2,
    max_pages: int = 3,
) -> SyncRun:
    """Синхронизирует ближайшие одиночные матчи ATP, WTA и Большого шлема.

    Парные/микст-матчи читаются из того же ответа (без доп. запросов) и сохраняются
    только как нагрузка игроков.
    """
    now = utcnow()
    today_utc = now.date()
    end_utc = today_utc + timedelta(days=days_ahead)
    run = SyncRun(
        provider=PROVIDER,
        sport="tennis",
        kind="upcoming",
        params={"dateFrom": today_utc.isoformat(), "dateTo": end_utc.isoformat()},
    )
    db.add(run)
    db.commit()

    enabled_comps = {
        c.id: c
        for c in db.scalars(select(Competition).where(Competition.sport == "tennis", Competition.enabled.is_(True)))
    }
    before = client.requests_made
    received, saved, odds_saved = 0, 0, 0
    doubles_upcoming: dict[tuple[str, str], list[dict[str, Any]]] = {}
    errors: list[str] = []

    for tour in ("atp", "wta"):
        page = 1
        while page <= max_pages:
            try:
                items, has_next = client.upcoming_matches(
                    tour=tour,
                    date_from=today_utc,
                    date_to=end_utc,
                    group=None,  # берём и одиночные, и парные в одном запросе
                    page=page,
                    limit=100,
                )
            except QuotaExceeded as exc:
                errors.append(str(exc))
                break
            except ProviderError as exc:
                errors.append(str(exc))
                break

            received += len(items)
            fetched_at = utcnow()
            for tm in items:
                if tm.is_doubles:
                    _record_doubles_upcoming(doubles_upcoming, tm, settings.timezone_default)
                    continue
                comp_id = map_tennis_competition(tm)
                comp = enabled_comps.get(comp_id) if comp_id else None
                if comp is None:
                    continue

                link = db.scalar(
                    select(ProviderMatchLink).where(
                        ProviderMatchLink.provider == PROVIDER,
                        ProviderMatchLink.sport == "tennis",
                        ProviderMatchLink.external_id == tm.match.external_id,
                    )
                )
                if link is None and tm.live_match_id:
                    link = db.scalar(
                        select(ProviderMatchLink).where(
                            ProviderMatchLink.provider == PROVIDER,
                            ProviderMatchLink.sport == "tennis",
                            ProviderMatchLink.external_id == tm.live_match_id,
                        )
                    )
                match_id = link.match_id if link else f"tn-{tour}-{tm.match.external_id}"
                local_date = game_day_iso(tm.match.start_time, settings.timezone_default)  # игровой день
                payload = _build_tennis_payload(tm, comp, match_id, local_date, fetched_at)

                row = db.get(Match, match_id)
                if row is None:
                    row = Match(id=match_id, is_demo=False)
                    db.add(row)
                row.sport = "tennis"
                row.competition_id = comp.id
                row.date = local_date
                row.start_time = tm.match.start_time
                row.status = tm.match.status
                row.payload = _merge_tennis_payload(row.payload, payload)

                if link is None:
                    db.add(ProviderMatchLink(
                        provider=PROVIDER,
                        sport="tennis",
                        external_id=tm.match.external_id,
                        match_id=match_id,
                        source_updated_at=fetched_at,
                    ))
                else:
                    link.source_updated_at = fetched_at

                odds_saved += store_tennis_odds(db, match_id, tm.odds, fetched_at)
                if tm.h2h_summary and tm.h2h_summary.get("matchCount"):
                    row.payload = {
                        **row.payload,
                        "tennisH2HSummary": tm.h2h_summary,
                    }
                saved += 1

            if not has_next:
                break
            page += 1

    # Помечаем предстоящую парную активность на уже сохранённых одиночных матчах
    if doubles_upcoming:
        # SessionLocal использует autoflush=False; без явного flush только что
        # созданные одиночные матчи не видны следующему SELECT.
        db.flush()
        for m in db.scalars(select(Match).where(Match.sport == "tennis", Match.is_demo.is_(False), Match.status == "upcoming")):
            prov = (m.payload or {}).get("provider") or {}
            tour = prov.get("tour") or "atp"
            hid, aid = str(prov.get("homeId") or ""), str(prov.get("awayId") or "")
            d_a = doubles_upcoming.get((tour, hid), [])
            d_b = doubles_upcoming.get((tour, aid), [])
            if d_a or d_b:
                p = dict(m.payload)
                p["upcomingDoublesA"] = d_a
                p["upcomingDoublesB"] = d_b
                m.payload = p

    run.items_received = received
    run.items_saved = saved
    run.requests_made = client.requests_made - before
    run.quota_remaining = client.remaining_today
    run.details = {"oddsSaved": odds_saved, "doublesPlayersFound": len(doubles_upcoming), "errors": errors[:10]}
    if errors and saved == 0:
        run.status = "skipped" if any("резерв" in e or "осталось" in e for e in errors) else "error"
        run.error = "; ".join(errors)
    elif errors:
        run.status = "partial"
        run.error = "; ".join(errors)
    else:
        run.status = "ok"
    run.finished_at = utcnow()
    _update_data_source(db, run.status, run.finished_at)
    db.commit()
    logger.info("tennis sync upcoming: %s, получено %s, сохранено %s, запросов %s", run.status, received, saved, run.requests_made)
    return run


def _align_result_to_match(tm: NormalizedTennisMatch, existing_payload: dict[str, Any]) -> tuple[str | None, list[dict[str, object]]]:
    """В /results player1 — победитель. Выравниваем счёт под homeId/awayId существующего матча."""
    prov = existing_payload.get("provider") or {}
    home_id = str(prov.get("homeId") or "")
    away_id = str(prov.get("awayId") or "")
    winner_id = tm.match.home.external_id
    loser_id = tm.match.away.external_id
    s_win, s_lose = tm.match.score_home, tm.match.score_away
    periods = list(tm.match.periods)

    if home_id and away_id and home_id == loser_id and away_id == winner_id:
        s_home, s_away = s_lose, s_win
        periods = [{"label": p["label"], "home": p["away"], "away": p["home"]} for p in periods]
    else:
        s_home, s_away = s_win, s_lose
    return _score_text(s_home, s_away), periods


def sync_tennis_results(
    db: Session,
    client: TennisApiClient,
    day: date,
    local_tz: str = "Asia/Almaty",
    *,
    max_pages: int = 2,
) -> SyncRun:
    """Получает завершённые матчи за день и обновляет статусы/счёт существующих матчей."""
    run = SyncRun(provider=PROVIDER, sport="tennis", kind="results", params={"date": day.isoformat()})
    db.add(run)
    db.commit()

    before = client.requests_made
    received, updated = 0, 0
    errors: list[str] = []

    for tour in ("atp", "wta"):
        page = 1
        while page <= max_pages:
            try:
                items, has_next = client.results_by_date(tour, day, group="both", page=page, page_size=100)
            except (QuotaExceeded, ProviderError) as exc:
                errors.append(str(exc))
                break
            received += len(items)
            fetched_at = utcnow()
            for tm in items:
                if tm.is_doubles:
                    continue
                # Ищем существующий матч по liveMatchId или по паре игроков на дату
                candidate_ids = [x for x in (tm.live_match_id, tm.match.external_id) if x]
                link = None
                for ext in candidate_ids:
                    link = db.scalar(
                        select(ProviderMatchLink).where(
                            ProviderMatchLink.provider == PROVIDER,
                            ProviderMatchLink.sport == "tennis",
                            ProviderMatchLink.external_id == ext,
                        )
                    )
                    if link is not None:
                        break
                match_row: Match | None = db.get(Match, link.match_id) if link else None
                if match_row is None:
                    # Поиск среди матчей без внешнего ID (если в upcoming был numeric id, а в results matchKey)
                    for m in db.scalars(select(Match).where(Match.sport == "tennis", Match.is_demo.is_(False))):
                        prov = (m.payload or {}).get("provider") or {}
                        if prov.get("liveMatchId") and tm.live_match_id and prov.get("liveMatchId") == tm.live_match_id:
                            match_row = m
                            break
                        if {str(prov.get("homeId") or ""), str(prov.get("awayId") or "")} == {
                            tm.match.home.external_id,
                            tm.match.away.external_id,
                        } and abs((_utc(m.start_time) - _utc(tm.match.start_time)).total_seconds()) <= 48 * 3600:
                            match_row = m
                            break

                if match_row is None:
                    continue
                score_str, periods = _align_result_to_match(tm, match_row.payload)
                p = dict(match_row.payload)
                p["status"] = "finished"
                p["score"] = score_str
                p["periodScores"] = periods
                p["lastUpdatedIso"] = _iso(fetched_at)
                p["provider"] = {
                    **(p.get("provider") or {}),
                    "status": tm.result_type or "completed",
                    "resultType": tm.result_type,
                    "fetchedAt": _iso(fetched_at),
                }
                match_row.status = "finished"
                match_row.payload = p
                updated += 1
            if not has_next:
                break
            page += 1

    run.items_received = received
    run.items_saved = updated
    run.requests_made = client.requests_made - before
    run.quota_remaining = client.remaining_today
    run.error = "; ".join(errors) if errors else None
    run.status = "error" if (errors and updated == 0) else ("partial" if errors else "ok")
    run.finished_at = utcnow()
    db.commit()
    return run


def sync_tennis_rankings(
    db: Session,
    client: TennisApiClient,
    settings: Settings,
    *,
    tours: tuple[str, ...] = ("atp", "wta"),
    groups: tuple[str, ...] = ("singles",),
    force: bool = False,
) -> int:
    """Обновляет кеш рейтингов ATP/WTA, если истёк TTL."""
    now = utcnow()
    ttl = timedelta(hours=settings.tennis_rankings_ttl_hours)
    saved = 0
    for tour in tours:
        for group in groups:
            if not force:
                latest = db.scalar(
                    select(TennisRankingCache)
                    .where(TennisRankingCache.tour == tour, TennisRankingCache.group == group, TennisRankingCache.race.is_(False))
                    .order_by(TennisRankingCache.fetched_at.desc())
                    .limit(1)
                )
                if latest and now - _utc(latest.fetched_at) < ttl:
                    continue
            try:
                entries, _ = client.rankings(tour, group=group, race=False, page=1, page_size=100)
            except (QuotaExceeded, ProviderError) as exc:
                logger.warning("tennis rankings %s/%s: %s", tour, group, exc)
                continue
            for e in entries:
                if not e.player_id:
                    continue
                row = db.scalar(
                    select(TennisRankingCache).where(
                        TennisRankingCache.tour == e.tour,
                        TennisRankingCache.group == e.group,
                        TennisRankingCache.race.is_(e.race),
                        TennisRankingCache.player_id == e.player_id,
                    )
                )
                if row is None:
                    row = TennisRankingCache(
                        tour=e.tour, group=e.group, race=e.race, player_id=e.player_id,
                        position=e.position, points=e.points, player_name=e.player_name,
                        country=e.country, country_code=e.country_code, ranking_date=e.ranking_date, fetched_at=now,
                    )
                    db.add(row)
                else:
                    row.position = e.position
                    row.points = e.points
                    row.player_name = e.player_name
                    row.country = e.country
                    row.country_code = e.country_code
                    row.ranking_date = e.ranking_date
                    row.fetched_at = now
                saved += 1
            db.commit()
    return saved


def _get_or_fetch_player(
    db: Session,
    client: TennisApiClient | None,
    tour: str,
    player_id: str,
    player_name: str,
    settings: Settings,
    now: datetime,
    *,
    fetch_remote: bool,
) -> TennisPlayerCache | None:
    if not player_id:
        return None
    row = db.scalar(
        select(TennisPlayerCache).where(TennisPlayerCache.tour == tour, TennisPlayerCache.external_id == player_id)
    )
    profile_ttl = timedelta(hours=settings.tennis_profile_ttl_hours)
    history_ttl = timedelta(hours=12)

    need_profile = row is None or row.profile is None or (
        row.profile_fetched_at is None or now - _utc(row.profile_fetched_at) > profile_ttl
    )
    need_history = row is None or row.recent_matches is None or (
        row.history_fetched_at is None or now - _utc(row.history_fetched_at) > history_ttl
    )
    if not fetch_remote or client is None or (not need_profile and not need_history):
        return row

    if row is None:
        row = TennisPlayerCache(tour=tour, external_id=player_id, name=player_name)
        db.add(row)

    if need_profile:
        try:
            prof = client.player_profile(tour, player_id)
            if prof is not None:
                row.name = prof.name
                row.country_code = prof.country_code
                row.profile = {
                    "id": prof.external_id,
                    "name": prof.name,
                    "country": prof.country,
                    "countryCode": prof.country_code,
                    "birthday": prof.birthday,
                    "playerStatus": prof.player_status,
                    "currentRank": prof.current_rank,
                    "points": prof.points,
                    "progress": prof.progress,
                    "bestRank": prof.best_rank,
                    "bestRankDate": prof.best_rank_date,
                    "rankingDate": prof.ranking_date,
                    "turnedPro": prof.turned_pro,
                    "heightCm": prof.height_cm,
                    "weightKg": prof.weight_kg,
                    "plays": prof.plays,
                    "coach": prof.coach,
                    "form": prof.form,
                }
                row.profile_fetched_at = now
            try:
                surf = client.player_surface_summary(tour, player_id)
                row.surface_summary = surf
            except (QuotaExceeded, ProviderError):
                pass
        except (QuotaExceeded, ProviderError) as exc:
            logger.debug("tennis profile %s/%s: %s", tour, player_id, exc)

    if need_history:
        try:
            past = client.player_past_matches(tour, player_id, group="both", page=1, page_size=25)
            row.recent_matches = [
                {
                    "externalId": pm.external_id,
                    "date": pm.date.isoformat() if pm.date else None,
                    "tournament": pm.tournament_name,
                    "surface": surface_label_ru(pm.surface_name) or pm.surface_name,
                    "round": pm.round_name,
                    "isDoubles": pm.is_doubles,
                    "winnerId": pm.winner_id,
                    "winnerName": pm.winner_name,
                    "loserId": pm.loser_id,
                    "loserName": pm.loser_name,
                    "winnerMembers": pm.winner_members,
                    "loserMembers": pm.loser_members,
                    "result": pm.result,
                    "resultType": pm.result_type,
                }
                for pm in past
            ]
            row.history_fetched_at = now
        except (QuotaExceeded, ProviderError) as exc:
            logger.debug("tennis history %s/%s: %s", tour, player_id, exc)

    db.commit()
    return row


def _player_participates_in_past(entry: dict[str, Any], player_id: str) -> tuple[bool, str, str]:
    """Возвращает (is_win, opponent_name, role_label)."""
    if str(entry.get("winnerId")) == player_id:
        return True, str(entry.get("loserName") or "—"), "Победа"
    for m in entry.get("winnerMembers") or []:
        if str(m.get("id") or "") == player_id:
            return True, str(entry.get("loserName") or "—"), "Победа"
    return False, str(entry.get("winnerName") or "—"), "Поражение"


def _recent_from_cache(
    cache: TennisPlayerCache | None,
    player_id: str,
    tz: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if not cache or not cache.recent_matches:
        return []
    out: list[dict[str, Any]] = []
    for entry in cache.recent_matches:
        is_win, opponent, _ = _player_participates_in_past(entry, player_id)
        dt_raw = entry.get("date")
        dt = datetime.fromisoformat(dt_raw.replace("Z", "+00:00")) if dt_raw else None
        t_name = entry.get("tournament") or ""
        if entry.get("isDoubles"):
            t_name = f"[Пара/Микст] {t_name}"
        out.append({
            "date": _local_date(dt, tz) if dt else "",
            "opponent": opponent,
            "homeOrAway": "neutral",
            "score": entry.get("result") or "—",
            "outcome": "W" if is_win else "L",
            "tournament": t_name,
        })
        if len(out) >= limit:
            break
    return out


def _doubles_activity(
    cache: TennisPlayerCache | None,
    upcoming_doubles: list[dict[str, Any]],
    player_name: str,
    now: datetime,
    tz: str,
) -> tuple[str, int]:
    """Формирует честное описание парной/микст-активности игрока за 14 дней + предстоящие."""
    recent_doubles = []
    if cache and cache.recent_matches:
        cutoff = now - timedelta(days=14)
        for entry in cache.recent_matches:
            if not entry.get("isDoubles"):
                continue
            dt_raw = entry.get("date")
            dt = datetime.fromisoformat(dt_raw.replace("Z", "+00:00")) if dt_raw else None
            if dt and _utc(dt) >= cutoff:
                recent_doubles.append((dt, entry))

    parts: list[str] = []
    if recent_doubles:
        last_dt, last_e = recent_doubles[0]
        parts.append(
            f"{len(recent_doubles)} матч(а/ей) за 14 дн. (последний {_local_date(last_dt, tz)}: "
            f"{last_e.get('tournament') or ''}, {last_e.get('result') or '—'})"
        )
    if upcoming_doubles:
        u = upcoming_doubles[0]
        parts.append(f"заявлен(а) в ближайшем парном/микст матче {u['date']} ({u['tournament']})")

    total = len(recent_doubles) + len(upcoming_doubles)
    if not parts:
        if cache and cache.recent_matches is not None:
            return f"{player_name}: парные и микст-матчи за последние 14 дней не зафиксированы.", 0
        return f"{player_name}: данные по парному разряду не загружены.", 0
    return f"{player_name}: " + "; ".join(parts) + ".", total


def _tennis_h2h(
    db: Session,
    client: TennisApiClient | None,
    tour: str,
    p1_id: str,
    p2_id: str,
    now: datetime,
    *,
    fetch_remote: bool,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not p1_id or not p2_id:
        return None, None
    a, b = sorted((p1_id, p2_id))
    pair_key = f"{tour}:{a}-{b}"
    cached = db.scalar(select(HeadToHeadCache).where(HeadToHeadCache.sport == "tennis", HeadToHeadCache.pair_key == pair_key))
    if cached and now - _utc(cached.fetched_at) < timedelta(days=7):
        return cached.entries, "Tennis API (H2H)"
    if not fetch_remote or client is None:
        return (cached.entries, "Tennis API (H2H, кеш)") if cached else (None, None)
    try:
        entries = client.h2h_matches(tour, p1_id, p2_id, page=1, page_size=15)
    except (QuotaExceeded, ProviderError):
        return (cached.entries, "Tennis API (H2H, кеш)") if cached else (None, None)
    if cached is None:
        db.add(HeadToHeadCache(sport="tennis", pair_key=pair_key, entries=entries, fetched_at=now))
    else:
        cached.entries, cached.fetched_at = entries, now
    db.commit()
    return entries, "Tennis API (H2H)"


def _player_traits_text(
    name: str,
    cache: TennisPlayerCache | None,
    ranking_row: TennisRankingCache | None,
    surface_name: str | None,
) -> tuple[str | None, str | None]:
    prof = (cache.profile if cache else None) or {}
    rank = prof.get("currentRank") or (ranking_row.position if ranking_row else None)
    points = prof.get("points") or (ranking_row.points if ranking_row else None)
    plays = prof.get("plays")
    best_rank = prof.get("bestRank")
    coach = prof.get("coach")

    summary_bits: list[str] = []
    if rank is not None:
        summary_bits.append(f"№{rank}" + (f" ({points} очков)" if points else ""))
    if plays:
        summary_bits.append(plays)
    if not summary_bits:
        return None, None

    detail_bits = [f"{name}: " + ", ".join(summary_bits)]
    if best_rank is not None:
        detail_bits.append(f"лучший рейтинг №{best_rank}")
    if coach:
        detail_bits.append(f"тренер {coach}")
    if cache and cache.surface_summary and surface_name:
        for row in cache.surface_summary:
            court = str(row.get("court") or row.get("surface") or "")
            if court.lower() == surface_name.lower():
                w = row.get("wins") or row.get("win")
                l = row.get("losses") or row.get("loss")
                if w is not None and l is not None:
                    detail_bits.append(f"на покрытии {surface_label_ru(surface_name)}: {w}–{l}")
                break
    return ", ".join(summary_bits), "; ".join(detail_bits) + "."


def _tennis_fatigue(
    p1_name: str,
    p2_name: str,
    cache_a: TennisPlayerCache | None,
    cache_b: TennisPlayerCache | None,
    start_time: datetime,
    tz: str,
) -> dict[str, Any] | None:
    parts: list[str] = []
    details: list[str] = []
    for name, cache in ((p1_name, cache_a), (p2_name, cache_b)):
        if not cache or not cache.recent_matches:
            details.append(f"{name}: прошлые матчи не загружены.")
            continue
        dated = []
        for e in cache.recent_matches:
            if e.get("date"):
                dt = _utc(datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00")))
                if dt < _utc(start_time):
                    dated.append((dt, e))
        if not dated:
            details.append(f"{name}: недавние матчи до старта не найдены.")
            continue
        dated.sort(key=lambda x: x[0], reverse=True)
        prev_dt, prev_e = dated[0]
        days = max(0.0, (_utc(start_time) - prev_dt).total_seconds() / 86400)
        kind = "парный/микст" if prev_e.get("isDoubles") else "одиночный"
        parts.append(f"{name} — {days:.1f} дн.")
        details.append(
            f"{name}: последний матч ({kind}) {_local_date(prev_dt, tz)} "
            f"({prev_e.get('tournament') or ''}, {prev_e.get('result') or '—'})."
        )
    if not parts:
        return None
    return {
        "summary": "Отдых перед матчем (с учётом пар и микста): " + ", ".join(parts),
        "explanation": " ".join(details),
        "source": "История матчей Tennis API (одиночный, парный и микст разряды); расчёт SPORTIQ",
    }


def tennis_completeness(payload: dict[str, Any]) -> dict[str, Any]:
    is_indoor = bool(payload.get("isIndoor"))
    blocks: list[tuple[str, bool | None]] = [
        ("Расписание и счёт", True),
        ("Коэффициенты", (payload.get("oddsHistory") or {}).get("available", False)),
        ("Последние матчи", bool(payload.get("recentA") or payload.get("recentB"))),
        ("Личные встречи", bool(payload.get("headToHead"))),
        ("Профили и рейтинги", bool(payload.get("tennisPlayerTraits"))),
        ("Участие в паре и миксте", bool((payload.get("tennisDoublesParticipation") or {}).get("available"))),
        ("Усталость и отдых", bool(payload.get("fatigueAndTravel"))),
        ("Погода", None if is_indoor else (payload.get("weather") or {}).get("applicable", False)),
        ("Новости", bool(payload.get("newsCheckedAt"))),
        ("Аналитика", bool(payload.get("analyticsAvailable"))),
    ]
    applicable = [(n, v) for n, v in blocks if v is not None]
    got = [n for n, v in applicable if v]
    missing = [n for n, v in applicable if not v]
    notes = f"Получено {len(got)} из {len(applicable)} применимых блоков."
    if is_indoor:
        notes += " Крытый корт — погода не применяется."
    return {"completenessPct": round(len(got) / len(applicable) * 100), "missingBlocks": missing, "notes": notes}


def enrich_tennis_match(
    db: Session,
    match: Match,
    client: TennisApiClient | None,
    settings: Settings,
    *,
    geo: OpenMeteoClient | None = None,  # зарезервировано для единого интерфейса обогащения
    fetch_remote: bool = False,
    now: datetime | None = None,
) -> None:
    """Обогащает карточку теннисного матча из кеша и (при fetch_remote=True) через Tennis API."""
    del geo
    now = now or utcnow()
    tz = settings.timezone_default
    payload = dict(match.payload)
    prov = payload.get("provider") or {}
    tour = str(prov.get("tour") or payload.get("tennisTour") or "atp").lower()
    p1_id = str(prov.get("homeId") or "")
    p2_id = str(prov.get("awayId") or "")
    p1_name = payload.get("participantA") or "—"
    p2_name = payload.get("participantB") or "—"

    cache_a = _get_or_fetch_player(db, client, tour, p1_id, p1_name, settings, now, fetch_remote=fetch_remote)
    cache_b = _get_or_fetch_player(db, client, tour, p2_id, p2_name, settings, now, fetch_remote=fetch_remote)
    rank_a = db.scalar(
        select(TennisRankingCache).where(
            TennisRankingCache.tour == tour, TennisRankingCache.group == "singles",
            TennisRankingCache.race.is_(False), TennisRankingCache.player_id == p1_id,
        )
    ) if p1_id else None
    rank_b = db.scalar(
        select(TennisRankingCache).where(
            TennisRankingCache.tour == tour, TennisRankingCache.group == "singles",
            TennisRankingCache.race.is_(False), TennisRankingCache.player_id == p2_id,
        )
    ) if p2_id else None

    recent_a = _recent_from_cache(cache_a, p1_id, tz)
    recent_b = _recent_from_cache(cache_b, p2_id, tz)
    if recent_a or recent_b:
        payload["recentA"] = recent_a
        payload["recentB"] = recent_b
        payload["recentSource"] = "Tennis API (одиночные, парные и микст матчи)"

    h2h_entries, h2h_src = _tennis_h2h(db, client, tour, p1_id, p2_id, now, fetch_remote=fetch_remote)
    if h2h_entries is not None:
        payload["headToHead"] = h2h_entries
        payload["headToHeadSource"] = h2h_src

    surface_name = payload.get("surface")
    sum_a, det_a = _player_traits_text(p1_name, cache_a, rank_a, surface_name)
    sum_b, det_b = _player_traits_text(p2_name, cache_b, rank_b, surface_name)
    if sum_a or sum_b:
        surf_ru = payload.get("surfaceLabel") or surface_label_ru(surface_name)
        surf_note = f" Покрытие: {surf_ru}." if surf_ru else ""
        payload["tennisPlayerTraits"] = {
            "summary": " / ".join(x for x in (f"{p1_name}: {sum_a}" if sum_a else None, f"{p2_name}: {sum_b}" if sum_b else None) if x),
            "explanation": " ".join(x for x in (det_a, det_b) if x) + surf_note,
            "source": "Профили и рейтинги Tennis API",
        }

    txt_a, cnt_a = _doubles_activity(cache_a, payload.get("upcomingDoublesA") or [], p1_name, now, tz)
    txt_b, cnt_b = _doubles_activity(cache_b, payload.get("upcomingDoublesB") or [], p2_name, now, tz)
    has_history_info = bool((cache_a and cache_a.recent_matches is not None) or (cache_b and cache_b.recent_matches is not None) or payload.get("upcomingDoublesA") or payload.get("upcomingDoublesB"))
    if has_history_info:
        extra_note = (
            "Обнаружена дополнительная игровая нагрузка в парном разряде или миксте — учтено в расчёте отдыха."
            if (cnt_a + cnt_b) > 0
            else "За последние 14 дней парная и микст-нагрузка не выявлена."
        )
        payload["tennisDoublesParticipation"] = {
            "available": True,
            "playerADoubles": txt_a,
            "playerBDoubles": txt_b,
            "extraLoadNote": extra_note,
            "source": "Tennis API (история и расписание парных/микст-матчей)",
        }

    fatigue_block = _tennis_fatigue(p1_name, p2_name, cache_a, cache_b, match.start_time, tz)
    if fatigue_block:
        payload["fatigueAndTravel"] = fatigue_block

    from app.services.match_context import odds_history

    payload["oddsHistory"] = odds_history(db, match)
    match.payload = payload
    match.payload = {**payload, "limitations": tennis_completeness(payload)}
    db.commit()


def enrich_tennis_upcoming(
    db: Session,
    client: TennisApiClient | None,
    settings: Settings,
    now: datetime | None = None,
    *,
    max_remote_matches: int = 8,
) -> int:
    """Обогащает ближайшие одиночные теннисные матчи с учётом лимита запросов."""
    now = now or utcnow()
    horizon = now + timedelta(days=2)
    matches = list(
        db.scalars(
            select(Match)
            .where(Match.sport == "tennis", Match.is_demo.is_(False), Match.status == "upcoming")
            .order_by(Match.start_time)
        )
    )
    done = 0
    remote_budget = max_remote_matches
    for m in matches:
        if not (now - timedelta(hours=1) <= _utc(m.start_time) <= horizon):
            continue
        allow_remote = client is not None and remote_budget > 0
        before = client.requests_made if client else 0
        enrich_tennis_match(db, m, client, settings, fetch_remote=allow_remote, now=now)
        if client and client.requests_made > before:
            remote_budget -= 1
        done += 1
    return done
