"""Исправления по разбору проигрышей 13.12.2026 (отчёт Codex docs/express-audit-2026-12-13.md): одна проверка цены
в футболе на обоих этапах, дозапрос недостающей конторы перед сборкой, оценка рынка при выборе и после смены
кэфов, теневой вариант «оба события от 55%»."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from app.services import express as ex
from app.services import lifecycle, match_refresh, rationale
from app.services.odds import Quote
from tests.test_book_totals import T, cand
from tests.test_express_format import cfg

BOOKS3 = ("1xBet.kz", "Winline.kz", "Olimpbet")


def quotes(prices: dict[tuple[str, str, str, str | None], str], books=BOOKS3, fetched=T) -> list[Quote]:
    """prices: (рынок, период, сторона, линия) → кэф, одинаковый у всех контор."""
    return [Quote(bookmaker=b, market=m, period=p, side=sd, line=Decimal(ln) if ln else None, value=Decimal(v),
                  selectable=True, fetched_at=fetched, source_updated_at=None, provider_label="", provider="flashscore")
            for b in books for (m, p, sd, ln), v in prices.items()]


def football(mid: str = "f1") -> SimpleNamespace:
    return SimpleNamespace(id=mid, sport="football", competition_id="c", start_time=T + timedelta(hours=12), payload={})


# победа хозяев 1.31 (без маржи ~72%, с поправкой ~75%) и тотал меньше 2.5 по 1.62 (~59%)
PRICES = {("win", "regular_time", "home", None): "1.31", ("win", "regular_time", "draw", None): "5.50",
          ("win", "regular_time", "away", None): "9.00",
          ("total", "regular_time", "under", "2.5"): "1.62", ("total", "regular_time", "over", "2.5"): "2.35"}


def test_football_price_checked_without_recalibration_on_both_stages() -> None:
    """С поправкой 1.13 победа 1.31 «выгодна» (1.31 × 0.75 ≥ 0.95), без неё — нет (1.31 × 0.72 < 0.95). Раньше
    первый этап брал её как самый вероятный исход, а value_ok отбрасывал у всех контор — матч выпадал целиком.
    Теперь первый этап проверяет цену так же, и кандидатом становится следующий исход матча."""
    s = cfg(express_football_recal_slope=1.13, express_skip_weak_segments=False)
    c = ex.best_candidate(football(), quotes(PRICES), s)  # type: ignore[arg-type]
    assert c is not None and (c.quote.market, c.quote.side) == ("total", "under")
    assert c.adjusted is not None and c.adjusted > c.view.median  # ранжирование — по вероятности с поправкой
    assert any(ex.value_ok(c, q, s) for q in c.compare)
    # без поправки — тот же выбор (победа и так невыгодна)
    plain = ex.best_candidate(football(), quotes(PRICES), cfg(express_football_recal_slope=0))  # type: ignore[arg-type]
    assert (plain.quote.market, plain.quote.side) == ("total", "under")


def test_short_of_books_finds_matches_missing_one_bookmaker() -> None:
    s = cfg(express_skip_weak_segments=False, express_min_bookmakers=3, express_min_bookmakers_by_sport="volleyball:2")
    full, two = football("f1"), football("f2")
    volley = SimpleNamespace(id="v1", sport="volleyball", competition_id="c", start_time=T, payload={})
    win2 = {("win", "match", "home", None): "1.60", ("win", "match", "away", None): "2.30"}
    qs = {"f1": quotes(PRICES), "f2": quotes(PRICES, books=("1xBet.kz", "Winline.kz")),
          "v1": quotes(win2, books=("1xBet.kz", "Olimpbet"))}
    assert [m.id for m in ex.short_of_books([full, two, volley], qs, s)] == ["f2"]  # type: ignore[arg-type]


def test_prefetch_asks_only_missing_bookmakers(monkeypatch) -> None:
    from app.services import odds as odds_mod
    from app.services import olimpbet_sync, winline_sync

    have = {"a": quotes(PRICES, books=("1xBet.kz", "Winline.kz")), "b": quotes(PRICES, books=("1xBet.kz", "Olimpbet")),
            "c": quotes(PRICES, books=("1xBet.kz",))}
    monkeypatch.setattr(odds_mod, "latest_quotes", lambda db, mid: have[mid])
    asked = {"olimpbet": [], "winline": []}

    class Client:
        requests, max_requests = 0, 10

        def close(self) -> None:
            pass

    def olimp(db, settings, mid, now, client=None):
        asked["olimpbet"].append(mid)
        client.requests += 1
        return SimpleNamespace(status="ok")

    monkeypatch.setattr(olimpbet_sync, "make_client", lambda db, settings, max_requests: Client())
    monkeypatch.setattr(olimpbet_sync, "refresh_match_odds", olimp)
    monkeypatch.setattr(winline_sync, "refresh_odds",
                        lambda db, settings, ids, now=None: asked["winline"].append(list(ids)) or SimpleNamespace(status="ok"))
    run = match_refresh.prefetch_missing_books(None, cfg(express_prefetch_max=40), T)  # type: ignore[arg-type]
    ms = [SimpleNamespace(id=x) for x in "abc"]
    assert run(ms) == 3
    assert asked == {"olimpbet": ["a", "c"], "winline": [["b", "c"]]}
    asked.update(olimpbet=[], winline=[])
    assert match_refresh.prefetch_missing_books(None, cfg(express_prefetch_max=1), T)(ms) == 1  # type: ignore[arg-type]
    assert asked == {"olimpbet": ["a"], "winline": []}


def test_market_now_from_fresh_quotes(monkeypatch) -> None:
    sel = {"market": "total", "period": "regular_time", "side": "under", "line": "2.5"}
    now = T + timedelta(hours=1)
    monkeypatch.setattr(lifecycle, "latest_quotes", lambda db, mid: quotes(PRICES))
    est = lifecycle.market_now(None, "f1", sel, now)  # type: ignore[arg-type]
    assert est["bookmakers"] == 3 and 58 < est["probabilityPct"] < 60
    monkeypatch.setattr(lifecycle, "latest_quotes", lambda db, mid: quotes(PRICES, fetched=T - timedelta(hours=3)))
    assert lifecycle.market_now(None, "f1", sel, now)["probabilityPct"] is None  # старше 3 ч — оценки нет


def test_market_text_keeps_selection_estimate_apart() -> None:
    leg = {"market": {"probabilityPct": 52.6, "at": "2026-12-12T02:05:00Z"}, "pickedBy": "market"}
    assert "52.6%" in rationale.market_text(leg, "1xBet 1.87") and "самый вероятный" in rationale.market_text(leg, "")
    leg["marketNow"] = {"probabilityPct": 49.7, "at": "2026-12-12T13:30:00Z"}
    text = rationale.market_text(leg, "1xBet 2.02")
    assert "49.7%" in text and "при выборе — 52.6%" in text and "12.12 18:30" in text
    leg["marketNow"] = {"probabilityPct": None, "at": "2026-12-12T13:30:00Z"}
    text = rationale.market_text(leg, "1xBet 2.02")
    assert "При выборе (12.12 07:05)" in text and "новее оценки нет" in text
    leg = {"market": {"probabilityPct": 55.0}, "pickedBy": "experts"}
    assert "по мнениям экспертов" in rationale.market_text(leg, "") and "самый вероятный по рынку исход матча" not in \
        rationale.market_text(leg, "")
    # текст события для карточки матча и вывода — по текущей оценке
    full = {"oddsQuote": {"bookmaker": "1xBet.kz"}, "odds": 2.02, "oddsCompare": [],
            "market": {"bookmakers": 3, "probabilityPct": 52.6, "minPct": 52.0, "maxPct": 53.0},
            "marketNow": {"bookmakers": 3, "probabilityPct": 49.7, "minPct": 49.0, "maxPct": 50.1}}
    assert "49.7%" in ex.leg_reasoning(full)


def test_shadow_prefers_pairs_where_both_events_are_likely() -> None:
    """Теневой вариант both55: пара 0.72 × 0.50 (36%) уступает паре 0.58 × 0.58 (33.6%), если у обоих событий ≥55%."""
    cands = [cand("m1", {"1xBet": "1.40"}, prob=0.72), cand("m2", {"1xBet": "1.95"}, prob=0.50),
             cand("m3", {"1xBet": "1.66"}, prob=0.58), cand("m4", {"1xBet": "1.66"}, prob=0.58)]
    s = cfg(express_min_total_odds=2.5, express_build_min_total_odds=2.5, express_fallback_min_total_odds=0)
    [base] = ex.choose_expresses(cands, s)
    [strong] = ex.choose_expresses(cands, s, min_leg_prob=0.55)
    assert {c.match.id for c in base} == {"m1", "m2"} and {c.match.id for c in strong} == {"m3", "m4"}
    # таких пар нет — обычный выбор
    [fallback] = ex.choose_expresses(cands[:2] + cands[3:], s, min_leg_prob=0.55)
    assert {c.match.id for c in fallback} == {"m1", "m2"}
