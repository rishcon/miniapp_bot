"""Индивидуальные тоталы и «обе забьют»: разбор контор, расчёт, отбор, сравнение с мнениями экспертов."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.models.football import OddsOpenLatest
from app.providers import olimpbet, winline
from app.services.experts import relation
from app.services.express import best_candidate, outcome_text
from app.services.flashscore_odds import normalize_row
from app.services.lifecycle import settle_selection
from app.services.odds import Quote
from tests.test_flashscore_odds import settings
from tests.test_olimpbet import event as ol_event
from tests.test_olimpbet import p
from tests.test_winline_kz import event as wl_event
from tests.test_winline_kz import mk, o

NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)


def test_winline_team_totals_and_btts() -> None:
    markets = [mk(19, [o(12, 1.45), o(13, 2.6)], "total=1.5"), mk(20, [o(12, 2.4), o(13, 1.5)], "total=1.5"),
               mk(29, [o(74, 1.73), o(76, 2.07)]),
               mk(19, [o(12, 3.0), o(13, 1.3)], "total=1.5|periodnr=1")]  # тайм — не берём
    got = {(x.market, x.side, x.line, float(x.value)) for x in winline.parse_event(wl_event(1, NOW, "А", "Б", markets), "football")}
    assert got == {("individual_total", "home_over", Decimal("1.5"), 1.45), ("individual_total", "home_under", Decimal("1.5"), 2.6),
                   ("individual_total", "away_over", Decimal("1.5"), 2.4), ("individual_total", "away_under", Decimal("1.5"), 1.5),
                   ("btts", "yes", None, 1.73), ("btts", "no", None, 2.07)}
    swapped = {(x.side, float(x.value)) for x in winline.parse_event(wl_event(1, NOW, "Б", "А", markets), "football", True)
               if x.market == "individual_total"}
    assert ("away_over", 1.45) in swapped and ("home_over", 2.4) in swapped


def test_olimpbet_team_totals_and_btts() -> None:
    markets = [{"marketId": 1038, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1101, 2.0, "1.5"), p(1102, 1.8, "1.5")]},
               {"marketId": 1039, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1103, 1.27, "1.5"), p(1104, 3.5, "1.5")]},
               {"marketId": 1070, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1175, 1.85), p(1176, 1.97)]}]
    got = {(x.market, x.side, x.line) for x in olimpbet.parse_event(ol_event(1, NOW, "А", "Б", markets), "football")}
    assert got == {("individual_total", "home_under", Decimal("1.5")), ("individual_total", "home_over", Decimal("1.5")),
                   ("individual_total", "away_under", Decimal("1.5")), ("individual_total", "away_over", Decimal("1.5")),
                   ("btts", "yes", None), ("btts", "no", None)}
    swapped = {(x.side, float(x.value)) for x in olimpbet.parse_event(ol_event(1, NOW, "Б", "А", markets), "football", True)}
    assert ("away_over", 1.8) in swapped and ("home_over", 3.5) in swapped
    assert not olimpbet.parse_event(ol_event(1, NOW, "А", "Б", markets), "hockey")  # хоккей не сверен


def test_flashscore_btts_full_time_football_only() -> None:
    row = OddsOpenLatest(bookmaker="1xBet.kz", bookmaker_id=1, market="BOTH_TEAMS_TO_SCORE", scope="FULL_TIME",
                         selection="yes", line=None, latest=1.8)
    odd = normalize_row(row, "football")
    assert odd is not None and (odd.market, odd.period, odd.side, odd.line, odd.selectable) == ("btts", "regular_time", "yes", None, True)
    assert normalize_row(row, "hockey") is None
    half = OddsOpenLatest(bookmaker="1xBet.kz", bookmaker_id=1, market="BOTH_TEAMS_TO_SCORE", scope="FIRST_HALF",
                          selection="yes", line=None, latest=3.1)
    assert normalize_row(half, "football").selectable is False


def test_settlement_and_text() -> None:
    assert settle_selection("btts", "yes", None, 1, 1) == "won"
    assert settle_selection("btts", "yes", None, 2, 0) == "lost"
    assert settle_selection("btts", "no", None, 0, 0) == "won"
    assert settle_selection("individual_total", "away_over", Decimal("1.5"), 0, 2) == "won"
    assert outcome_text("btts", "regular_time", "yes", None, "А", "Б", "football") == "Обе забьют — да"
    assert outcome_text("individual_total", "regular_time", "home_under", Decimal("1.5"), "А", "Б", "football").startswith(
        "Индивидуальный тотал А меньше")


def test_min_bookmakers_market_rule() -> None:
    s = settings(express_min_bookmakers=3, express_min_bookmakers_by_sport="volleyball:2,hk-nhl:2,individual_total:2")
    assert s.min_bookmakers_for("football", "fb-epl") == 3
    assert s.min_bookmakers_for("football", "fb-epl", "individual_total") == 2
    assert s.min_bookmakers_for("football", "fb-epl", "btts") == 3


def _q(book: str, market: str, side: str, line: str | None, value: str) -> Quote:
    return Quote(bookmaker=book, market=market, period="regular_time", side=side,
                 line=Decimal(line) if line else None, value=Decimal(value), selectable=True, fetched_at=NOW,
                 source_updated_at=None, provider_label=side)


def test_team_total_selected_with_two_bookmakers() -> None:
    s = settings(odds_bookmakers=["1xBet", "Winline", "Olimpbet"], odds_allowed_bookmakers=["*"], express_min_bookmakers=3,
                 express_min_bookmakers_by_sport="individual_total:2", express_leg_min_odds=1.30, express_leg_max_odds=2.10,
                 sharp_max_loss=0.03)
    match = SimpleNamespace(id="m1", sport="football", competition_id="fb-epl", payload={}, start_time=NOW + timedelta(hours=10))
    quotes = []
    for book in ("Winline.kz", "Olimpbet"):
        quotes += [_q(book, "individual_total", "home_over", "0.5", "1.45"), _q(book, "individual_total", "home_under", "0.5", "2.8")]
        quotes += [_q(book, "btts", "yes", None, "1.9"), _q(book, "btts", "no", None, "1.85")]
    cand = best_candidate(match, quotes, s)
    assert cand is not None and (cand.quote.market, cand.quote.side) == ("individual_total", "home_over")
    # «обе забьют» с двумя конторами не проходит — нужно три
    only_btts = [q for q in quotes if q.market == "btts"]
    assert best_candidate(match, only_btts, s) is None


def test_expert_relation_for_new_markets() -> None:
    btts_yes = {"market": "btts", "period": "regular_time", "side": "yes", "line": None}
    btts_no = {**btts_yes, "side": "no"}
    assert relation(btts_yes, btts_yes) == "for" and relation(btts_no, btts_yes) == "against"
    it = lambda side, line: {"market": "individual_total", "period": "regular_time", "side": side, "line": line}  # noqa: E731
    assert relation(it("home_over", "1.5"), it("home_over", "0.5")) == "for"
    assert relation(it("home_under", "0.5"), it("home_over", "0.5")) == "against"
    assert relation(it("away_over", "1.5"), it("home_over", "0.5")) is None
