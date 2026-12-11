"""Оценка методики market-v1 на сыгранных матчах (бэктест).

Те же правила отбора, что и в сборке (`express.best_candidate`, `express.choose_expresses`), применяются
к сохранённым котировкам Flashscore: «начальные» (opening) и «последние» (latest — близко к закрытию линии).
Итог каждой котировки — расчёт Flashscore (WON/LOST/RETURN), счёт не пересчитывается.

Ограничения (выводятся в отчёт):
- реальная сборка идёт по коэффициентам на момент сборки — где-то между начальными и последними;
- ИИ-проверка новостей не воспроизводится (архива новостей на момент сборки нет);
- турниры — все включённые в каталоге (а не выбор пользователя в настройках).
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Competition
from app.models.football import FootballMatch, OddsOpenLatest, Team
from app.services import express as ex
from app.services.flashscore_odds import normalize_row
from app.services.gameday import game_day_iso
from app.services.odds import Quote, canonical_bookmaker, consensus, is_preferred

TZ = ZoneInfo("Asia/Almaty")
SPORTS = ("football", "hockey", "basketball", "volleyball")
VARIANTS = ("opening", "latest")
BUILDS = (time(7, 0), time(12, 0))  # BUILD_LOCAL_TIMES по умолчанию
RESULTS = {"WON": "won", "LOST": "lost", "RETURN": "refund", "VOID": "refund"}
BINS = [(0.40, 0.50), (0.50, 0.55), (0.55, 0.60), (0.60, 0.65), (0.65, 0.70), (0.70, 0.80)]


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class Leg:
    match_id: int
    day: str
    sport: str
    competition: str
    teams: str
    start: datetime
    market: str
    period: str
    side: str
    line: Decimal | None
    odds: float
    prob: float  # медианная вероятность рынка без маржи
    bookmakers: int
    result: str | None  # won / lost / refund / None


def _quotes(rows: list[OddsOpenLatest], sport: str, variant: str, fetched: datetime
            ) -> tuple[list[Quote], dict[tuple, str]]:
    quotes: list[Quote] = []
    results: dict[tuple, str] = {}
    seen: set[tuple] = set()
    for r in rows:
        value = r.opening if variant == "opening" else r.latest
        if value is None:
            continue
        shim = SimpleNamespace(market=r.market, scope=r.scope, line=r.line, bookmaker=r.bookmaker,
                               selection=r.selection, latest=value)
        o = normalize_row(shim, sport)  # type: ignore[arg-type]
        if o is None:
            continue
        bk = canonical_bookmaker(o.bookmaker)
        key = (bk, o.market, o.period, o.side, o.line)
        if key in seen:
            continue
        seen.add(key)
        if r.result in RESULTS:
            results[key] = RESULTS[r.result]
        quotes.append(Quote(bookmaker=bk, market=o.market, period=o.period, side=o.side, line=o.line, value=o.value,
                            selectable=o.selectable, fetched_at=fetched, source_updated_at=None,
                            provider_label=o.provider_label, provider="flashscore"))
    return quotes, results


def _rate(won: int, n: int) -> dict[str, Any]:
    """Доля и 95% интервал Уилсона."""
    if n == 0:
        return {"n": 0, "rate": None, "low": None, "high": None}
    p, z = won / n, 1.96
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return {"n": n, "rate": round(p, 4), "low": round(c - h, 4), "high": round(c + h, 4)}


def _leg_stats(legs: list[Leg]) -> dict[str, Any]:
    settled = [lg for lg in legs if lg.result in ("won", "lost")]
    won = sum(lg.result == "won" for lg in settled)
    profit = sum((lg.odds - 1) if lg.result == "won" else -1 for lg in settled)
    return {**_rate(won, len(settled)), "won": won, "lost": len(settled) - won,
            "refund": sum(lg.result == "refund" for lg in legs), "unknown": sum(lg.result is None for lg in legs),
            "expected": round(sum(lg.prob for lg in settled) / len(settled), 4) if settled else None,
            "avgOdds": round(sum(lg.odds for lg in settled) / len(settled), 3) if settled else None,
            "roi": round(profit / len(settled), 4) if settled else None}


def _express_result(legs: list[Leg]) -> tuple[str | None, float]:
    """Итог экспресса и фактический коэффициент (возврат события = 1.00)."""
    if any(lg.result is None for lg in legs):
        return None, 0.0
    if any(lg.result == "lost" for lg in legs):
        return "lost", 0.0
    odds = math.prod(lg.odds if lg.result == "won" else 1.0 for lg in legs)
    return ("won" if any(lg.result == "won" for lg in legs) else "refund"), odds


def run_variant(db: Session, settings: Settings, matches: list[tuple[FootballMatch, Competition]],
                rows: dict[int, list[OddsOpenLatest]], variant: str, names: dict[int, str] | None = None) -> dict[str, Any]:
    names = names or {}
    by_day: dict[str, list[tuple[ex.Candidate, Leg]]] = defaultdict(list)
    pool: list[Leg] = []  # лучший исход каждого матча — для калибровки
    leg_results: dict[str, dict[tuple, str]] = {}
    for fm, comp in matches:
        start = _utc(fm.start_time)
        quotes, results = _quotes(rows.get(fm.id, []), comp.sport, variant, start)
        if not quotes:
            continue
        match = SimpleNamespace(id=str(fm.id), start_time=start, sport=comp.sport)
        cand = ex.best_candidate(match, quotes, settings)  # type: ignore[arg-type]
        if cand is None:
            continue
        q = cand.quote
        leg = Leg(fm.id, game_day_iso(start), comp.sport, comp.name, f"{names.get(fm.home_team_id, '?')} — {names.get(fm.away_team_id, '?')}", start,
                  q.market, q.period, q.side, q.line, float(q.value), cand.probability, cand.view.bookmakers,
                  results.get((q.bookmaker, q.market, q.period, q.side, q.line)))
        pool.append(leg)
        by_day[leg.day].append((cand, leg))
        leg_results[str(fm.id)] = results

    expresses: list[dict[str, Any]] = []
    chosen_legs: list[Leg] = []
    for day in sorted(by_day):
        d = date.fromisoformat(day)
        used: set[str] = set()
        made = 0
        for build in BUILDS:
            if made >= settings.express_max_per_day:
                break
            at = datetime.combine(d, build, TZ).astimezone(timezone.utc)
            earliest = at + timedelta(hours=settings.express_min_lead_hours)
            cands = [(c, lg) for c, lg in by_day[day] if c.match.start_time >= earliest and c.match.id not in used]
            legmap = {c.match.id: lg for c, lg in cands}
            sub = SimpleNamespace(**{**settings.model_dump(), "express_max_per_day": settings.express_max_per_day - made})
            for combo in ex.choose_expresses([c for c, _ in cands], sub, slot_offset=made):  # type: ignore[arg-type]
                # котировки одной конторы — той, у которой общий кэф комбинации наибольший
                legs = [replace(legmap[c.match.id], odds=float(c.quote.value),
                                result=leg_results[c.match.id].get((c.quote.bookmaker, c.quote.market, c.quote.period,
                                                                    c.quote.side, c.quote.line)))
                        for c in combo]
                used.update(c.match.id for c in combo)
                made += 1
                res, real_odds = _express_result(legs)
                expresses.append({
                    "day": day, "build": build.strftime("%H:%M"), "result": res,
                    "bookmaker": combo[0].quote.bookmaker,
                    "totalOdds": round(math.prod(lg.odds for lg in legs), 2), "paidOdds": round(real_odds, 2),
                    "jointProb": round(math.prod(lg.prob for lg in legs), 4),
                    "legs": [{"sport": lg.sport, "competition": lg.competition, "teams": lg.teams,
                              "start": lg.start.isoformat(), "market": lg.market, "period": lg.period, "side": lg.side,
                              "line": None if lg.line is None else float(lg.line), "odds": lg.odds,
                              "prob": round(lg.prob, 4), "result": lg.result} for lg in legs]})
                chosen_legs.extend(legs)

    settled = [e for e in expresses if e["result"] in ("won", "lost", "refund")]
    won = sum(e["result"] == "won" for e in settled)
    profit = sum((e["paidOdds"] - 1) if e["result"] in ("won", "refund") else -1 for e in settled)

    def by(key: str, legs: list[Leg]) -> dict[str, Any]:
        groups: dict[str, list[Leg]] = defaultdict(list)
        for lg in legs:
            groups[getattr(lg, key)].append(lg)
        return {k: _leg_stats(v) for k, v in sorted(groups.items())}

    calibration = []
    for lo, hi in BINS:
        b = [lg for lg in pool if lo <= lg.prob < hi and lg.result in ("won", "lost")]
        if b:
            calibration.append({"bin": f"{int(lo * 100)}–{int(hi * 100)}%", "lo": lo, "hi": hi,
                                "predicted": round(sum(lg.prob for lg in b) / len(b), 4),
                                **_rate(sum(lg.result == "won" for lg in b), len(b))})
    days = defaultdict(lambda: {"won": 0, "lost": 0, "refund": 0})
    for e in settled:
        days[e["day"]][e["result"]] += 1
    return {
        "variant": variant,
        "expresses": {**_rate(won, len(settled)), "count": len(expresses), "won": won,
                      "lost": sum(e["result"] == "lost" for e in settled),
                      "refund": sum(e["result"] == "refund" for e in settled),
                      "unknown": len(expresses) - len(settled),
                      "expected": round(sum(e["jointProb"] for e in settled) / len(settled), 4) if settled else None,
                      "avgOdds": round(sum(e["totalOdds"] for e in settled) / len(settled), 2) if settled else None,
                      "roi": round(profit / len(settled), 4) if settled else None,
                      "days": len(by_day), "daysWithExpress": len({e["day"] for e in expresses})},
        "legs": _leg_stats(chosen_legs),
        "legsBySport": by("sport", chosen_legs),
        "legsByMarket": by("market", chosen_legs),
        "pool": _leg_stats(pool),
        "poolBySport": by("sport", pool),
        "poolByMarket": by("market", pool),
        "calibration": calibration,
        "daily": [{"day": k, **v} for k, v in sorted(days.items())],
        "list": expresses,
    }


def run_backtest(db: Session, since: date, until: date | None = None, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    start = datetime.combine(since, time(0), TZ).astimezone(timezone.utc)
    end = datetime.combine(until, time(0), TZ).astimezone(timezone.utc) if until else datetime.now(timezone.utc)
    comps = {c.id: c for c in db.scalars(select(Competition).where(Competition.enabled.is_(True),
                                                                   Competition.sport.in_(SPORTS)))}
    q = select(FootballMatch).where(FootballMatch.source == "flashscore", FootballMatch.status == "finished",
                                    FootballMatch.start_time >= start, FootballMatch.start_time < end,
                                    FootballMatch.id.in_(select(OddsOpenLatest.football_match_id)))
    matches = [(fm, comps[fm.competition_id]) for fm in db.scalars(q) if fm.competition_id in comps]
    ids = [fm.id for fm, _ in matches]
    rows: dict[int, list[OddsOpenLatest]] = defaultdict(list)
    for i in range(0, len(ids), 500):
        for r in db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id.in_(ids[i:i + 500]))
                            .order_by(OddsOpenLatest.fetched_at.desc(), OddsOpenLatest.id.desc())):
            rows[r.football_match_id].append(r)
    with_1x = sum(any(is_preferred(r.bookmaker or "", settings.odds_bookmakers) for r in rows[i]) for i in ids)
    team_ids = {i for fm, _ in matches for i in (fm.home_team_id, fm.away_team_id) if i}
    names = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}
    variants = {v: run_variant(db, settings, matches, rows, v, names) for v in VARIANTS}
    sports = defaultdict(int)
    for _, c in matches:
        sports[c.sport] += 1
    summary = {
        "period": [since.isoformat(), (until or datetime.now(TZ).date()).isoformat()],
        "matches": len(matches), "matchesBySport": dict(sports), "matchesWith1xBet": with_1x,
        "rules": {"legOdds": [settings.express_leg_min_odds, settings.express_leg_max_odds],
                  "minTotal": settings.express_min_total_odds, "minBookmakers": settings.express_min_bookmakers,
                  "maxPerDay": settings.express_max_per_day, "leadHours": settings.express_min_lead_hours,
                  "bookmakers": settings.odds_bookmakers},
        **{v: {"expresses": variants[v]["expresses"], "legs": variants[v]["legs"], "pool": variants[v]["pool"]}
           for v in VARIANTS},
    }
    return {"summary": summary, "variants": variants}
