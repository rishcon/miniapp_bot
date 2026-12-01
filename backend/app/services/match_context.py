"""Статистика и контекст матча (вкладки «Статистика», «Аналитика», «Коэффициенты»).

Источники и стоимость:
  • движение коэффициентов — свои снимки odds_snapshots (0 запросов);
  • травмы — API-Sports /injuries по матчу (футбол, 1 запрос; только события экспрессов);
  • очные встречи — API-Sports h2h (1 запрос на пару, кеш 7 дней);
  • последние матчи и календарь — свои синхронизированные матчи турниров каталога (0 запросов);
  • усталость — дни отдыха по календарю и расстояние по прямой между городами (координаты Open-Meteo);
  • полнота данных — подсчёт фактически полученных блоков.
Турнирная таблица текущего сезона на бесплатном тарифе закрыта — блок помечается недоступным.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competition, HeadToHeadCache, Match, OddsSnapshot, utcnow
from app.providers.api_sports import ApiSportsClient
from app.providers.base import ProviderError
from app.providers.open_meteo import OpenMeteoClient
from app.services.odds import is_preferred, latest_quotes, source_label
from app.services.weather import WEATHER_SPORTS, _country_filter, express_match_ids, locate

logger = logging.getLogger("sportiq.context")

TZ = "Asia/Almaty"
H2H_TTL = timedelta(days=7)
INJURIES_TTL = timedelta(hours=6)
FINISHED = {"finished"}

INJURY_REASONS_RU = {
    "knee injury": "травма колена", "hamstring injury": "травма задней поверхности бедра", "ankle injury": "травма голеностопа",
    "muscle injury": "мышечная травма", "calf injury": "травма икроножной мышцы", "groin injury": "травма паха",
    "thigh injury": "травма бедра", "back injury": "травма спины", "shoulder injury": "травма плеча", "foot injury": "травма стопы",
    "illness": "болезнь", "suspended": "дисквалификация", "red card": "дисквалификация (красная карточка)",
    "yellow cards": "дисквалификация (жёлтые карточки)", "injury": "травма", "knock": "ушиб", "inactive": "не заявлен",
}


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _local_date(dt: datetime) -> str:
    return _utc(dt).astimezone(ZoneInfo(TZ)).date().isoformat()


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


# --- коэффициенты ------------------------------------------------------------------


def odds_history(db: Session, match: Match, bookmaker: str = "1xBet") -> dict[str, Any]:
    """Движение котировки предпочтительного букмекера по выбранному исходу
    (событие экспресса) или по основному исходу (победа хозяев)."""
    from app.services.express import outcome_text
    from app.services.lifecycle import _active_reports

    selection = None
    for report in _active_reports(db):
        for leg in report.versions[-1].payload["legs"]:
            if leg["matchId"] == match.id:
                selection = leg["selection"]
    snaps = [s for s in db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == match.id)
                                   .order_by(OddsSnapshot.fetched_at, OddsSnapshot.id)) if is_preferred(s.bookmaker, [bookmaker])]
    if snaps:  # «1xBet» (API-Sports) и «1xBet.kz» (Flashscore) — разные книги: берём ту, что получена последней
        bookmaker = snaps[-1].bookmaker
        snaps = [s for s in snaps if s.bookmaker == bookmaker]
    if not snaps:
        return {"available": False, "timeline": [], "movementSummary": "Коэффициенты по матчу не запрашивались."}

    def pick(s: OddsSnapshot) -> bool:
        if selection:
            line = Decimal(selection["line"]) if selection["line"] is not None else None
            return (s.market, s.period, s.side) == (selection["market"], selection["period"], selection["side"]) and (
                (s.line is None and line is None) or (s.line is not None and line is not None and Decimal(s.line) == line))
        return s.market == "win" and s.side == "home" and s.period in ("regular_time", "match")

    chosen = [s for s in snaps if pick(s)]
    if not chosen:
        return {"available": False, "timeline": [], "movementSummary": "У букмекера нет котировки на этот исход."}
    p = match.payload
    first = chosen[0]
    label = outcome_text(first.market, first.period, first.side, Decimal(first.line) if first.line is not None else None,
                         p["participantA"], p["participantB"], match.sport)
    timeline = [{"recordedAt": _iso(s.fetched_at), "outcomeLabel": label, "odds": float(s.value),
                 "source": source_label(s.provider), "bookmaker": s.bookmaker} for s in chosen]
    current = next((q for q in latest_quotes(db, match.id) if q.bookmaker == bookmaker and q.market == first.market
                    and q.period == first.period and q.side == first.side
                    and ((q.line is None and first.line is None) or (q.line is not None and first.line is not None and q.line == Decimal(first.line)))), None)
    opening = float(first.value)
    cur = float(current.value) if current else None
    if cur is None:
        summary = f"Котировка {opening:.2f} снята с линии."
    elif abs(cur - opening) < 1e-9:
        summary = f"{label}: {cur:.2f}, без изменений с первого получения."
    else:
        change = (cur - opening) / opening * 100
        summary = f"{label}: {opening:.2f} → {cur:.2f} ({change:+.1f}%)."
    return {"available": True, "openingOdds": opening, "currentOdds": cur, "movementSummary": summary,
            "timeline": timeline,
            "source": f"{bookmaker} через {source_label(chosen[-1].provider)}; точки — моменты получения, когда значение менялось"}


# --- травмы ------------------------------------------------------------------------


def _reason_ru(reason: str | None) -> str | None:
    if not reason:
        return None
    return INJURY_REASONS_RU.get(reason.strip().lower(), reason)


def fetch_injuries(db: Session, client: ApiSportsClient, match: Match) -> bool:
    prov = match.payload.get("provider") or {}
    if match.sport != "football" or not prov.get("externalId") or not prov.get("homeId"):
        return False  # без ID команд травмы не разнести по сторонам
    try:
        items = client.injuries(prov["externalId"])
    except ProviderError as exc:
        logger.warning("Травмы %s: %s", match.id, exc)
        return False
    side_a, side_b = [], []
    for it in items:
        entry = {"name": it["player"] or "—", "role": "", "reason": _reason_ru(it["reason"]),
                 "status": "questionable" if (it["type"] or "").lower() == "questionable" else "out"}
        if it["teamId"] == str(prov.get("homeId")):
            side_a.append(entry)
        elif it["teamId"] == str(prov.get("awayId")):
            side_b.append(entry)
    payload = dict(match.payload)
    payload["injuries"] = {"sideA": side_a, "sideB": side_b, "source": "API-Sports, список травм и дисквалификаций на матч",
                           "fetchedAt": _iso(utcnow())}
    match.payload = payload
    db.commit()
    return True


# --- очные встречи ------------------------------------------------------------------


def head_to_head(db: Session, client: ApiSportsClient | None, match: Match, limit: int = 5) -> list[dict[str, Any]] | None:
    prov = match.payload.get("provider") or {}
    home, away = prov.get("homeId"), prov.get("awayId")
    if not home or not away:
        return None
    key = "-".join(sorted([str(home), str(away)], key=lambda x: int(x) if x.isdigit() else x))
    cache = db.scalar(select(HeadToHeadCache).where(HeadToHeadCache.sport == match.sport, HeadToHeadCache.pair_key == key))
    if cache is None or utcnow() - _utc(cache.fetched_at) > H2H_TTL:
        if client is None:
            return cache.entries if cache else None
        try:
            games = client.head_to_head(str(home), str(away))
        except ProviderError as exc:
            logger.warning("H2H %s: %s", match.id, exc)
            return cache.entries if cache else None
        finished = sorted((g for g in games if g.status == "finished" and g.score_home is not None), key=lambda g: g.start_time, reverse=True)
        entries = [{
            "date": _local_date(g.start_time), "tournament": g.league_name, "homeTeam": g.home.name, "awayTeam": g.away.name,
            "score": f"{g.score_home}:{g.score_away}",
            "winner": "home" if g.score_home > g.score_away else ("away" if g.score_away > g.score_home else "draw"),
        } for g in finished[:10]]
        if cache is None:
            cache = HeadToHeadCache(sport=match.sport, pair_key=key, entries=entries)
            db.add(cache)
        else:
            cache.entries, cache.fetched_at = entries, utcnow()
        db.commit()
    return cache.entries[:limit]


# --- форма, календарь, усталость ------------------------------------------------------


def _team_key(payload: dict[str, Any], side: str) -> tuple[str | None, str]:
    prov = payload.get("provider") or {}
    return (str(prov.get(f"{side}Id")) if prov.get(f"{side}Id") else None,
            payload["participantA" if side == "home" else "participantB"])


def _plays(m: Match, team_id: str | None, name: str) -> str | None:
    """'home' / 'away', если команда участвует в матче m (по ID, иначе по названию)."""
    for side in ("home", "away"):
        tid, tname = _team_key(m.payload, side)
        if (team_id and tid == team_id) or (not (team_id and tid) and tname == name):
            return side
    return None


def team_matches(db: Session, match: Match, side: str) -> tuple[list[Match], list[Match]]:
    """(прошедшие до матча, будущие после матча) этой команды по своим данным."""
    team_id, name = _team_key(match.payload, side)
    start = _utc(match.start_time)
    window = list(db.scalars(select(Match).where(Match.sport == match.sport, Match.is_demo.is_(False), Match.id != match.id,
                                                 Match.start_time >= start - timedelta(days=60),
                                                 Match.start_time <= start + timedelta(days=14))))
    mine = [(m, _plays(m, team_id, name)) for m in window]
    past = sorted([m for m, s in mine if s and _utc(m.start_time) < start and m.status in FINISHED and m.payload.get("score")],
                  key=lambda m: m.start_time, reverse=True)
    future = sorted([m for m, s in mine if s and _utc(m.start_time) > start and m.status in ("upcoming", "postponed")],
                    key=lambda m: m.start_time)
    return past, future


def recent_entries(match: Match, past: list[Match], side: str, limit: int = 5) -> list[dict[str, Any]]:
    team_id, name = _team_key(match.payload, side)
    out = []
    for m in past[:limit]:
        where = _plays(m, team_id, name)
        h, a = (int(x) for x in m.payload["score"].split(":"))
        mine, theirs = (h, a) if where == "home" else (a, h)
        out.append({
            "date": _local_date(m.start_time), "opponent": m.payload["participantB" if where == "home" else "participantA"],
            "homeOrAway": where, "score": f"{mine}:{theirs}",
            "outcome": "W" if mine > theirs else ("L" if mine < theirs else "D"), "tournament": m.payload.get("tournament", ""),
        })
    return out


def upcoming_entries(match: Match, future: list[Match], side: str, limit: int = 2) -> list[dict[str, Any]]:
    team_id, name = _team_key(match.payload, side)
    out = []
    for m in future[:limit]:
        where = _plays(m, team_id, name)
        out.append({
            "date": _local_date(m.start_time), "team": name,
            "opponent": m.payload["participantB" if where == "home" else "participantA"],
            "tournament": m.payload.get("tournament", ""),
            "daysRest": max(0, (_utc(m.start_time) - _utc(match.start_time)).days),
        })
    return out


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def _coords(db: Session, geo: OpenMeteoClient | None, m: Match) -> tuple[float, float] | None:
    city = (m.payload.get("city") or "").strip()
    if not city or geo is None:
        return None
    comp = db.get(Competition, m.competition_id)
    try:
        place = locate(db, geo, city, _country_filter(comp.country_code if comp else None))
    except ProviderError:
        return None
    return (float(place.latitude), float(place.longitude)) if place.found else None


def fatigue(db: Session, geo: OpenMeteoClient | None, match: Match, past_home: list[Match], past_away: list[Match]) -> dict[str, Any] | None:
    parts, details = [], []
    here = _coords(db, geo, match)
    for side, past in (("home", past_home), ("away", past_away)):
        name = _team_key(match.payload, side)[1]
        if not past:
            details.append(f"{name}: предыдущий матч не найден в загруженном расписании.")
            continue
        prev = past[0]
        rest = (_utc(match.start_time) - _utc(prev.start_time)).total_seconds() / 86400
        parts.append(f"{name} — {rest:.0f} дн.")
        line = f"{name}: предыдущий матч {_local_date(prev.start_time)} ({prev.payload.get('tournament', '')}"
        line += f", {prev.payload['city']})" if prev.payload.get("city") else ")"
        there = _coords(db, geo, prev)
        if here and there:
            line += f", расстояние до места матча по прямой около {round(_haversine_km(there, here), -1):.0f} км"
        details.append(line + ".")
    if not parts:
        return None
    return {
        "summary": "Отдых перед матчем: " + ", ".join(parts),
        "explanation": " ".join(details) + " Учитываются только матчи турниров каталога; кубковые и товарищеские игры могут отсутствовать. "
                       "Расстояние — по прямой между городами, фактический маршрут не известен.",
        "source": "Расписание API-Sports, координаты Open-Meteo; расчёт SPORTIQ",
    }


# --- полнота -------------------------------------------------------------------------


def completeness(match: Match) -> dict[str, Any]:
    p = match.payload
    # хоккей из Flashscore: составы (звенья) и отсутствующие есть у источника
    rosters = match.sport == "football" or (match.sport in ("hockey", "basketball") and bool(p.get("footballDetails")))
    blocks: list[tuple[str, bool | None]] = [
        ("Расписание и счёт", True),
        ("Коэффициенты", (p.get("oddsHistory") or {}).get("available", False)),
        ("Составы", (p.get("lineups") or {}).get("confirmed", False) if rosters else None),
        ("Травмы", bool(p.get("injuries")) if rosters else None),
        ("Последние матчи", bool(p.get("recentA") or p.get("recentB"))),
        ("Личные встречи", bool(p.get("headToHead"))),
        ("Турнирная таблица", bool(p.get("standings"))),
        ("Ближайший календарь", bool(p.get("upcomingSchedule"))),
        ("Погода", (p.get("weather") or {}).get("applicable", False) if match.sport in WEATHER_SPORTS else None),
        ("Новости", bool(p.get("newsCheckedAt"))),
        ("Усталость и перелёты", bool(p.get("fatigueAndTravel"))),
        ("Аналитика", bool(p.get("analyticsAvailable"))),
    ]
    applicable = [(n, v) for n, v in blocks if v is not None]
    got = [n for n, v in applicable if v]
    missing = [n for n, v in applicable if not v]
    notes = f"Получено {len(got)} из {len(applicable)} применимых блоков."
    if "Турнирная таблица" in missing:
        notes += (" Таблица поставщика недоступна; расчётная таблица показывается только при полном наборе результатов."
                  if match.sport == "football" else " Таблица текущего сезона недоступна на бесплатном тарифе API-Sports.")
    if not rosters:
        notes += " Составы и травмы для этого вида спорта у источника недоступны."
    return {"completenessPct": round(len(got) / len(applicable) * 100), "missingBlocks": missing, "notes": notes}


# --- сборка --------------------------------------------------------------------------


# --- Google Sports (SerpApi): только чтение сохранённых данных, без запросов ----------------


def google_standings(db: Session, match: Match):  # noqa: ANN201
    from app.services.google_sports_sync import standings_block

    return standings_block(db, match)


def google_leaders(db: Session, match: Match) -> dict[str, Any] | None:
    from app.services.google_sports_sync import leaders_block

    return leaders_block(db, match)


def standings_unavailable_reason(db: Session, match: Match) -> str:
    from app.providers.serpapi import SPORT_CODES
    from app.services.google_sports_sync import competition_kgmid

    base = "Недоступно: таблица текущего сезона закрыта на бесплатном тарифе API-Sports"
    if match.sport not in SPORT_CODES:
        return base + "; Google Sports API этот вид спорта не поддерживает."
    comp = db.get(Competition, match.competition_id)
    if comp is None or not competition_kgmid(db, comp):
        return base + "; турнир не сопоставлен с Google Sports (нужна проверка)."
    return base + "; таблица из Google Sports ещё не получена (ожидает квоты SerpApi)."


def google_games(db: Session, match: Match) -> dict[str, tuple[list[Any], list[Any]]]:
    from app.services.google_sports_sync import external_team_games

    return {side: external_team_games(db, match, side) for side in ("home", "away")}


def _google_entry(g: Any, team_kg: str, sport: str) -> dict[str, Any] | None:
    teams = g.data["teams"]
    idx = 0 if teams[0].get("kgmid") == team_kg else 1
    mine, theirs = teams[idx], teams[1 - idx]
    # Порядок «хозяева первыми» подтверждён для футбола; для других видов спорта сторона не утверждается
    where = ("home" if idx == 0 else "away") if sport == "football" else "neutral"
    return {"mine": mine, "theirs": theirs, "where": where}


def merge_recent(ours: list[dict[str, Any]], google_past: list[Any], match: Match, side: str, limit: int = 4) -> list[dict[str, Any]]:
    """Наши матчи приоритетны; матчи Google добавляются, если их нет у нас (по дате и сопернику)."""
    from app.services.google_sports_sync import team_kgmid

    if len(ours) >= limit or not google_past:
        return ours[:max(limit, len(ours))]
    prov = match.payload.get("provider") or {}
    kg = team_kgmid(db_session(match), match.sport, prov.get(f"{side}Id"))
    seen = {(e["date"], e["opponent"].lower()) for e in ours}
    out = list(ours)
    for g in google_past:
        e = _google_entry(g, kg, match.sport)
        if e is None or e["mine"].get("score") is None or e["theirs"].get("score") is None:
            continue
        date = _local_date(g.start_time)
        opp = e["theirs"].get("shortName") or e["theirs"].get("name") or "—"
        if any(d == date for d, _ in seen):
            continue  # в этот день у команды уже есть матч из основного источника
        m, t = e["mine"]["score"], e["theirs"]["score"]
        out.append({"date": date, "opponent": opp, "homeOrAway": e["where"], "score": f"{m}:{t}",
                    "outcome": "W" if m > t else ("L" if m < t else "D"), "tournament": g.data.get("league") or "",
                    "source": "google"})
        if len(out) >= limit:
            break
    return sorted(out, key=lambda e: e["date"], reverse=True)[:limit]


def merge_upcoming(ours: list[dict[str, Any]], ext: dict[str, tuple[list[Any], list[Any]]], match: Match, per_team: int = 2) -> list[dict[str, Any]]:
    from app.services.google_sports_sync import team_kgmid

    out = list(ours)
    prov = match.payload.get("provider") or {}
    for side, name_key in (("home", "participantA"), ("away", "participantB")):
        have = [u for u in out if u["team"] == match.payload[name_key]]
        if len(have) >= per_team:
            continue
        kg = team_kgmid(db_session(match), match.sport, prov.get(f"{side}Id"))
        for g in ext[side][1]:
            date = _local_date(g.start_time)
            if any(u["date"] == date for u in have):
                continue
            e = _google_entry(g, kg, match.sport)
            out.append({"date": date, "team": match.payload[name_key],
                        "opponent": e["theirs"].get("shortName") or e["theirs"].get("name") or "—",
                        "tournament": g.data.get("league") or "", "source": "google",
                        "daysRest": max(0, (_utc(g.start_time) - _utc(match.start_time)).days)})
            have.append(out[-1])
            if len(have) >= per_team:
                break
    return out


def flashscore_blocks(db: Session, match: Match, payload: dict[str, Any]) -> dict[str, Any]:
    """Данные архива Flashscore (только сохранённые, без запросов). Ошибка не ломает карточку."""
    try:
        from app.services.flashscore_sync import apply_card_blocks

        return apply_card_blocks(db, match, payload)
    except Exception:  # noqa: BLE001
        logger.exception("flashscore: не удалось дополнить карточку %s", match.id)
        return payload


def db_session(match: Match) -> Session:
    from sqlalchemy.orm import object_session

    return object_session(match)


def enrich_match(db: Session, match: Match, client: ApiSportsClient | None = None, geo: OpenMeteoClient | None = None,
                 fetch_injuries_now: bool = False) -> None:
    """Обновляет блоки карточки матча. client=None — только локальные данные (0 запросов к API-Sports)."""
    if fetch_injuries_now and client is not None:
        fetch_injuries(db, client, match)
    past_h, fut_h = team_matches(db, match, "home")
    past_a, fut_a = team_matches(db, match, "away")
    h2h = head_to_head(db, client, match)
    payload = dict(match.payload)
    from app.config import get_settings

    use_google = get_settings().serpapi_enabled_for(match.sport)  # футбол: SerpApi отключён
    ext = google_games(db, match) if use_google else {"home": ([], []), "away": ([], [])}
    recent_a = merge_recent(recent_entries(match, past_h, "home"), ext["home"][0], match, "home")
    recent_b = merge_recent(recent_entries(match, past_a, "away"), ext["away"][0], match, "away")
    payload["recentA"], payload["recentB"] = recent_a, recent_b
    used_google = any(e.get("source") == "google" for e in recent_a + recent_b)
    payload["recentSource"] = ("Матчи турниров каталога: API-Sports" + (" и Google Sports (SerpApi)" if used_google else "")
                               if (recent_a or recent_b) else None)
    if h2h is not None:
        payload["headToHead"] = h2h
        payload["headToHeadSource"] = "API-Sports, все турниры, последние встречи"
    upcoming = upcoming_entries(match, fut_h, "home") + upcoming_entries(match, fut_a, "away")
    upcoming = merge_upcoming(upcoming, ext, match)
    payload["upcomingSchedule"] = upcoming
    payload["upcomingSource"] = "Расписание API-Sports" + (" и Google Sports (SerpApi)" if any(u.get("source") == "google" for u in upcoming) else "")
    payload["fatigueAndTravel"] = fatigue(db, geo, match, past_h, past_a)
    table = google_standings(db, match) if use_google else None
    if table:
        payload["standings"], payload["standingsSource"] = table
    else:
        payload["standings"] = []
        payload["standingsSource"] = standings_unavailable_reason(db, match)
    payload["competitionLeaders"] = google_leaders(db, match) if use_google else None
    payload["oddsHistory"] = odds_history(db, match)
    payload = flashscore_blocks(db, match, payload)
    match.payload = payload
    match.payload = {**payload, "limitations": completeness(match)}
    db.commit()


def enrich_upcoming(db: Session, clients: dict[str, ApiSportsClient], geo: OpenMeteoClient | None, now: datetime | None = None,
                    horizon: timedelta = timedelta(days=2)) -> int:
    """События экспрессов — с запросами (травмы раз в 6 ч, очные встречи раз в 7 дн.),
    остальные ближайшие матчи — только из своих данных."""
    now = now or utcnow()
    legs = express_match_ids(db)
    done = 0
    for m in db.scalars(select(Match).where(Match.is_demo.is_(False), Match.status == "upcoming")):
        if m.sport == "tennis":
            continue  # теннис обогащается отдельным сервисом tennis_sync
        if not (now <= _utc(m.start_time) <= now + horizon):
            continue
        in_express = m.id in legs
        client = clients.get(m.sport) if in_express else None
        inj = (m.payload.get("injuries") or {}).get("fetchedAt")
        stale = inj is None or now - datetime.fromisoformat(inj.replace("Z", "+00:00")) > INJURIES_TTL
        enrich_match(db, m, client, geo, fetch_injuries_now=in_express and stale)
        done += 1
    return done
