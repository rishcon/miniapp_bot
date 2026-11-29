"""Погода для матчей (раздел 5 ТЗ): только футбол и теннис, на место и время начала.

Город — из данных стадиона API-Sports, страна — из каталога турниров (для
международных турниров страна не задаётся, и это отражается в источнике).
Открыт стадион/корт или закрыт — источник не сообщает, это указывается явно.
Прогноз обновляется не чаще refresh_after; перед повторной проверкой — чаще.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competition, ExpressReport, GeoCache, Match, WeatherSnapshot, utcnow
from app.providers.base import ProviderError
from app.providers.open_meteo import HourForecast, OpenMeteoClient

logger = logging.getLogger("sportiq.weather")

WEATHER_SPORTS = {"football", "tennis"}
HORIZON = timedelta(days=3)  # дальше прогноз малополезен


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _country_filter(code: str | None) -> str | None:
    """'gb-eng' → 'GB'; континенты и мир ('eu', None) — без фильтра."""
    if not code or code in ("eu",):
        return None
    return code.split("-")[0].upper()


def locate(db: Session, client: OpenMeteoClient, city: str, country: str | None) -> GeoCache:
    key = f"{city.strip().lower()}|{country or ''}"
    cached = db.scalar(select(GeoCache).where(GeoCache.query_key == key))
    if cached is not None:
        return cached
    loc = client.geocode(city, country)
    row = GeoCache(query_key=key, found=loc is not None, name=loc.name if loc else None,
                   country_code=loc.country_code if loc else None,
                   latitude=loc.latitude if loc else None, longitude=loc.longitude if loc else None)
    db.add(row)
    db.commit()
    return row


def weather_block(f: HourForecast, place: str, fetched_at: datetime, country_known: bool, tz: str) -> dict[str, Any]:
    local = f.time.astimezone(ZoneInfo(tz)).strftime("%d.%m %H:%M")
    got = fetched_at.astimezone(ZoneInfo(tz)).strftime("%d.%m %H:%M")
    note = "" if country_known else " Место определено только по названию города."
    return {
        "applicable": True,
        "temperatureC": None if f.temperature_c is None else round(float(f.temperature_c)),
        "condition": f.condition or "нет данных",
        "windSpeedMs": None if f.wind_ms is None else round(float(f.wind_ms), 1),
        "humidityPct": f.humidity_pct,
        "precipitationPct": f.precipitation_probability,
        "source": f"Open-Meteo, {place}: прогноз на {local} (Алматы), получен {got}. "
                  f"Открыт ли стадион, источник не сообщает.{note}",
        "fetchedAt": fetched_at.isoformat(timespec="seconds"),
    }


def _unavailable(reason: str) -> dict[str, Any]:
    return {"applicable": False, "noteIfNotApplicable": f"Данные недоступны: {reason}"}


def update_match_weather(db: Session, client: OpenMeteoClient, match: Match, tz: str = "Asia/Almaty") -> WeatherSnapshot | None:
    payload = dict(match.payload)
    if match.sport == "tennis" and payload.get("isIndoor"):
        surf = payload.get("surfaceLabel") or payload.get("surface") or "крытый корт"
        payload["weather"] = {
            "applicable": False,
            "noteIfNotApplicable": f"Крытый корт ({surf}) — погодные условия не влияют.",
            "surfaceCondition": surf,
        }
        match.payload = payload
        db.commit()
        return None
    city = (payload.get("city") or "").strip()
    if not city:
        payload["weather"] = _unavailable("у источника нет города проведения матча.")
        if payload.get("surfaceLabel"):
            payload["weather"]["surfaceCondition"] = payload["surfaceLabel"]
        match.payload = payload
        db.commit()
        return None
    comp = db.get(Competition, match.competition_id)
    country = _country_filter(comp.country_code if comp else None)
    try:
        place = locate(db, client, city, country)
        if not place.found:
            payload["weather"] = _unavailable(f"город «{city}» не найден геокодером.")
            match.payload = payload
            db.commit()
            return None
        forecast = client.forecast_at(float(place.latitude), float(place.longitude), _utc(match.start_time))
    except ProviderError as exc:
        logger.warning("Погода %s: %s", match.id, exc)
        return None  # прежний блок погоды не трогаем
    if forecast is None:
        payload["weather"] = _unavailable("прогноз на время матча ещё не опубликован.")
        match.payload = payload
        db.commit()
        return None
    fetched = utcnow()
    snap = WeatherSnapshot(
        match_id=match.id, source="open-meteo", location_name=place.name or city,
        latitude=place.latitude, longitude=place.longitude, forecast_for=forecast.time,
        temperature_c=forecast.temperature_c, precipitation_probability=forecast.precipitation_probability,
        precipitation_mm=forecast.precipitation_mm, wind_ms=forecast.wind_ms, humidity_pct=forecast.humidity_pct,
        weather_code=forecast.weather_code, fetched_at=fetched,
    )
    db.add(snap)
    block = weather_block(forecast, place.name or city, fetched, country is not None, tz)
    if match.sport == "tennis" and payload.get("surfaceLabel"):
        block["surfaceCondition"] = payload["surfaceLabel"]
    payload["weather"] = block
    match.payload = payload
    db.commit()
    return snap


def _last_snapshot(db: Session, match_id: str) -> WeatherSnapshot | None:
    return db.scalar(select(WeatherSnapshot).where(WeatherSnapshot.match_id == match_id).order_by(WeatherSnapshot.id.desc()).limit(1))


def express_match_ids(db: Session) -> set[str]:
    ids: set[str] = set()
    for report in db.scalars(select(ExpressReport).where(ExpressReport.is_demo.is_(False))):
        if report.versions:
            ids.update(leg["matchId"] for leg in report.versions[-1].payload["legs"])
    return ids


def refresh_weather(db: Session, client: OpenMeteoClient, now: datetime | None = None, limit: int = 80) -> int:
    """События экспрессов — каждый час (за 3 часа до начала), остальные матчи — раз в 6 часов."""
    now = now or utcnow()
    in_express = express_match_ids(db)
    matches = [
        m for m in db.scalars(select(Match).where(Match.is_demo.is_(False), Match.status == "upcoming",
                                                 Match.sport.in_(WEATHER_SPORTS)))
        if now <= _utc(m.start_time) <= now + HORIZON
    ]
    matches.sort(key=lambda m: (m.id not in in_express, m.start_time))
    updated = 0
    for m in matches[:limit]:
        last = _last_snapshot(db, m.id)
        soon = _utc(m.start_time) - now <= timedelta(hours=3)
        max_age = timedelta(hours=1) if (m.id in in_express and soon) else timedelta(hours=6)
        if last is not None and now - _utc(last.fetched_at) < max_age:
            continue
        if update_match_weather(db, client, m) is not None:
            updated += 1
    return updated
