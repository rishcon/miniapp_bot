"""Отдых и перелёты команд перед матчем.

Домашний город команды — из `team_places` (ИИ находит один раз, город проверяется геокодингом). Где команда играла
прошлый матч: дома — свой город, в гостях — город соперника. Где играет сейчас: город хозяев. Расстояние —
по координатам (формула гаверсинуса), а не со слов ИИ. Нет города — расстояния нет, остаются дни отдыха.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import SyncRun, TeamPlace, utcnow

RETRY_NOT_FOUND = timedelta(days=14)
MAX_TEAMS_PER_CALL = 24


def norm(name: str | None) -> str:
    return re.sub(r"[\s.\-«»\"']+", " ", (name or "").lower().replace("ё", "е")).strip()


def _base(team: str) -> str:
    """Название из ответа ИИ без пояснений: «Тоттенхэм (football, …)» / «Тоттенхэм — football» → «тоттенхэм»."""
    return norm(re.sub(r"\s*\(.*$", "", team.split(" — ")[0]))


def place(db: Session, sport: str, name: str | None) -> TeamPlace | None:
    if not name:
        return None
    row = db.scalar(select(TeamPlace).where(TeamPlace.sport == sport, TeamPlace.name_key == norm(name)))
    return row if row is not None and row.status == "ok" and row.latitude is not None else None


def km(a: TeamPlace, b: TeamPlace) -> int:
    lat1, lon1, lat2, lon2 = map(math.radians, (float(a.latitude), float(a.longitude), float(b.latitude), float(b.longitude)))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(h)))


def needed_teams(db: Session, legs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Команды, чьи города нужны для событий: обе команды матча и соперники их прошлых матчей."""
    from app.models import Match

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for leg in legs:
        m = db.get(Match, leg.get("matchId")) if leg.get("matchId") else None
        if m is None or m.sport == "tennis":
            continue
        card = m.payload or {}
        country = leg.get("country") or card.get("country")
        for name in (card.get("participantA"), card.get("participantB")):
            if name:
                out.setdefault((m.sport, norm(name)), {"name": name, "sport": m.sport, "country": country})
        for key in ("recentA", "recentB"):
            last = (card.get(key) or [None])[0]
            if last and last.get("homeOrAway") == "away" and last.get("opponent"):
                out.setdefault((m.sport, norm(last["opponent"])), {"name": last["opponent"], "sport": m.sport})
    return list(out.values())


def ensure_places(db: Session, settings: Settings, teams: list[dict[str, Any]], *, ai_client: Any = None,
                  geo_client: Any = None, now: datetime | None = None) -> int:
    """Найти недостающие домашние города (один запрос ИИ на пачку) и проверить их геокодингом. Возвращает
    число новых найденных городов. Без ключа ИИ или при исчерпанном суточном лимите — ничего не делает."""
    from app.ai.explainer import calls_today
    from app.ai.team_places import find_home_cities

    now = now or utcnow()
    missing = []
    for t in teams:
        row = db.scalar(select(TeamPlace).where(TeamPlace.sport == t["sport"], TeamPlace.name_key == norm(t["name"])))
        if row is None:
            missing.append(t)
            continue
        created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=now.tzinfo)
        if row.status != "ok" and now - created > RETRY_NOT_FOUND:
            missing.append(t)
    if not missing or (not settings.openai_api_key and ai_client is None):
        return 0
    if calls_today(db) >= settings.ai_daily_call_limit:
        return 0
    missing = missing[:MAX_TEAMS_PER_CALL]
    run = SyncRun(provider="openai", sport="all", kind="team_places", params={"teams": len(missing)})
    db.add(run)
    db.commit()
    answers = find_home_cities(settings, missing, client=ai_client)
    found = 0
    # сопоставление по номеру из запроса; запасной путь — по названию без пояснений в скобках
    by_index = {a.index: a for a in answers or [] if a.index}
    if not by_index and answers and len(answers) == len(missing):  # номера не вернул — по порядку ответа
        by_index = dict(enumerate(answers, start=1))
    by_key = {_base(a.team): a for a in answers or []}
    own_geo = geo_client is None
    if own_geo:
        from app.providers.open_meteo import OpenMeteoClient

        geo_client = OpenMeteoClient()
    try:
        from app.services.weather import locate

        for i, t in enumerate(missing, start=1):
            key = norm(t["name"])
            row = db.scalar(select(TeamPlace).where(TeamPlace.sport == t["sport"], TeamPlace.name_key == key))
            if row is None:
                row = TeamPlace(sport=t["sport"], name_key=key, name=t["name"])
                db.add(row)
            row.created_at, row.source = now, "openai"
            a = by_index.get(i)
            if a is None or _base(a.team)[:4] != key[:4]:  # номер не тот — ищем по названию
                a = by_key.get(key)
            loc = None
            for name in ([a.city_ru, a.city] if a else []):  # по-русски точнее для городов СНГ
                if name and name.strip():
                    loc = locate(db, geo_client, name, a.country_code.upper()[:2])
                    if loc.found and loc.latitude is not None:
                        break
            if a is not None and loc is not None and loc.found and loc.latitude is not None:
                row.city, row.country_code = loc.name or a.city, (loc.country_code or a.country_code).upper()
                row.latitude, row.longitude, row.status = loc.latitude, loc.longitude, "ok"
                found += 1
            else:  # ИИ не знает или город не найден на карте — не принимаем
                row.city, row.status = (a.city if a else None), "not_found"
        run.status = "ok" if answers is not None else "error"
    finally:
        run.finished_at, run.items_saved = utcnow(), found
        db.commit()
        if own_geo:
            geo_client.close()
    return found


def _d(iso: str) -> date:
    return date.fromisoformat(str(iso)[:10])


def schedule(db: Session, card: dict[str, Any], sport: str, start: datetime) -> dict[str, dict[str, Any]]:
    """По каждой стороне: дни отдыха, матчей за 7 дней, где играли прошлый матч и сколько км до этого."""
    a, b = card.get("participantA"), card.get("participantB")
    venue = place(db, sport, a)  # матч в городе хозяев
    out: dict[str, dict[str, Any]] = {}
    for side, team, key in (("home", a, "recentA"), ("away", b, "recentB")):
        recent = [x for x in card.get(key) or [] if x.get("date")]
        if not recent:
            continue
        last = recent[0]
        days = (start.date() - _d(last["date"])).days
        if days < 0 or days > 60:
            continue
        week = sum(1 for x in recent if 0 < (start.date() - _d(x["date"])).days <= 7)
        info: dict[str, Any] = {"team": team, "restDays": days, "games7d": week, "lastAway": last.get("homeOrAway") == "away",
                                "lastOpponent": last.get("opponent")}
        prev = place(db, sport, team) if last.get("homeOrAway") == "home" else place(db, sport, last.get("opponent"))
        if prev is not None and venue is not None:
            info["fromCity"], info["toCity"], info["km"] = prev.city, venue.city, km(prev, venue)
        out[side] = info
    return out


def ensure_places_isolated(settings: Settings, teams: list[dict[str, Any]], **kw: Any) -> int:
    """То же в отдельной сессии БД: сбой поиска городов не затрагивает транзакцию сборки экспресса."""
    import logging

    from app.db import SessionLocal

    if not teams:
        return 0
    try:
        with SessionLocal() as own:
            return ensure_places(own, settings, teams, **kw)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Города команд: ошибка поиска")
        return 0
