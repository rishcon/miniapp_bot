"""Честная вероятность по Pinnacle (The Odds API) и её роль в отборе."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.services.express import Candidate, with_sharp
from app.services.odds import MarketView
from app.services.sharp import fair_from_event, fair_prob

EVENT = {"home_team": "Liverpool", "away_team": "Porto", "bookmakers": [
    {"key": "betfair_ex_eu", "markets": [{"key": "h2h", "outcomes": [{"name": "Liverpool", "price": 1.6}]}]},
    {"key": "pinnacle", "markets": [
        {"key": "h2h", "outcomes": [{"name": "Liverpool", "price": 1.55}, {"name": "Porto", "price": 5.9},
                                    {"name": "Draw", "price": 4.6}]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": 1.80, "point": 2.5}, {"name": "Under", "price": 2.08, "point": 2.5}]},
        {"key": "spreads", "outcomes": [{"name": "Liverpool", "price": 2.02, "point": -1.5},
                                        {"name": "Porto", "price": 1.88, "point": 1.5}]}]}]}


def test_fair_from_event_devig_and_keys():
    fair = fair_from_event(EVENT)
    assert fair["book"] == "Pinnacle"
    p = fair["probs"]
    assert abs(p["win:home:"] + p["win:draw:"] + p["win:away:"] - 1) < 1e-9
    assert 0.62 < p["win:home:"] < 0.64
    assert abs(p["total:over:2.50"] + p["total:under:2.50"] - 1) < 1e-9
    assert "handicap:home:-1.50" in p and "handicap:away:1.50" in p


def _cand(sport: str, odds: str, period: str = "regular_time", age_hours: float = 1) -> Candidate:
    from datetime import datetime, timedelta, timezone

    fetched = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
    match = SimpleNamespace(id="m1", sport=sport, payload={"sharp": {**fair_from_event(EVENT), "fetchedAt": fetched}})
    quote = SimpleNamespace(market="win", period=period, side="home", line=None, value=Decimal(odds), bookmaker="1xBet.kz")
    view = MarketView("win", period, "home", None, [0.60, 0.61, 0.62])
    return Candidate(match, quote, view, (quote,))


def test_sharp_probability_and_bad_price_filter():
    settings = SimpleNamespace(sharp_max_loss=0.03)
    good = with_sharp(_cand("football", "1.62"), settings)
    assert good is not None and good.sharp_book == "Pinnacle" and abs(good.probability - good.sharp) < 1e-12
    assert with_sharp(_cand("football", "1.50"), settings) is None  # 1.50 × 0.63 ≈ 0.95 — хуже честной цены на 5%
    stale = with_sharp(_cand("football", "1.62", age_hours=12), settings)  # цене Pinnacle 12 ч — не честная оценка
    assert stale is not None and stale.sharp is None
    # баскетбол сравнивается только «с овертаймом»; основное время — без Pinnacle, прежнее правило
    other = with_sharp(_cand("basketball", "1.62", "regular_time"), settings)
    assert other is not None and other.sharp is None
    assert fair_prob(_cand("hockey", "1.62").match, "win", "regular_time", "home", None) is None
