"""Общий кэф экспресса отдельно у каждой конторы (1xBet, Winline, Olimpbet): кэфы разных контор не перемножаются,
контора без хотя бы одного события — комбинация у неё недоступна; устаревшие котировки не выдаются за актуальные."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.services import custom_express, lifecycle
from app.services.express import (
    Candidate,
    best_book,
    bookmaker_totals,
    choose_expresses,
    combo_book_totals,
    express_payload,
)
from app.services.odds import MarketView, Quote
from tests.test_flashscore_odds import settings

T = datetime(2026, 12, 2, 6, tzinfo=timezone.utc)
BOOKS = ["1xBet", "Winline", "Olimpbet"]
NAMES = {"1xBet": "1xBet.kz", "Winline": "Winline.ru", "Olimpbet": "Olimpbet"}


def cfg(**kw):
    return settings(odds_bookmakers=BOOKS, express_min_total_odds=3.0, express_max_per_day=1, **kw)


def q(book: str, value: str, fetched: datetime = T) -> Quote:
    return Quote(bookmaker=NAMES[book], market="win", period="match", side="home", line=None, value=Decimal(value),
                 selectable=True, fetched_at=fetched, source_updated_at=None, provider_label="Home", provider="flashscore")


def cand(mid: str, prices: dict[str, str], prob: float = 0.6, fetched: dict[str, datetime] | None = None) -> Candidate:
    fetched = fetched or {}
    qs = tuple(sorted((q(b, v, fetched.get(b, T)) for b, v in prices.items()), key=lambda x: x.value, reverse=True))
    match = SimpleNamespace(id=mid, start_time=T + timedelta(hours=10 + int(mid[-1])), sport="football",
                            competition_id="c")
    return Candidate(match, qs[0], MarketView("win", "match", "home", None, [prob, prob, prob]), qs)  # type: ignore[arg-type]


def totals_by_book(combo, s, now=None):
    return {t.bookmaker: t for t in combo_book_totals(combo, s, now)}


def test_total_is_product_of_each_bookmakers_own_odds() -> None:
    combo = [cand("m1", {"1xBet": "1.50", "Winline": "1.52", "Olimpbet": "1.48"}),
             cand("m2", {"1xBet": "1.45", "Winline": "1.43", "Olimpbet": "1.47"}),
             cand("m3", {"1xBet": "1.41", "Winline": "1.42", "Olimpbet": "1.43"})]
    t = totals_by_book(combo, cfg())
    assert t["1xBet"].total == Decimal("3.07")  # 1.50 × 1.45 × 1.41 = 3.06675
    assert t["Winline"].total == Decimal("3.09")  # 1.52 × 1.43 × 1.42 = 3.086552
    assert t["Olimpbet"].total == Decimal("3.11")  # 1.48 × 1.47 × 1.43 = 3.111108
    assert [x.bookmaker for x in t["Winline"].quotes] == ["Winline.ru"] * 3
    assert best_book(list(t.values())).bookmaker == "Olimpbet"


def test_bookmakers_are_never_mixed() -> None:
    # лучшие кэфы по событиям у разных контор: 2.00 (1xBet) × 2.00 (Winline) = 4.00 — так считать нельзя
    combo = [cand("m1", {"1xBet": "2.00", "Winline": "1.60"}), cand("m2", {"1xBet": "1.60", "Winline": "2.00"})]
    s = cfg()
    t = totals_by_book(combo, s)
    assert t["1xBet"].total == Decimal("3.20") and t["Winline"].total == Decimal("3.20")
    [chosen] = choose_expresses(combo, s)
    assert len({c.quote.bookmaker for c in chosen}) == 1
    assert Decimal(str(round(float(chosen[0].odds * chosen[1].odds), 2))) == Decimal("3.20")


def test_missing_event_makes_combination_unavailable_at_that_bookmaker() -> None:
    combo = [cand("m1", {"1xBet": "1.80", "Winline": "1.85", "Olimpbet": "1.95"}),
             cand("m2", {"1xBet": "1.80", "Winline": "1.85"})]  # у Olimpbet второго события нет
    t = totals_by_book(combo, cfg())
    assert t["Olimpbet"].total is None and not t["Olimpbet"].available and not t["Olimpbet"].eligible
    assert t["Winline"].total == Decimal("3.42")
    [chosen] = choose_expresses(combo, cfg())
    assert {c.quote.bookmaker for c in chosen} == {"Winline.ru"}


def test_combination_rejected_when_no_bookmaker_has_it_whole() -> None:
    combo = [cand("m1", {"1xBet": "1.90"}), cand("m2", {"Winline": "1.90"})]
    assert choose_expresses(combo, cfg()) == []


def test_minimum_total_checked_per_bookmaker() -> None:
    # смешанный кэф 1.80 × 1.80 = 3.24 прошёл бы минимум 3.00, а у каждой конторы отдельно — нет
    combo = [cand("m1", {"1xBet": "1.80", "Winline": "1.60"}), cand("m2", {"1xBet": "1.60", "Winline": "1.80"})]
    assert choose_expresses(combo, cfg()) == []


def test_stale_quotes_marked_and_fresh_bookmaker_preferred() -> None:
    old = T - timedelta(hours=3)
    combo = [cand("m1", {"1xBet": "1.80", "Olimpbet": "1.95"}, fetched={"Olimpbet": old}),
             cand("m2", {"1xBet": "1.80", "Olimpbet": "1.95"}, fetched={"Olimpbet": old})]
    t = totals_by_book(combo, cfg(), now=T + timedelta(minutes=5))
    assert t["Olimpbet"].stale and not t["1xBet"].stale
    assert best_book(list(t.values())).bookmaker == "1xBet"  # больший кэф Olimpbet устарел


def test_payload_totals_from_legs() -> None:
    def leg(mid: str, own: tuple[str, float], compare: dict[str, float], status: str = "preliminary") -> dict:
        return {"matchId": mid, "status": status, "odds": own[1],
                "oddsQuote": {"bookmaker": own[0], "fetchedAt": "2026-12-02T06:00:00Z"},
                "oddsCompare": [{"bookmaker": b, "odds": v, "fetchedAt": "2026-12-02T06:00:00Z"} for b, v in compare.items()]}

    legs = [leg("m1", ("1xBet.kz", 1.5), {"1xBet.kz": 1.5, "Winline.ru": 1.52, "Olimpbet": 1.48}),
            leg("m2", ("1xBet.kz", 1.45), {"1xBet.kz": 1.45, "Winline.ru": 1.43, "Olimpbet": 1.47}),
            leg("m3", ("1xBet.kz", 1.41), {"1xBet.kz": 1.41, "Winline.ru": 1.42})]
    rows = {r["bookmaker"]: r for r in bookmaker_totals(legs, BOOKS, T)}
    assert rows["1xBet"]["total"] == 3.07 and rows["Winline"]["total"] == 3.09
    assert rows["Olimpbet"] == {"bookmaker": "Olimpbet", "available": False, "total": None, "missing": ["m3"],
                                "fetchedAt": None, "stale": False}
    # отменённое событие не входит в общий кэф: без m3 у Olimpbet комбинация есть
    legs[2]["status"] = "cancelled"
    rows = {r["bookmaker"]: r for r in bookmaker_totals(legs, BOOKS, T)}
    assert rows["Olimpbet"]["available"] and rows["Olimpbet"]["total"] == 2.18
    assert bookmaker_totals(legs, BOOKS, T + timedelta(hours=2))[0]["stale"] is True


def _legs_for_payload(c1: Candidate, c2: Candidate) -> list[dict]:
    from app.services.express import leg_payload

    comp = SimpleNamespace(id="c", name="Лига", country="", country_code=None)
    for c in (c1, c2):
        c.match.payload = {"participantA": "A" + c.match.id, "participantB": "B" + c.match.id}
    return [leg_payload(c, comp, "preliminary") for c in (c1, c2)]  # type: ignore[arg-type]


def test_express_payload_lists_all_bookmakers_and_best() -> None:
    combo = [cand("m1", {"1xBet": "1.80", "Winline": "1.85", "Olimpbet": "1.90"}),
             cand("m2", {"1xBet": "1.80", "Winline": "1.85"})]
    [chosen] = choose_expresses(combo, cfg(), now=T)
    p = express_payload("exp-x", "Экспресс №1", "2026-12-02", _legs_for_payload(*chosen), T, [], [])
    assert p["bookmaker"] == "Winline" and p["totalOdds"] == 3.42
    rows = {r["bookmaker"]: r for r in p["bookmakerTotals"]}
    assert rows["1xBet"]["total"] == 3.24 and rows["Winline"]["total"] == 3.42
    assert rows["Olimpbet"]["available"] is False and rows["Olimpbet"]["missing"] == ["m2"]
    assert p["bestBookmaker"] == "Winline"


def test_custom_express_uses_single_bookmaker() -> None:
    cands = [cand("m1", {"1xBet": "2.00", "Winline": "1.60"}, prob=0.7),
             cand("m2", {"1xBet": "1.60", "Winline": "2.00"}, prob=0.65),
             cand("m3", {"1xBet": "1.70", "Winline": "1.75"}, prob=0.6)]
    p = custom_express.CustomParams(date="2026-12-02", sports=["football"], legs=2, min_total=3.0)
    combo = custom_express.choose(cands, p, cfg(), now=T)
    assert combo is not None and len({c.quote.bookmaker for c in combo}) == 1
    assert combo[0].odds * combo[1].odds >= Decimal("3.0")


def _rleg(mid: str, own: tuple[str, float], compare: dict[str, float], start_h: float, rechecked: bool = False) -> dict:
    leg = {"matchId": mid, "status": "preliminary", "odds": own[1], "participantA": "A", "participantB": "B",
           "startTimeIso": (T + timedelta(hours=start_h)).isoformat().replace("+00:00", "Z"),
           "selection": {"market": "win", "period": "match", "side": "home", "line": None, "bookmaker": own[0]},
           "oddsQuote": {"bookmaker": own[0], "fetchedAt": "2026-12-02T06:00:00Z"},
           "oddsCompare": [{"bookmaker": b, "odds": v, "fetchedAt": "2026-12-02T06:00:00Z"} for b, v in compare.items()]}
    if rechecked:
        leg["recheckedAt"] = "2026-12-02T06:00:00Z"
    return leg


def test_recheck_moves_whole_express_to_bookmaker_with_higher_total() -> None:
    legs = [_rleg("m1", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80, "Winline.ru": 1.95}, 1, rechecked=True),
            _rleg("m2", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80, "Winline.ru": 1.85}, 5)]
    notes = lifecycle.rebalance_bookmaker(legs, cfg(), T)
    assert [(l["selection"]["bookmaker"], l["odds"]) for l in legs] == [("Winline.ru", 1.95), ("Winline.ru", 1.85)]
    assert "у Winline: 3.61" in notes[0] and "у 1xBet — 3.24" in notes[0]


def test_recheck_keeps_bookmaker_after_first_match_started() -> None:
    legs = [_rleg("m1", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80, "Winline.ru": 1.95}, -1),
            _rleg("m2", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80, "Winline.ru": 1.85}, 1, rechecked=True)]
    assert lifecycle.rebalance_bookmaker(legs, cfg(), T) == []
    assert {l["selection"]["bookmaker"] for l in legs} == {"1xBet.kz"}


def test_recheck_cancels_instead_of_mixing_when_nobody_has_whole_combination() -> None:
    # у 1xBet снят m2, у Winline нет m1 — смешивать нельзя
    legs = [_rleg("m1", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80}, 1),
            _rleg("m2", ("1xBet.kz", 1.80), {"Winline.ru": 1.85}, 2, rechecked=True)]
    notes = lifecycle.rebalance_bookmaker(legs, cfg(), T)
    assert legs[0]["status"] == "preliminary" and legs[1]["status"] == "cancelled"
    assert "ни у одной конторы нет всей комбинации" in notes[0]


def test_precheck_veto_removes_match_even_when_bookmaker_differs(monkeypatch) -> None:
    """Событие в комбинации несёт котировку выбранной конторы, а в пуле — лучшую по событию: снятие — по матчу."""
    from app.services import express, pick_check

    pool = [cand("m1", {"1xBet": "2.00", "Winline": "1.80"}, prob=0.7),
            cand("m2", {"1xBet": "1.60", "Winline": "1.90"}, prob=0.65),
            cand("m3", {"1xBet": "1.70", "Winline": "1.85"}, prob=0.6)]
    for c in pool:
        c.match.payload = {"participantA": "A" + c.match.id, "participantB": "B" + c.match.id}
    monkeypatch.setattr(pick_check, "check_candidate", lambda db, s, m, q, label, **kw: SimpleNamespace(
        verdict="veto" if m.id == "m1" else "keep", input_tokens=0, reasons=["травма"]))
    monkeypatch.setattr(pick_check, "leg_precheck", lambda row: {"verdict": row.verdict})
    checks, rejected = express.precheck_candidates(None, cfg(ai_precheck_enabled=True, ai_precheck_veto=True), pool, 1, T)  # type: ignore[arg-type]
    assert [r["matchId"] for r in rejected] == ["m1"] and "m1" not in {c.match.id for c in pool}


def _report(legs: list[dict]) -> SimpleNamespace:
    payload = {"legs": legs, "verificationStages": [], "changeHistory": [], "totalOdds": 3.24}
    return SimpleNamespace(id="exp-x", title="Экспресс №1", date="2026-12-02",
                           versions=[SimpleNamespace(version=1, total_odds=Decimal("3.24"), payload=payload)])


def _full(leg: dict) -> dict:
    leg.update(outcomeText="П1", sport="football", market={"bookmakers": 3, "probabilityPct": 55.0, "minPct": 54.0, "maxPct": 56.0})
    return leg


def _quote_for(book: str, value: str) -> Quote:
    return q(book, value, T)


def test_manual_refresh_recalculates_and_switches_whole_express(monkeypatch) -> None:
    legs = [_full(_rleg("m1", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80}, 2)), _full(_rleg("m2", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80}, 3))]
    fresh = {"m1": [_quote_for("1xBet", "1.82"), _quote_for("Winline", "1.90"), _quote_for("Olimpbet", "1.70")],
             "m2": [_quote_for("1xBet", "1.78"), _quote_for("Winline", "1.85")]}
    monkeypatch.setattr(lifecycle, "latest_quotes", lambda db, mid: fresh[mid])
    saved = []
    monkeypatch.setattr(lifecycle, "save_version", lambda db, r, payload, now, reason: saved.append(payload))
    db = SimpleNamespace(get=lambda model, mid: SimpleNamespace(id=mid, payload={"prediction": {}}))
    changed, notes = lifecycle.refresh_express_odds(db, cfg(), _report(legs), T)  # type: ignore[arg-type]
    p = saved[-1]
    assert changed and p["bookmaker"] == "Winline" and p["totalOdds"] == 3.52  # 1.90 × 1.85
    rows = {r["bookmaker"]: r for r in p["bookmakerTotals"]}
    assert rows["1xBet"]["total"] == 3.24 and rows["Olimpbet"]["available"] is False  # 1.82 × 1.78 = 3.2396
    assert p["changeHistory"][-1]["title"] == "Обновление коэффициентов"
    assert all("recheckedAt" not in leg for leg in p["legs"])  # ручное обновление — не повторная проверка


def test_manual_refresh_never_cancels(monkeypatch) -> None:
    legs = [_full(_rleg("m1", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80}, 2)), _full(_rleg("m2", ("1xBet.kz", 1.80), {"1xBet.kz": 1.80}, 3))]
    fresh = {"m1": [_quote_for("1xBet", "1.80")], "m2": [_quote_for("Winline", "1.85")]}  # у 1xBet снят m2
    monkeypatch.setattr(lifecycle, "latest_quotes", lambda db, mid: fresh[mid])
    saved = []
    monkeypatch.setattr(lifecycle, "save_version", lambda db, r, payload, now, reason: saved.append(payload))
    db = SimpleNamespace(get=lambda model, mid: SimpleNamespace(id=mid, payload={}))
    _, notes = lifecycle.refresh_express_odds(db, cfg(), _report(legs), T)  # type: ignore[arg-type]
    assert all(leg["status"] == "preliminary" for leg in saved[-1]["legs"])
    assert "ни у одной конторы нет всей комбинации" in notes[0]
    assert all(not r["available"] for r in saved[-1]["bookmakerTotals"])


def test_two_legs_and_build_margin() -> None:
    """С 07.12.2026: экспресс бота из 2 событий; при сборке общий кэф с запасом (2.60), а не впритык к 2.50."""
    s = settings(odds_bookmakers=BOOKS, express_min_total_odds=2.5, express_build_min_total_odds=2.6,
                 express_leg_counts=[2], express_max_per_day=1)
    tight = [cand("m1", {"1xBet": "1.58"}, 0.66), cand("m2", {"1xBet": "1.60"}, 0.65)]  # 2.53 — меньше запаса
    assert choose_expresses(tight, s) == []
    ok = tight + [cand("m3", {"1xBet": "1.70"}, 0.6), cand("m4", {"1xBet": "1.75"}, 0.59)]
    chosen = choose_expresses(ok, s)
    assert chosen and all(len(c) == 2 for c in chosen)
    assert all(totals_by_book(c, s)[BOOKS[0]].total >= Decimal("2.6") for c in chosen)


def test_custom_express_warning_uses_its_own_minimum() -> None:
    from app.services.lifecycle import _total_odds_warning
    s = settings(express_min_total_odds=2.5)
    legs = [{"odds": 1.45, "status": "pending"}, {"odds": 1.45, "status": "pending"}]  # 2.10
    assert _total_odds_warning(legs, s)  # для экспресса бота — ниже 2.50
    assert _total_odds_warning(legs, s, {"custom": {"params": {"minTotal": 2.0}}}) == []  # свой — от 2.0


def test_pool_reaches_beyond_most_probable_low_odds() -> None:
    """08.12.2026: 12 самых вероятных исходов — все по 1.41–1.65, пара из них не даёт 2.60, и экспресса не было,
    хотя пары с более высокими кэфами были."""
    s = settings(odds_bookmakers=BOOKS, express_min_total_odds=2.5, express_build_min_total_odds=2.6,
                 express_leg_counts=[2], express_max_per_day=1)
    favs = [cand(f"f{i}", {"1xBet": "1.45"}, 0.68 - i / 1000) for i in range(10)] + \
        [cand(f"g{i}", {"1xBet": "1.50"}, 0.66 - i / 1000) for i in range(4)]
    pricier = [cand("p1", {"1xBet": "1.80"}, 0.55), cand("p2", {"1xBet": "1.85"}, 0.54)]
    [chosen] = choose_expresses(favs + pricier, s)
    assert totals_by_book(chosen, s)[BOOKS[0]].total >= Decimal("2.6")


def test_best_total_exact_product_and_tie_prefers_express_bookmaker():
    from app.services.express import best_total

    rows = [{"bookmaker": "1xBet", "available": True, "total": 3.06, "legOdds": [1.50, 2.04], "stale": False},
            {"bookmaker": "Olimpbet", "available": True, "total": 3.06, "legOdds": [1.54, 1.99], "stale": False}]
    assert best_total(rows)["bookmaker"] == "Olimpbet"  # 3.0646 > 3.06
    rows[1]["legOdds"] = [1.53, 2.0]  # ровно 3.06
    assert best_total(rows, "Olimpbet")["bookmaker"] == "Olimpbet"
    assert best_total(rows, "1xBet")["bookmaker"] == "1xBet"
