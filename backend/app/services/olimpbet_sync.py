"""Olimpbet: привязка матчей Olimpbet к карточкам SPORTIQ и коэффициенты (дополнительный поставщик котировок).

Привязка — по виду спорта, времени начала (±3 ч) и названиям обеих команд (у Olimpbet и Flashscore — по-русски).
Коэффициенты матча (~1 МБ) запрашиваются только для матчей ближайших OLIMPBET_ODDS_WINDOW_HOURS: вместе с
коэффициентами Flashscore (перед сборкой, повторная проверка, «Обновить», лестница обновлений).
Котировки Olimpbet объединяются с котировками основного источника (`odds.latest_quotes`), а не заменяют их.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, ProviderMatchLink, SyncRun, utcnow
from app.providers.olimpbet import (
    PROVIDER,
    SPORT_IDS,
    OlimpbetBlocked,
    OlimpbetBudgetExhausted,
    OlimpbetClient,
    competitor_names,
    parse_event,
)
from app.services.entity_matching import names_compatible
from app.services.odds import record_presence, store_odds

log = logging.getLogger(__name__)
SPORTS = ("football", "hockey", "basketball", "volleyball")
TIME_TOLERANCE = timedelta(hours=3)
LINK_AHEAD = timedelta(hours=48)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def requests_today(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.coalesce(func.sum(SyncRun.requests_made), 0)).where(
        SyncRun.provider == PROVIDER, SyncRun.started_at >= start)) or 0)


def make_client(db: Session, settings: Settings, max_requests: int, **kw: Any) -> OlimpbetClient | None:
    if not settings.olimpbet_enabled:
        return None
    left = settings.olimpbet_daily_request_limit - requests_today(db)
    if left <= 0:
        return None
    return OlimpbetClient(interval_sec=settings.olimpbet_request_interval_sec, max_requests=min(max_requests, left), **kw)


def orientation(match: Match, name1: str | None, name2: str | None) -> bool | None:
    """False — порядок совпадает (1 — хозяева), True — наоборот, None — команды не совпали."""
    a, b = match.payload.get("participantA"), match.payload.get("participantB")
    names_a = [a, match.payload.get("participantAEn")]
    names_b = [b, match.payload.get("participantBEn")]

    def ok(x: str | None, names: list[str | None]) -> bool:
        return any(names_compatible(x, n) for n in names if n)

    if ok(name1, names_a) and ok(name2, names_b):
        return False
    if ok(name1, names_b) and ok(name2, names_a):
        return True
    return None


def find_match(db: Session, sport: str, start: datetime, name1: str | None, name2: str | None) -> tuple[Match, bool] | None:
    cands = db.scalars(select(Match).where(Match.sport == sport, Match.is_demo.is_(False),
                                           Match.start_time >= start - TIME_TOLERANCE,
                                           Match.start_time <= start + TIME_TOLERANCE))
    best: tuple[float, Match, bool] | None = None
    for m in cands:
        swapped = orientation(m, name1, name2)
        if swapped is None:
            continue
        gap = abs((_utc(m.start_time) - start).total_seconds())
        if best is None or gap < best[0]:
            best = (gap, m, swapped)
    return (best[1], best[2]) if best else None


def link_events(db: Session, settings: Settings, now: datetime | None = None,
                client: OlimpbetClient | None = None) -> SyncRun:
    """Список матчей Olimpbet по видам спорта на 48 ч вперёд → ссылки provider_match_links (1 запрос на вид)."""
    now = now or utcnow()
    run = SyncRun(provider=PROVIDER, sport="all", kind="olimpbet_link", params={}, requests_made=0)
    db.add(run)
    db.commit()
    own = client is None
    client = client or make_client(db, settings, max_requests=len(SPORTS))
    counts = {"events": 0, "linked": 0, "new": 0, "unmatched": 0}
    unmatched: list[str] = []
    if client is None:
        run.status, run.error, run.finished_at = "skipped", "Olimpbet выключен или исчерпан суточный лимит", utcnow()
        db.commit()
        return run
    try:
        for sport in SPORTS:
            items = client.events(sport, now, now + LINK_AHEAD)
            for ev in items:
                n1, n2 = competitor_names(ev)
                start = datetime.fromisoformat(ev["eventDate"].replace("Z", "+00:00")) if ev.get("eventDate") else None
                if not n1 or not n2 or start is None:
                    continue
                counts["events"] += 1
                found = find_match(db, sport, start, n1, n2)
                if found is None:
                    counts["unmatched"] += 1
                    if len(unmatched) < 30:
                        unmatched.append(f"{sport}: {n1} — {n2}")
                    continue
                match, _ = found
                ext = str(ev["id"])
                link = db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER,
                                                                 ProviderMatchLink.sport == sport,
                                                                 ProviderMatchLink.external_id == ext))
                if link is None:
                    db.query(ProviderMatchLink).filter(ProviderMatchLink.provider == PROVIDER,
                                                       ProviderMatchLink.match_id == match.id).delete()
                    db.add(ProviderMatchLink(provider=PROVIDER, sport=sport, external_id=ext, match_id=match.id,
                                             source_updated_at=now))
                    counts["new"] += 1
                else:
                    link.match_id, link.source_updated_at = match.id, now
                counts["linked"] += 1
            db.flush()
        run.status = "ok"
    except OlimpbetBlocked as exc:
        run.status, run.error = "error", str(exc)
    except (OlimpbetBudgetExhausted, Exception) as exc:  # noqa: BLE001 — сеть/формат: фиксируем, не роняем worker
        log.warning("Olimpbet link: %s", exc)
        run.status, run.error = "error", str(exc)[:500]
    finally:
        run.requests_made = client.requests
        if own:
            client.close()
    run.items_received, run.items_saved = counts["events"], counts["linked"]
    run.details = {"counts": counts, "unmatched": unmatched}
    run.finished_at = utcnow()
    db.commit()
    return run


def link_for(db: Session, match_id: str) -> ProviderMatchLink | None:
    return db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER,
                                                     ProviderMatchLink.match_id == match_id))


def refresh_match_odds(db: Session, settings: Settings, match_id: str, now: datetime | None = None,
                       client: OlimpbetClient | None = None, force: bool = False) -> SyncRun | None:
    """Коэффициенты Olimpbet одного матча (1 запрос). None — нет ссылки, вне окна или Olimpbet выключен."""
    now = now or utcnow()
    match = db.get(Match, match_id)
    link = link_for(db, match_id) if match else None
    if match is None or link is None or match.sport not in SPORT_IDS:
        return None
    start = _utc(match.start_time)
    if not force and (start is None or start < now or start - now > timedelta(hours=settings.olimpbet_odds_window_hours)):
        return None
    own = client is None
    client = client or make_client(db, settings, max_requests=1)
    if client is None:
        return None
    run = SyncRun(provider=PROVIDER, sport=match.sport, kind="odds", params={"matchId": match_id, "eventId": link.external_id})
    db.add(run)
    before = client.requests
    try:
        ev = client.event(link.external_id)
        odds = []
        if ev is not None:
            n1, n2 = competitor_names(ev)
            swapped = orientation(match, n1, n2)
            if swapped is None:  # ссылка устарела (другой матч) — котировки не берём
                run.status, run.error = "error", f"Команды не совпали: {n1} — {n2}"
            else:
                odds = parse_event(ev, match.sport, swapped)
        if run.status != "error":
            fetched = utcnow()
            run.items_received = len(odds)
            run.items_saved = store_odds(db, match_id, odds, fetched, provider=PROVIDER)
            run.status = "ok"
            record_presence(run, odds)
            run.details = {**(run.details or {}), "empty": not odds, "removed": ev is None}
    except OlimpbetBlocked as exc:
        run.status, run.error = "error", str(exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("Olimpbet odds %s: %s", match_id, exc)
        run.status, run.error = "error", str(exc)[:500]
    finally:
        run.requests_made = client.requests - before
        if own:
            client.close()
    run.finished_at = utcnow()
    db.commit()
    return run
