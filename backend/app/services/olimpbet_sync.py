"""Olimpbet: привязка матчей Olimpbet к карточкам SPORTIQ и коэффициенты (дополнительный поставщик котировок).

Привязка — по виду спорта, времени начала (±3 ч) и названиям обеих команд (у Olimpbet и Flashscore — по-русски).
Коэффициенты матча (~1 МБ) запрашиваются только для матчей ближайших OLIMPBET_ODDS_WINDOW_HOURS: вместе с
коэффициентами Flashscore (перед сборкой, повторная проверка, «Обновить», лестница обновлений).
Котировки Olimpbet объединяются с котировками основного источника (`odds.latest_quotes`), а не заменяют их.
"""

from __future__ import annotations

import logging
import re

import httpx
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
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
LOOSE_TIME = timedelta(minutes=15)  # второй проход: одна команда точно или обе похоже + то же время
_WOMEN = re.compile(r"\((ж|жен|w)\)|\bwomen\b|\bжен\b", re.I)
_LAT = [("sch", "ш"), ("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("kh", "х"), ("ts", "ц"), ("yu", "ю"), ("ya", "я"), ("j", "дж"),
        ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"),
        ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"),
        ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"), ("y", "и"), ("z", "з")]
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


def is_women(name: str | None) -> bool:
    return bool(name and _WOMEN.search(name))


def _norm_tokens(name: str | None) -> list[str]:
    s = _WOMEN.sub(" ", (name or "").lower()).replace("ё", "е")
    for lat, cyr in _LAT:
        s = s.replace(lat, cyr)
    return [w for w in re.split(r"[^0-9а-я]+", s) if len(w) >= 3]


def same_name(a: str | None, b: str | None) -> bool:
    """Точное совпадение с учётом латиницы: «KNRC» = «КНРК (жен)»."""
    if names_compatible(a, b):
        return True
    ta, tb = set(_norm_tokens(a)), set(_norm_tokens(b))
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def similar(a: str | None, b: str | None) -> bool:
    """Похожие написания: «Экзачибаси» ~ «Экзаджибаши», «ChKS Chelm» ~ «ХКС Хелм», «Гранд-Рэпидс» ~ «Гранд-Рапидс»."""
    if names_compatible(a, b):
        return True
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    return any(SequenceMatcher(None, x, y).ratio() >= 0.75 for x in ta for y in tb if min(len(x), len(y)) >= 4)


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


def loose_orientation(match: Match, name1: str | None, name2: str | None) -> bool | None:
    """Второй проход: пол совпадает; одна команда — точно, или обе — похоже."""
    a, b = match.payload.get("participantA"), match.payload.get("participantB")
    for swapped, (x, y) in ((False, (a, b)), (True, (b, a))):
        if is_women(name1) != is_women(x) or is_women(name2) != is_women(y):
            continue
        strict = same_name(name1, x) or same_name(name2, y)
        if strict or (similar(name1, x) and similar(name2, y)):
            return swapped
    return None


def find_match(db: Session, sport: str, start: datetime, name1: str | None, name2: str | None,
               loose: bool = False, taken: set[str] | None = None) -> tuple[Match, bool] | None:
    tol = LOOSE_TIME if loose else TIME_TOLERANCE
    cands = db.scalars(select(Match).where(Match.sport == sport, Match.is_demo.is_(False),
                                           Match.start_time >= start - tol, Match.start_time <= start + tol))
    found: list[tuple[float, Match, bool]] = []
    for m in cands:
        if taken and m.id in taken:
            continue
        swapped = loose_orientation(m, name1, name2) if loose else orientation(m, name1, name2)
        if swapped is not None:
            found.append((abs((_utc(m.start_time) - start).total_seconds()), m, swapped))
    if not found or (loose and len(found) > 1):  # во втором проходе — только единственный кандидат
        return None
    found.sort(key=lambda x: x[0])
    return found[0][1], found[0][2]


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
            items = []
            for ev in client.events(sport, now, now + LINK_AHEAD):
                n1, n2 = competitor_names(ev)
                start = datetime.fromisoformat(ev["eventDate"].replace("Z", "+00:00")) if ev.get("eventDate") else None
                if n1 and n2 and start is not None:
                    items.append((ev, n1, n2, start))
            counts["events"] += len(items)
            taken: set[str] = set()
            pending, pending_prev = [], items
            for loose in (False, True):  # сначала обе команды, затем «то же время + одна точно/обе похоже»
                pending, rest = [], pending_prev
                for ev, n1, n2, start in rest:
                    found = find_match(db, sport, start, n1, n2, loose=loose, taken=taken)
                    if found is None:
                        pending.append((ev, n1, n2, start))
                        continue
                    match, _ = found
                    taken.add(match.id)
                    _upsert_link(db, sport, str(ev["id"]), match.id, now, counts)
                pending_prev = pending
            for _ev, n1, n2, _s in pending:
                counts["unmatched"] += 1
                if len(unmatched) < 30:
                    unmatched.append(f"{sport}: {n1} — {n2}")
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
    _source_status(db, run)
    db.commit()
    return run


def _source_status(db: Session, run: SyncRun) -> None:
    """Строка «Olimpbet» в разделе «Источники данных»."""
    from app.models import DataSource

    src = db.get(DataSource, PROVIDER) or DataSource(id=PROVIDER, name="Olimpbet", scope="", status="offline")
    db.add(src)
    src.status = "online" if run.status == "ok" else "degraded"
    src.scope = ("Коэффициенты Olimpbet.kz: исход, тотал, фора — футбол, хоккей, баскетбол, волейбол; матчи ближайших "
                 f"48 ч, привязано {(run.details or {}).get('counts', {}).get('linked', 0)}")
    if run.status == "ok":
        src.last_sync = run.finished_at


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


def link_for(db: Session, match_id: str) -> ProviderMatchLink | None:
    return db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER,
                                                     ProviderMatchLink.match_id == match_id))


