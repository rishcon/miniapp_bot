"""Winline.kz: привязка матчей к карточкам SPORTIQ и коэффициенты (дополнительный поставщик котировок).

Заменяет Winline.ru из Flashscore: котировки Winline.ru там приходят с active=false и фактически заморожены
(04.12.2026: у 99% матчей ближайших 48 ч не менялись больше суток, у 1xBet медиана — 12 ч), а заказчик ставит
в Winline.kz — общий кэф расходился (3.10 у нас против ~2.7 у заказчика).

• Привязка — раз в WINLINE_LINK_INTERVAL_MIN: список линии по виду спорта (1 запрос на вид), те же правила
  сопоставления, что у Olimpbet (время и обе команды; второй проход — то же время и одна команда точно).
• Коэффициенты — раз в WINLINE_ODDS_INTERVAL_MIN одним запросом для всех привязанных матчей ближайших
  WINLINE_ODDS_WINDOW_HOURS, и отдельно для матча при обновлении коэффициентов Flashscore (сборка, повторная
  проверка, «Обновить»). Матча нет в ответе — котировки сняты.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, ProviderMatchLink, SyncRun, utcnow
from app.providers.winline import (
    PROVIDER,
    SPORT_IDS,
    WinlineBlocked,
    WinlineBudgetExhausted,
    WinlineClient,
    competitor_names,
    is_prematch,
    parse_event,
    start_time,
)
from app.services.odds import record_presence, store_odds
from app.services.olimpbet_sync import find_match, loose_orientation, orientation

log = logging.getLogger(__name__)
SPORTS = ("football", "hockey", "basketball", "volleyball")
LINK_AHEAD = timedelta(hours=72)
ODDS_THROTTLE = timedelta(minutes=1)  # один матч — не чаще раза в минуту


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def requests_today(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.coalesce(func.sum(SyncRun.requests_made), 0)).where(
        SyncRun.provider == PROVIDER, SyncRun.started_at >= start)) or 0)


def make_client(db: Session, settings: Settings, max_requests: int, **kw: Any) -> WinlineClient | None:
    if not settings.winline_enabled:
        return None
    left = settings.winline_daily_request_limit - requests_today(db)
    if left <= 0:
        return None
    return WinlineClient(interval_sec=settings.winline_request_interval_sec, max_requests=min(max_requests, left), **kw)


def link_for(db: Session, match_id: str) -> ProviderMatchLink | None:
    return db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER,
                                                     ProviderMatchLink.match_id == match_id))


def _upsert_link(db: Session, sport: str, ext: str, match_id: str, now: datetime, counts: dict[str, int]) -> None:
    link = db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER,
                                                     ProviderMatchLink.sport == sport, ProviderMatchLink.external_id == ext))
    if link is None:
        db.query(ProviderMatchLink).filter(ProviderMatchLink.provider == PROVIDER,
                                           ProviderMatchLink.match_id == match_id).delete()
        db.add(ProviderMatchLink(provider=PROVIDER, sport=sport, external_id=ext, match_id=match_id, source_updated_at=now))
        counts["new"] += 1
    else:
        link.match_id, link.source_updated_at = match_id, now
    counts["linked"] += 1


def link_events(db: Session, settings: Settings, now: datetime | None = None,
                client: WinlineClient | None = None) -> SyncRun:
    """Список линии Winline по видам спорта → provider_match_links (1 запрос на вид спорта)."""
    now = now or utcnow()
    run = SyncRun(provider=PROVIDER, sport="all", kind="winline_link", params={}, requests_made=0)
    db.add(run)
    db.commit()
    own = client is None
    client = client or make_client(db, settings, max_requests=len(SPORTS))
    counts = {"events": 0, "linked": 0, "new": 0, "unmatched": 0}
    unmatched: list[str] = []
    if client is None:
        run.status, run.error, run.finished_at = "skipped", "Winline выключен или исчерпан суточный лимит", utcnow()
        db.commit()
        return run
    try:
        for sport in SPORTS:
            items = []
            for ev in client.sport_events(sport):
                start = start_time(ev)
                n1, n2 = competitor_names(ev)
                if is_prematch(ev) and n1 and n2 and start is not None and now <= start <= now + LINK_AHEAD:
                    items.append((ev, n1, n2, start))
            counts["events"] += len(items)
            taken: set[str] = set()
            pending = items
            for loose in (False, True):  # сначала обе команды, затем «то же время + одна точно/обе похоже»
                rest, pending = pending, []
                for ev, n1, n2, start in rest:
                    found = find_match(db, sport, start, n1, n2, loose=loose, taken=taken)
                    if found is None:
                        pending.append((ev, n1, n2, start))
                        continue
                    taken.add(found[0].id)
                    _upsert_link(db, sport, str(ev["id"]), found[0].id, now, counts)
            for _ev, n1, n2, _s in pending:
                counts["unmatched"] += 1
                if len(unmatched) < 30:
                    unmatched.append(f"{sport}: {n1} — {n2}")
            db.flush()
        run.status = "ok"
    except WinlineBlocked as exc:
        run.status, run.error = "error", str(exc)
    except Exception as exc:  # noqa: BLE001 — сеть/формат: фиксируем, не роняем worker
        log.warning("Winline link: %s", exc)
        run.status, run.error = "error", str(exc)[:500]
    finally:
        run.requests_made = client.requests
        if own:
            client.close()
    run.items_received, run.items_saved = counts["events"], counts["linked"]
    run.details = {"counts": counts, "unmatched": unmatched}
    run.finished_at = utcnow()
    _source_status(db, run)
    db.commit()
    return run


def _source_status(db: Session, run: SyncRun) -> None:
    """Строка «Winline» в разделе «Обновление данных»."""
    from app.models import DataSource

    src = db.get(DataSource, PROVIDER) or DataSource(id=PROVIDER, name="Winline", scope="", status="offline")
    db.add(src)
    src.status = "online" if run.status == "ok" else "degraded"
    src.scope = ("Коэффициенты Winline.kz: исход, тотал, фора — футбол, хоккей, баскетбол, волейбол; матчи ближайших "
                 f"72 ч, привязано {(run.details or {}).get('counts', {}).get('linked', 0)}")
    if run.status == "ok":
        src.last_sync = run.finished_at


def _sides(match: Match, ev: dict[str, Any]) -> bool | None:
    n1, n2 = competitor_names(ev)
    swapped = orientation(match, n1, n2)
    return loose_orientation(match, n1, n2) if swapped is None else swapped


def _store(db: Session, match: Match, ev: dict[str, Any] | None, link: ProviderMatchLink, now: datetime) -> str:
    """Записывает котировки одного матча (ev=None — матча нет в линии). Возвращает статус для счётчиков."""
    swapped = _sides(match, ev) if ev is not None else False
    if swapped is None:  # ссылка устарела (другой матч) — котировки не берём
        return "mismatch"
    odds = parse_event(ev, match.sport, swapped) if ev is not None else []
    saved = store_odds(db, match.id, odds, now, provider=PROVIDER)
    prev = db.scalar(select(SyncRun).where(SyncRun.provider == PROVIDER, SyncRun.kind == "odds", SyncRun.status == "ok",
                                           SyncRun.params["matchId"].as_string() == match.id)
                     .order_by(SyncRun.id.desc()).limit(1))
    probe = SyncRun()
    record_presence(probe, odds)
    if prev is not None and not saved and (prev.details or {}).get("present") == probe.details["present"]:
        prev.finished_at = now  # ничего не изменилось — только время проверки (без новой записи на каждый цикл)
        return "same"
    if prev is None and not odds:
        return "empty"
    run = SyncRun(provider=PROVIDER, sport=match.sport, kind="odds", status="ok", requests_made=0,
                  params={"matchId": match.id, "eventId": link.external_id}, started_at=now, finished_at=now,
                  items_received=len(odds), items_saved=saved)
    run.details = {**probe.details, "empty": not odds, "removed": ev is None}
    db.add(run)
    return "updated"


def refresh_odds(db: Session, settings: Settings, match_ids: list[str] | None = None, now: datetime | None = None,
                 client: WinlineClient | None = None, force: bool = False) -> SyncRun | None:
    """Коэффициенты привязанных матчей одним запросом. match_ids=None — все предстоящие в окне.
    None — нечего обновлять или Winline выключен."""
    now = now or utcnow()
    window = timedelta(hours=settings.winline_odds_window_hours)
    q = select(ProviderMatchLink, Match).join(Match, Match.id == ProviderMatchLink.match_id).where(
        ProviderMatchLink.provider == PROVIDER)
    if match_ids is not None:
        q = q.where(Match.id.in_(match_ids))
    pairs = []
    for link, match in db.execute(q):
        start = _utc(match.start_time)
        if match.sport not in SPORT_IDS or start is None:
            continue
        if not force and (start < now or start - now > window):
            continue
        pairs.append((link, match))
    if match_ids is not None and not force:  # «Обновить» по одному матчу — не чаще раза в минуту
        recent = {r for r in db.scalars(select(SyncRun.params["matchId"].as_string()).where(
            SyncRun.provider == PROVIDER, SyncRun.kind == "odds", SyncRun.finished_at >= now - ODDS_THROTTLE))}
        pairs = [(lk, m) for lk, m in pairs if m.id not in recent]
    if not pairs:
        return None
    own = client is None
    client = client or make_client(db, settings, max_requests=1)
    if client is None:
        return None
    run = SyncRun(provider=PROVIDER, sport="all", kind="winline_odds", params={"matches": len(pairs)})
    db.add(run)
    counts = {"updated": 0, "same": 0, "removed": 0, "mismatch": 0, "empty": 0}
    before = client.requests
    try:
        events = {str(ev.get("id")): ev for ev in client.events([lk.external_id for lk, _ in pairs])}
        fetched = max(now, utcnow())
        for link, match in pairs:
            ev = events.get(str(link.external_id))
            if ev is not None and not is_prematch(ev):
                ev = None  # начался — предматчевых котировок нет
            status = _store(db, match, ev, link, fetched)
            counts[status] += 1
            if ev is None:
                counts["removed"] += 1
        run.status = "ok"
    except WinlineBlocked as exc:
        run.status, run.error = "error", str(exc)
    except (WinlineBudgetExhausted, Exception) as exc:  # noqa: BLE001
        log.warning("Winline odds: %s", exc)
        run.status, run.error = "error", str(exc)[:500]
    finally:
        run.requests_made = client.requests - before
        if own:
            client.close()
    run.details = {"counts": counts}
    run.items_saved = counts["updated"]
    run.finished_at = utcnow()
    db.commit()
    return run


def refresh_match_odds(db: Session, settings: Settings, match_id: str, now: datetime | None = None,
                       force: bool = False) -> SyncRun | None:
    """Коэффициенты Winline одного матча (вместе с коэффициентами Flashscore)."""
    return refresh_odds(db, settings, [match_id], now=now, force=force)
