"""Досрочный итог события: матч ещё идёт, но исход уже не может измениться (запрос пользователя 25.12.2026).

Два случая: (1) нужный отрезок закончился — овертайм идёт, а ставка на основное время; (2) счёт только растёт —
«больше 2.5» при 2:1, «обе забьют» при 1:1. Победа и фора до конца отрезка не решаются никогда.

Счёт — живой (Olimpbet) и иногда исправляется: из 559 футбольных матчей 02–24.12.2026 в 3 последний гол отменили.
Поэтому одного показания мало: решение должно держаться CONFIRM, а после матча сверяется с официальным итогом
(lifecycle.settle) и при расхождении исправляется.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.models import Match

FRESH = timedelta(minutes=10)
CONFIRM = {"football": timedelta(minutes=5)}  # проверка гола по видео
CONFIRM_DEFAULT = timedelta(minutes=2)
REGULAR_PERIODS = {"football": 2, "hockey": 3, "basketball": 4}


def period_score(sport: str, period: str, seen: dict[str, Any]) -> tuple[int, int, bool] | None:
    """(счёт хозяев, счёт гостей, закончился ли отрезок ставки) по одному показанию живого счёта."""
    parts = [(int(h), int(a)) for h, a in seen.get("periods") or []]
    if period == "regular_time" and sport in REGULAR_PERIODS:
        n = REGULAR_PERIODS[sport]
        if len(parts) <= n:
            # ещё основное время: периоды обязаны давать общий счёт, иначе показанию не верим
            if not parts or f"{sum(p[0] for p in parts)}:{sum(p[1] for p in parts)}" != seen.get("score"):
                return None
        return sum(p[0] for p in parts[:n]), sum(p[1] for p in parts[:n]), len(parts) > n
    if (period == "match_points" and sport == "volleyball") or (period == "match" and sport == "basketball"):
        return (sum(p[0] for p in parts), sum(p[1] for p in parts), False) if parts else None
    return None


def decided(market: str, side: str, line: Decimal | None, home: int, away: int, closed: bool) -> str | None:
    """Итог, который уже не изменится, или None. closed — отрезок ставки закончился."""
    from app.services.lifecycle import settle_selection

    if closed:
        return settle_selection(market, side, line, home, away)
    if market == "btts":
        return ("won" if side == "yes" else "lost") if home > 0 and away > 0 else None
    if line is None or market not in ("total", "individual_total"):
        return None
    if market == "total":
        value, direction = home + away, side
    else:
        team, direction = side.split("_")
        value = home if team == "home" else away
    if Decimal(value) <= line:
        return None
    return "won" if direction == "over" else "lost"


def early_result(match: Match, sel: dict[str, Any], now: datetime) -> tuple[str, str] | None:
    """(won/lost/refund, счёт отрезка), если итог решён и подтверждён повторными показаниями."""
    live = (match.payload or {}).get("live") or {}
    history = live.get("history") or []
    if match.status not in ("upcoming", "live") or not history:
        return None
    line = Decimal(sel["line"]) if sel.get("line") is not None else None
    last: tuple[str, str] | None = None
    since = latest = datetime.fromisoformat(history[-1]["updatedAt"])
    if now - latest > FRESH:
        return None
    for seen in reversed(history):
        got = period_score(match.sport, sel["period"], seen)
        status = decided(sel["market"], sel["side"], line, *got) if got else None
        if status is None or (last is not None and status != last[0]):
            break
        if last is None:
            last = (status, f"{got[0]}:{got[1]}")  # type: ignore[index]
        since = datetime.fromisoformat(seen["updatedAt"])
    if last is None or latest - since < CONFIRM.get(match.sport, CONFIRM_DEFAULT):
        return None
    return last
