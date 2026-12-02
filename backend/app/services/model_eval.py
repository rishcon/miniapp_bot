"""Оценка model-v1 против рынка на сыгранных матчах (коэффициенты и итоги ставок Flashscore).

Для каждого исхода 1xBet (линии x,5, без ничьих) с рассчитанным итогом: вероятность рынка (медиана контор без маржи)
и вероятность модели. Обучение смешивания — на ранних днях, проверка — на поздних (по времени, без перемешивания).
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competition
from app.models.football import FootballMatch, OddsOpenLatest
from app.services import model_v1 as mv
from app.services.backtest import _quotes
from app.services.gameday import game_day_iso
from app.services.odds import consensus

TZ = ZoneInfo("Asia/Almaty")
SPORTS = ("football", "hockey", "basketball", "volleyball")
LEG_MIN, LEG_MAX = 1.40, 2.10
THRESHOLDS = (0.0, 0.03, 0.05, 0.08, 0.12)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def collect(db: Session, since: date, variant: str = "latest") -> list[dict[str, Any]]:
    start = datetime.combine(since, time(0), TZ).astimezone(timezone.utc)
    out: list[dict[str, Any]] = []
    for sport in SPORTS:
        comps = {c.id for c in db.scalars(select(Competition).where(Competition.sport == sport, Competition.enabled.is_(True)))}
        fms = [fm for fm in db.scalars(select(FootballMatch).where(
            FootballMatch.source == "flashscore", FootballMatch.status == "finished", FootballMatch.start_time >= start,
            FootballMatch.id.in_(select(OddsOpenLatest.football_match_id).where(OddsOpenLatest.result.is_not(None)))))
            if fm.competition_id in comps]
        preds = mv.build_predictions(db, sport, {fm.id for fm in fms})
        for fm in fms:
            pred = preds.get(fm.id)
            if pred is None:
                continue
            rows = list(db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id == fm.id)
                                   .order_by(OddsOpenLatest.fetched_at.desc(), OddsOpenLatest.id.desc())))
            st = _utc(fm.start_time)
            quotes, results = _quotes(rows, sport, variant, st)
            views = consensus(quotes)
            for q in quotes:
                if not q.bookmaker.startswith("1xBet") or not q.selectable or q.side == "draw":
                    continue
                if q.line is not None and abs(q.line) % 1 != 0.5:
                    continue
                res = results.get((q.bookmaker, q.market, q.period, q.side, q.line))
                view = views.get((q.market, q.period, q.side, q.line))
                if res not in ("won", "lost") or view is None or view.bookmakers < 2:
                    continue
                pmod = pred.prob(q.market, q.period, q.side, q.line)
                if pmod is None or not (0.0 < pmod < 1.0):
                    continue
                out.append({"sport": sport, "match": fm.id, "day": game_day_iso(st), "market": q.market,
                            "period": q.period, "side": q.side, "line": None if q.line is None else float(q.line),
                            "odds": float(q.value), "pm": view.median, "pmod": pmod, "y": 1 if res == "won" else 0})
    return out


def _strategy(rows: list[dict[str, Any]], key: str, thr: float, market_pick: bool = False) -> dict[str, Any]:
    """Одна ставка на матч: исход с наибольшим перевесом p·кэф − 1 (или, для market-v1, — самый вероятный по рынку)."""
    by_match: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if LEG_MIN <= r["odds"] <= LEG_MAX:
            by_match[r["match"]].append(r)
    n = won = 0
    profit = 0.0
    for rs in by_match.values():
        if market_pick:
            ok = [r for r in rs if r["odds"] * r["pm"] >= 0.95]
            if not ok:
                continue
            best = max(ok, key=lambda r: r["pm"])
        else:
            best = max(rs, key=lambda r: r[key] * r["odds"])
            if best[key] * best["odds"] - 1 <= thr:
                continue
        n += 1
        won += best["y"]
        profit += (best["odds"] - 1) if best["y"] else -1
    return {"bets": n, "hit": round(won / n, 4) if n else None, "roi": round(profit / n, 4) if n else None}


def evaluate(db: Session, since: date, variant: str = "latest", train_share: float = 0.6) -> dict[str, Any]:
    rows = collect(db, since, variant)
    days = sorted({r["day"] for r in rows})
    if len(days) < 5:
        return {"rows": len(rows), "error": "мало дней для разделения"}
    cut = days[int(len(days) * train_share)]
    train = [r for r in rows if r["day"] < cut]
    test = [r for r in rows if r["day"] >= cut]
    report: dict[str, Any] = {"variant": variant, "rows": len(rows), "trainDays": [days[0], cut], "testDays": [cut, days[-1]],
                              "sports": {}}
    groups = {s: ([r for r in train if r["sport"] == s], [r for r in test if r["sport"] == s]) for s in SPORTS}
    groups["all"] = (train, test)
    for name, (tr, te) in groups.items():
        if len(tr) < 100 or len(te) < 50:
            report["sports"][name] = {"train": len(tr), "test": len(te), "note": "мало данных"}
            continue
        w = mv.fit_blend(tr)
        for r in te:
            r[f"pb_{name}"] = mv.blend_prob(w, r["pm"], r["pmod"])
        report["sports"][name] = {
            "train": len(tr), "test": len(te), "weights": [round(x, 3) for x in w],
            "logloss": {"market": round(mv.logloss(te, "pm"), 4), "model": round(mv.logloss(te, "pmod"), 4),
                        "blend": round(mv.logloss(te, f"pb_{name}"), 4)},
            "marketV1": _strategy(te, "pm", 0, market_pick=True),
            "value": {str(t): _strategy(te, f"pb_{name}", t) for t in THRESHOLDS},
            "modelOnly": {str(t): _strategy(te, "pmod", t) for t in (0.05, 0.1)},
        }
    return report


def filter_report(db: Session, since: date) -> dict[str, Any]:
    """Модель как фильтр выбора market-v1 (правило без подгонки: «вероятность модели ≥ рыночной»):
    итоги ставок, где модель согласна и где против — по видам спорта, на начальных и последних коэффициентах."""
    out: dict[str, Any] = {}
    for variant in ("opening", "latest"):
        rows = collect(db, since, variant)
        by: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            if LEG_MIN <= r["odds"] <= LEG_MAX and r["odds"] * r["pm"] >= 0.95:
                by[r["match"]].append(r)
        picks = [max(rs, key=lambda r: r["pm"]) for rs in by.values()]

        def stat(ps: list[dict[str, Any]]) -> dict[str, Any]:
            n = len(ps)
            if not n:
                return {"bets": 0}
            won = sum(p["y"] for p in ps)
            profit = sum((p["odds"] - 1) if p["y"] else -1 for p in ps)
            return {"bets": n, "hit": round(won / n, 4), "expected": round(sum(p["pm"] for p in ps) / n, 4),
                    "roi": round(profit / n, 4), "roiSe": round(math.sqrt(sum(((p["odds"] - 1) if p["y"] else -1) ** 2
                                                                          for p in ps) / n - (profit / n) ** 2) / math.sqrt(n), 4)}

        res = {"all": stat(picks), "agree": stat([p for p in picks if p["pmod"] >= p["pm"]]),
               "disagree": stat([p for p in picks if p["pmod"] < p["pm"]]), "bySport": {}}
        for s in SPORTS:
            ps = [p for p in picks if p["sport"] == s]
            res["bySport"][s] = {"agree": stat([p for p in ps if p["pmod"] >= p["pm"]]),
                                 "disagree": stat([p for p in ps if p["pmod"] < p["pm"]])}
        out[variant] = res
    return out
