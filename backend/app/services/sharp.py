"""Честная вероятность по Pinnacle и биржам (The Odds API).

Перед сборкой для турниров с кандидатами запрашиваются цены Pinnacle (если его нет — Betfair, Matchbook),
маржа снимается пропорционально внутри рынка, результат пишется в карточку матча (`payload.sharp`).
В отборе: вероятность кандидата — по Pinnacle (если есть), а исход с кэфом заметно ниже честного не берётся.
Ставки делаются только в 1xBet, Winline, Olimpbet — Pinnacle лишь показывает справедливую цену."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, SyncRun, utcnow
from app.providers.odds_api import BOOK_NAMES, SHARP_BOOKS, SPORT_KEYS, OddsApiError, fetch_odds

log = logging.getLogger(__name__)
PROVIDER = "oddsapi"
PERIOD = {"football": "regular_time", "basketball": "match"}  # период, который совпадает у Pinnacle и у нас


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _line(v: Any) -> str | None:
    try:
        return f"{float(v):.2f}" if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def key_of(market: str, side: str, line: Any) -> str:
    return f"{market}:{side}:{_line(line) or ''}"


def credits_used(db: Session, since: datetime) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SyncRun.requests_made), 0)).where(
        SyncRun.provider == PROVIDER, SyncRun.started_at >= since)) or 0)


def _devig(prices: dict[str, float]) -> dict[str, float]:
    inv = {k: 1 / v for k, v in prices.items() if v and v > 1}
    total = sum(inv.values())
    return {k: x / total for k, x in inv.items()} if total and len(inv) == len(prices) else {}


def fair_from_event(ev: dict[str, Any]) -> dict[str, Any] | None:
    """{book, probs: {"win:home:": p, "total:over:2.50": p, "handicap:home:-1.50": p}} по лучшей «острой» конторе."""
    books = {b["key"]: b for b in ev.get("bookmakers") or []}
    home, away = ev.get("home_team"), ev.get("away_team")
    for book in SHARP_BOOKS:
        b = books.get(book)
        if not b:
            continue
        probs: dict[str, float] = {}
        for m in b.get("markets") or []:
            outs = m.get("outcomes") or []
            if m["key"] == "h2h":
                side = {home: "home", away: "away", "Draw": "draw"}
                fair = _devig({side[o["name"]]: o["price"] for o in outs if o["name"] in side})
                probs.update({key_of("win", s, None): p for s, p in fair.items()})
            elif m["key"] == "totals":
                for point in {o.get("point") for o in outs}:
                    fair = _devig({o["name"].lower(): o["price"] for o in outs if o.get("point") == point})
                    probs.update({key_of("total", s, point): p for s, p in fair.items() if s in ("over", "under")})
            elif m["key"] == "spreads":
                hs = [o for o in outs if o["name"] == home]
                for h in hs:
                    a = next((o for o in outs if o["name"] == away and o.get("point") == -h.get("point", 0)), None)
                    if a is None:
                        continue
                    fair = _devig({"home": h["price"], "away": a["price"]})
                    if fair:
                        probs[key_of("handicap", "home", h["point"])] = fair["home"]
                        probs[key_of("handicap", "away", a["point"])] = fair["away"]
        if probs:
            return {"book": BOOK_NAMES.get(book, book), "probs": probs}
    return None


MAX_AGE_HOURS = 8  # цены обновляются раз в 6 ч (ODDSAPI_TTL_HOURS) — с запасом на сборку


def fair_prob(match: Match, market: str, period: str, side: str, line: Any) -> tuple[float, str] | None:
    """Честная вероятность исхода по карточке матча (если цены свежие и период совпадает)."""
    sharp = (match.payload or {}).get("sharp")
    if not sharp or PERIOD.get(match.sport) != period:
        return None
    fetched = sharp.get("fetchedAt")
    try:  # старая цена Pinnacle (лимит кредитов не дал обновить) — не честная оценка; 11.12.2026: принимался 12-часовой снимок
        age = utcnow() - datetime.fromisoformat(str(fetched).replace("Z", "+00:00"))
    except ValueError:
        return None
    if age > timedelta(hours=MAX_AGE_HOURS):
        return None
    p = (sharp.get("probs") or {}).get(key_of(market, side, line))
    return (p, sharp.get("book") or "Pinnacle") if p else None


def ensure(db: Session, settings: Settings, matches: list[Match], now: datetime | None = None) -> dict[str, Any]:
    """Цены для турниров с матчами (сначала турниры с большим числом матчей), в пределах дневного и месячного лимита.
    Свежие (моложе oddsapi_ttl_hours) не перезапрашиваются. Возвращает сводку для журнала."""
    now = now or utcnow()
    out: dict[str, Any] = {"leagues": 0, "linked": 0, "credits": 0, "skipped": None}
    key = getattr(settings, "the_odds_api", "") or ""
    if not key or not getattr(settings, "oddsapi_enabled", True):
        out["skipped"] = "нет ключа"
        return out
    ttl = timedelta(hours=settings.oddsapi_ttl_hours)
    by_comp: dict[str, list[Match]] = {}
    for m in matches:
        sk = SPORT_KEYS.get(m.competition_id)
        if not sk:
            continue
        sharp = (m.payload or {}).get("sharp") or {}
        fetched = sharp.get("fetchedAt")
        if fetched and now - datetime.fromisoformat(fetched.replace("Z", "+00:00")) < ttl:
            continue
        by_comp.setdefault(sk, []).append(m)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    from app.services.experts import _latin_match

    recent = {(r.params or {}).get("sportKey") for r in db.scalars(select(SyncRun).where(
        SyncRun.provider == PROVIDER, SyncRun.started_at >= now - ttl))}
    for sk, ms in sorted(by_comp.items(), key=lambda x: -len(x[1])):
        if sk in recent:  # турнир уже запрашивали (матчи без пары у Pinnacle) — не тратим кредиты повторно
            continue
        cost = 3
        if credits_used(db, day) + cost > settings.oddsapi_daily_credits or \
                credits_used(db, month) + cost > settings.oddsapi_monthly_credits - settings.oddsapi_reserve:
            out["skipped"] = "лимит кредитов"
            break
        run = SyncRun(provider=PROVIDER, sport=ms[0].sport, kind="oddsapi_odds", params={"sportKey": sk}, requests_made=0)
        db.add(run)
        db.commit()
        try:
            events, remaining, spent = fetch_odds(key, sk)
        except (OddsApiError, httpx.HTTPError, ValueError) as exc:
            run.status, run.error, run.finished_at = "error", str(exc)[:300], utcnow()
            run.requests_made = 1  # неудачный запрос считаем, чтобы не повторять без конца
            db.commit()
            log.warning("The Odds API %s: %s", sk, exc)
            if isinstance(exc, OddsApiError):
                break
            continue
        linked = 0
        ids = {m.id for m in ms}
        for ev in events:
            start = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
            found = _latin_match(db, ms[0].sport, start, ev.get("home_team") or "", ev.get("away_team") or "")
            if found is None or found[1] or found[0].id not in ids:  # обратный порядок команд не берём
                continue
            fair = fair_from_event(ev)
            if fair is None:
                continue
            m = found[0]
            m.payload = {**(m.payload or {}), "sharp": {**fair, "fetchedAt": now.isoformat().replace("+00:00", "Z"),
                                                        "event": ev.get("id")}}
            linked += 1
        run.status, run.finished_at = "ok", utcnow()
        run.requests_made, run.quota_remaining = spent, remaining
        run.items_received, run.items_saved = len(events), linked
        db.commit()
        out["leagues"] += 1
        out["linked"] += linked
        out["credits"] += spent
    return out