MIRROR_MARGIN = 0.6  # разница сумм |ln| (перевёрнутые 5.87/1.44 против 1.48/6.01 дают ~2.7)


def mirrored(db: Session, match_id: str, odds: list[Any]) -> bool:
    """Победа хозяев у Olimpbet ближе к победе гостей у остальных контор, чем к победе хозяев (по логарифму)."""
    import math

    from app.services.odds import latest_quotes

    ours = {(o.period, o.side): float(o.value) for o in odds if o.market == "win"}
    ref: dict[tuple[str, str], list[float]] = {}
    for q in latest_quotes(db, match_id):
        if q.market == "win" and q.provider != PROVIDER:
            ref.setdefault((q.period, q.side), []).append(float(q.value))
    votes = 0
    for period in {p for p, _ in ours}:
        h, a = ours.get((period, "home")), ours.get((period, "away"))
        rh, ra = ref.get((period, "home")), ref.get((period, "away"))
        if not (h and a and rh and ra):
            continue
        rh_m, ra_m = sorted(rh)[len(rh) // 2], sorted(ra)[len(ra) // 2]
        same = abs(math.log(h / rh_m)) + abs(math.log(a / ra_m))
        cross = abs(math.log(h / ra_m)) + abs(math.log(a / rh_m))
        # только явное зеркало: в равных матчах (1.86/1.92 против 2.10/1.67) небольшое расхождение — не ошибка сторон
        votes += 1 if same - cross > MIRROR_MARGIN else -1
    return votes > 0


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
            if swapped is None:  # ссылка могла быть сделана вторым проходом («Оренбуржье» ~ «Оренбург»)
                swapped = loose_orientation(match, n1, n2)
            if swapped is None:  # ссылка устарела (другой матч) — котировки не берём
                run.status, run.error = "error", f"Команды не совпали: {n1} — {n2}"
            else:
                odds = parse_event(ev, match.sport, swapped)
                if mirrored(db, match_id, odds):  # страховка: исход зеркален 1xBet/Winline — стороны перепутаны
                    odds = parse_event(ev, match.sport, not swapped)
                    run.details = {"flipped": True}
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


LIVE_WINDOW = timedelta(hours=5)  # матч начался не раньше чем 5 ч назад и ещё без итога
LIVE_HISTORY = 5  # сколько последних показаний счёта хранить (досрочный расчёт — app/services/early_result.py)
LIVE_FRESH = timedelta(minutes=10)  # живой счёт старше — не показывается


def live_scores(db: Session, settings: Settings, now: datetime | None = None,
                client: OlimpbetClient | None = None) -> int:
    """Живой счёт идущих матчей из Olimpbet (у Flashscore в открытом доступе его нет): 1 запрос на вид спорта,
    только если у нас есть привязанные к Olimpbet матчи, которые сейчас идут. Пишется в payload.live
    (score, clock, periods, updatedAt) — поля поставщика карточки не трогаются, итог по-прежнему из Flashscore."""
    from app.providers.olimpbet import competitor_names, live_info

    now = now or utcnow()
    candidates: dict[str, list[tuple[Match, ProviderMatchLink]]] = {}
    for m in db.scalars(select(Match).where(Match.is_demo.is_(False), Match.status.in_(("upcoming", "live")),
                                            Match.start_time <= now, Match.start_time >= now - LIVE_WINDOW)):
        link = link_for(db, m.id)
        if link is not None and m.sport in SPORT_IDS:
            candidates.setdefault(m.sport, []).append((m, link))
    if not candidates:
        return 0
    own = client is None
    client = client or make_client(db, settings, max_requests=len(candidates))
    if client is None:
        return 0
    run = SyncRun(provider=PROVIDER, sport=",".join(sorted(candidates)), kind="live", params={"sports": sorted(candidates)})
    db.add(run)
    updated = 0
    try:
        for sport, items in candidates.items():
            events = {str(ev.get("id")): ev for ev in client.live_events(sport)}
            for m, link in items:
                ev = events.get(str(link.external_id))
                if ev is None:
                    continue
                info = live_info(ev, sport)
                n1, n2 = competitor_names(ev)
                swapped = orientation(m, n1, n2)
                if swapped is None:
                    swapped = loose_orientation(m, n1, n2)
                if info is None or swapped is None:
                    continue
                flip = (lambda p: (p[1], p[0])) if swapped else (lambda p: p)
                h, a = flip(info["score"])
                seen = {"score": f"{h}:{a}", "periods": [list(flip(p)) for p in info["periods"]], "updatedAt": now.isoformat()}
                history = [*((m.payload.get("live") or {}).get("history") or []), seen][-LIVE_HISTORY:]
                m.payload = {**m.payload, "live": {**seen, "clock": info["clock"], "history": history}}
                updated += 1
        run.status = "ok"
    except (OlimpbetBlocked, OlimpbetBudgetExhausted, httpx.HTTPError) as exc:
        run.status, run.error = "error", str(exc)[:300]
    finally:
        run.finished_at, run.requests_made, run.items_saved = utcnow(), client.requests, updated
        db.commit()
        if own:
            client.close()
    return updated


def live_overlay(payload: dict[str, Any], status: str, now: datetime | None = None) -> dict[str, Any]:
    """Для показа: свежий живой счёт (не старше LIVE_FRESH) у незавершённого матча — статус «идёт», счёт, время."""
    live = payload.get("live")
    if not live or status in ("finished", "postponed", "cancelled"):
        return payload
    updated = _utc(datetime.fromisoformat(live["updatedAt"]))
    if updated is None or (now or utcnow()) - updated > LIVE_FRESH:
        return payload
    word = {"football": "тайм", "hockey": "период", "basketball": "четверть", "volleyball": "партия"}.get(
        payload.get("sport") or "", "период")
    periods = [{"label": f"{i}-{'я' if word in ('четверть', 'партия') else 'й'} {word}", "home": h, "away": a}
               for i, (h, a) in enumerate(live.get("periods") or [], 1)]
    return {**payload, "status": "live", "score": live["score"], "liveClock": live.get("clock"),
            "periodScores": periods or payload.get("periodScores") or []}
