"""Формат экспресса бота с 10.12.2026: только 2 события; общий кэф от 3.00, а если такой пары нет — от 2.50;
слабые сегменты (устойчиво хуже оценки рынка на истории) в отбор не берутся."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.services import lifecycle
from app.services.express import build_threshold, choose_expresses, weak_segment
from app.services.odds import Quote
from tests.test_book_totals import BOOKS, T, cand
from tests.test_flashscore_odds import settings


def cfg(**kw):
    base = dict(odds_bookmakers=BOOKS, express_min_total_odds=2.9, express_build_min_total_odds=3.0,
                express_fallback_min_total_odds=2.5, express_leg_counts=[2], express_max_per_day=1,
                express_slot_min_totals=[])
    return settings(**{**base, **kw})


def total(combo) -> float:
    return float(Decimal(str(combo[0].odds)) * Decimal(str(combo[1].odds)))


def test_main_threshold_preferred_over_fallback() -> None:
    cands = [cand("m1", {"1xBet": "1.80"}, prob=0.55), cand("m2", {"1xBet": "1.70"}, prob=0.58),
             cand("m3", {"1xBet": "1.55"}, prob=0.66), cand("m4", {"1xBet": "1.65"}, prob=0.62)]
    [combo] = choose_expresses(cands, cfg())
    assert total(combo) >= 3.0  # пара от 3.00 есть — её и берём, хотя пара от 2.50 вероятнее
    assert {c.match.id for c in combo} == {"m1", "m2"}


def test_fallback_when_no_pair_reaches_main() -> None:
    cands = [cand("m1", {"1xBet": "1.60"}, prob=0.6), cand("m2", {"1xBet": "1.62"}, prob=0.6),
             cand("m3", {"1xBet": "1.30"}, prob=0.75)]
    [combo] = choose_expresses(cands, cfg())
    assert 2.5 <= total(combo) < 3.0
    assert choose_expresses(cands, cfg(express_fallback_min_total_odds=0)) == []  # без запасного — экспресса нет
    assert choose_expresses([cand("m1", {"1xBet": "1.45"}), cand("m2", {"1xBet": "1.50"})], cfg()) == []  # 2.18 < 2.50


def test_only_two_legs() -> None:
    cands = [cand(f"m{i}", {"1xBet": "1.45"}, prob=0.66) for i in range(1, 5)]
    # 1.45 × 1.45 = 2.10 < 2.50, а три события дали бы 3.05 — по формату «только 2» экспресса нет
    assert choose_expresses(cands, cfg()) == []
    assert len(choose_expresses(cands, cfg(express_leg_counts=[2, 3]))[0]) == 3


def test_build_threshold_and_warning() -> None:
    s = cfg()
    assert build_threshold(3.05, s) == 3.0
    assert build_threshold(2.72, s) == 2.5
    legs = [{"odds": 1.6, "status": "confirmed"}, {"odds": 1.55, "status": "confirmed"}]  # 2.48
    assert lifecycle._total_odds_warning(legs, s, {"buildMinTotal": 2.5}) == []  # запас 0.1: предупреждение ниже 2.40
    assert lifecycle._total_odds_warning(legs, s, {"buildMinTotal": 3.0})  # от 3.00 — ниже 2.90
    legs2 = [{"odds": 1.55, "status": "confirmed"}, {"odds": 1.5, "status": "confirmed"}]  # 2.33
    assert lifecycle._total_odds_warning(legs2, s, {"buildMinTotal": 2.5})


def q(market: str, side: str, line: str | None = None) -> Quote:
    return Quote(bookmaker="1xBet.kz", market=market, period="regular_time", side=side,
                 line=Decimal(line) if line else None, value=Decimal("1.7"), selectable=True, fetched_at=T,
                 source_updated_at=None, provider_label="", provider="flashscore")


def test_weak_segments() -> None:
    assert weak_segment("football", q("btts", "no"))
    assert not weak_segment("football", q("btts", "yes"))
    assert weak_segment("basketball", q("total", "under", "160.5"))
    assert not weak_segment("basketball", q("total", "over", "160.5"))
    assert not weak_segment("football", q("total", "under", "2.5"))
    assert weak_segment("volleyball", q("total", "over", "180.5"))
    assert weak_segment("volleyball", q("handicap", "home", "-3.5"))
    assert not weak_segment("volleyball", q("handicap", "away", "3.5"))
    assert not weak_segment("hockey", q("handicap", "home", "-1.5"))


def test_weak_segment_skipped_in_selection() -> None:
    from app.services.express import best_candidate

    def quotes(side_odds: dict[str, str]) -> list[Quote]:
        out = []
        for book in ("1xBet.kz", "Winline.kz", "Olimpbet"):
            for side, v in side_odds.items():
                out.append(Quote(bookmaker=book, market="btts", period="regular_time", side=side, line=None,
                                 value=Decimal(v), selectable=True, fetched_at=T, source_updated_at=None,
                                 provider_label="", provider="flashscore"))
        return out

    m = SimpleNamespace(id="m1", sport="football", competition_id="c", payload={})
    qs = quotes({"yes": "2.10", "no": "1.80"})  # «нет» вероятнее
    assert best_candidate(m, qs, cfg(express_skip_weak_segments=False)).quote.side == "no"  # type: ignore[arg-type]
    c = best_candidate(m, qs, cfg(express_skip_weak_segments=True))  # type: ignore[arg-type]
    assert c is not None and c.quote.side == "yes"


def test_slot_thresholds_first_reliable_second_from_three() -> None:
    """С 11.12.2026: №1 — от 2.20 (самая вероятная пара), №2 — от 3.00, затем 2.50; запасной ниже 2.20 не нужен."""
    from app.services.express import slot_levels

    s = cfg(express_slot_min_totals=[2.2, 3.0], express_max_per_day=2)
    assert slot_levels(s, 0) == [2.2] and slot_levels(s, 1) == [3.0, 2.5] and slot_levels(s, 5) == [3.0, 2.5]
    cands = [cand("m1", {"1xBet": "1.45"}, prob=0.68), cand("m2", {"1xBet": "1.55"}, prob=0.64),
             cand("m3", {"1xBet": "1.80"}, prob=0.55), cand("m4", {"1xBet": "1.70"}, prob=0.58),
             cand("m5", {"1xBet": "1.30"}, prob=0.75)]
    first, second = choose_expresses(cands, s)
    assert 2.2 <= total(first) < 2.5 and {c.match.id for c in first} == {"m1", "m2"}  # 2.25 — самая вероятная пара от 2.20
    assert total(second) >= 3.0 and {c.match.id for c in second} == {"m3", "m4"}
    [only_second] = choose_expresses(cands, s, slot_offset=1)  # №1 уже есть — следующий собирается по правилам №2
    assert total(only_second) >= 3.0
    assert build_threshold(2.25, s, 0) == 2.2 and build_threshold(3.06, s, 1) == 3.0 and build_threshold(2.6, s, 1) == 2.5
    legs = [{"odds": 1.45, "status": "confirmed"}, {"odds": 1.44, "status": "confirmed"}]  # 2.09 < 2.10
    assert lifecycle._total_odds_warning(legs, s, {"buildMinTotal": 2.2})
    assert not lifecycle._total_odds_warning([{"odds": 1.45, "status": "confirmed"}, {"odds": 1.5, "status": "confirmed"}],
                                             s, {"buildMinTotal": 2.2})  # 2.18 — выше 2.10


def test_first_express_probability_first_experts_break_near_ties() -> None:
    from app.services.express import pick_option

    s = cfg()
    a, b, c = ["A"], ["B"], ["C"]
    opts = [(0.4096, 0.0, False, -2, a), (0.3136, 1.0, True, -2, b), (0.40, 1.0, True, -2, c)]
    assert pick_option(opts, s, 0)[1] == c  # 0.40 — в пределах 2 п. п. от лучшей, и эксперты за
    assert pick_option(opts[:2], s, 0)[1] == a  # 0.31 против 0.41 — вероятность важнее поддержки
    assert pick_option(opts[:2], s, 1)[1] == a  # с вечера 11.12 и у №2 — сначала вероятность
    assert pick_option(opts[:2], cfg(express_probability_first=False), 0)[1] == b


def test_value_checked_at_the_express_bookmaker() -> None:
    """Кандидат проходит по лучшему кэфу, но у конторы экспресса кэф хуже рынка — эта контора не подходит."""
    from app.services.express import value_ok

    c1 = cand("m1", {"1xBet": "1.70", "Winline": "1.55"}, prob=0.60)  # рынок 0.60: 1.70 → 1.02, 1.55 → 0.93
    assert value_ok(c1, c1.offer("1xBet"), cfg()) and not value_ok(c1, c1.offer("Winline"), cfg())
    c2 = cand("m2", {"1xBet": "1.75", "Winline": "1.95"}, prob=0.58)
    [combo] = choose_expresses([c1, c2], cfg(express_build_min_total_odds=2.9, express_min_total_odds=2.9))
    assert {x.quote.bookmaker for x in combo} == {"1xBet.kz"}  # 1.70 × 1.75 = 2.98; у Winline 3.02, но 1.55 хуже рынка


def test_stale_price_at_express_bookmaker_blocks_pair() -> None:
    from datetime import timedelta

    fresh, old = T, T - timedelta(hours=3)
    c1 = cand("m1", {"1xBet": "1.80", "Winline": "1.85"}, prob=0.58, fetched={"Winline": old})
    c2 = cand("m2", {"1xBet": "1.75", "Winline": "1.80"}, prob=0.58, fetched={"Winline": old})
    s = cfg(express_block_stale_quotes=True)
    [combo] = choose_expresses([c1, c2], s, now=fresh + timedelta(minutes=5))
    assert {x.quote.bookmaker for x in combo} == {"1xBet.kz"}  # у Winline выше, но цена трёхчасовой давности
    c3 = cand("m3", {"Winline": "1.80"}, prob=0.58, fetched={"Winline": old})
    c4 = cand("m4", {"Winline": "1.75"}, prob=0.58, fetched={"Winline": old})
    assert choose_expresses([c3, c4], s, now=fresh + timedelta(minutes=5)) == []  # только старая цена — выпуска нет
    assert choose_expresses([c3, c4], cfg(), now=fresh + timedelta(minutes=5))


def test_sharp_edge_follows_new_price() -> None:
    from datetime import datetime, timedelta, timezone

    from app.services.rationale import sync_sharp

    leg = {"odds": 1.72, "selection": {"market": "win", "period": "regular_time", "side": "home", "line": None},
           "sharp": {"book": "Pinnacle", "probabilityPct": 64.8, "fairOdds": 1.54, "edgePct": -3.4,
                     "fetchedAt": "2026-12-09T05:00:00Z"}}
    old_match = SimpleNamespace(sport="football", payload={"sharp": {"book": "Pinnacle", "probs": {"win:home:": 0.648},
                                                                     "fetchedAt": "2026-12-09T05:00:00Z"}})
    sync_sharp(old_match, leg)
    assert leg["sharp"]["edgePct"] == 11.5 and leg["sharp"]["stale"]  # прежняя оценка к новому кэфу, с пометкой
    now = datetime.now(timezone.utc).isoformat()
    new_match = SimpleNamespace(sport="football", payload={"sharp": {"book": "Pinnacle", "probs": {"win:home:": 0.6},
                                                                     "fetchedAt": now}})
    sync_sharp(new_match, leg)
    assert leg["sharp"]["probabilityPct"] == 60.0 and leg["sharp"]["edgePct"] == 3.2 and "stale" not in leg["sharp"]


def test_football_recalibration_only_without_pinnacle() -> None:
    """Футбол: вероятность рынка с поправкой (наклон 1.13) — фаворит выше, аутсайдер ниже; другие виды спорта
    и исходы с ценой Pinnacle — без поправки."""
    from types import SimpleNamespace as NS

    from app.services.express import Candidate, recalibrate, with_sharp
    from app.services.odds import MarketView, Quote

    NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert recalibrate(0.6, 1.13) > 0.6 and recalibrate(0.4, 1.13) < 0.4 and recalibrate(0.6, 0) == 0.6
    q = Quote("1xBet", "win", "regular_time", "home", None, Decimal("1.70"), True, NOW, None, "Home")
    view = MarketView("win", "regular_time", "home", None, [0.6, 0.6, 0.6])
    s = cfg(express_football_recal_slope=1.13)
    fb = with_sharp(Candidate(NS(id="f", start_time=NOW, sport="football"), q, view, (q,)), s)
    hk = with_sharp(Candidate(NS(id="h", start_time=NOW, sport="hockey"), q, view, (q,)), s)
    assert fb.probability == recalibrate(0.6, 1.13) and hk.probability == 0.6


def test_football_last_priority() -> None:
    """21.12.2026: пара без футбола берётся, даже если пара с футболом вероятнее; футбол — только если иначе никак."""
    foot = [cand("m1", {"1xBet": "1.60"}, prob=0.66), cand("m2", {"1xBet": "1.60"}, prob=0.66)]
    other = [cand("m3", {"1xBet": "1.70"}, prob=0.58), cand("m4", {"1xBet": "1.70"}, prob=0.58)]
    for c in other:
        c.match.sport = "hockey"
    s = cfg(express_slot_min_totals=[2.5], express_deprioritized_sports=["football"])
    [combo] = choose_expresses(foot + other, s)
    assert {c.match.id for c in combo} == {"m3", "m4"}
    [combo] = choose_expresses(foot + other, cfg(express_slot_min_totals=[2.5]))  # без приоритета — вероятнее футбол
    assert {c.match.id for c in combo} == {"m1", "m2"}
    [combo] = choose_expresses(foot + other[:1], s)  # без футбола пары нет — меньше футбола: одно событие из двух
    assert sum(c.match.sport == "football" for c in combo) == 1
    [combo] = choose_expresses(foot, s)  # только футбол — экспресс всё равно собирается
    assert {c.match.id for c in combo} == {"m1", "m2"}
