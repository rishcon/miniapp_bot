"""Учёт ИИ-проверки кандидатов: категории, вероятность рынка и сводка."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.models import PickCheck
from app.services.odds import Quote
from app.services.precheck_audit import _pick, category, parse_key, summarize

T = datetime(2026, 12, 1, tzinfo=timezone.utc)


def check(verdict: str = "keep", findings: list | None = None) -> PickCheck:
    return PickCheck(match_id="m", selection_key="win:regular_time:home:", status="ok", verdict=verdict,
                     findings=findings or [])


def q(book: str, side: str, value: str) -> Quote:
    return Quote(bookmaker=book, market="win", period="regular_time", side=side, line=None, value=Decimal(value),
                 selectable=True, fetched_at=T, source_updated_at=None, provider_label=side, provider="flashscore")


def test_category_uses_fresh_findings_only() -> None:
    assert category(check("veto")) == "veto"
    assert category(check(findings=[{"impact": "against", "stale": True}])) == "none"  # давний факт не считается
    assert category(check(findings=[{"impact": "for"}, {"impact": "against"}])) == "against"
    assert category(check(findings=[{"impact": "for"}])) == "for"
    assert category(check()) == "none"


def test_parse_key_and_market_probability() -> None:
    assert parse_key("total:regular_time:over:2.5") == {"market": "total", "period": "regular_time", "side": "over",
                                                         "line": Decimal("2.5")}
    quotes = [q(b, s, v) for b in ("1xBet", "Fonbet", "Oinabet")
              for s, v in (("home", "2.00"), ("draw", "3.50"), ("away", "3.80"))]
    odds, prob = _pick(quotes, parse_key("win:regular_time:home:"))
    assert odds == 2.0
    assert abs(prob - (0.5 / (0.5 + 1 / 3.5 + 1 / 3.8))) < 1e-9


def test_summary_rate_expected_and_odds_move() -> None:
    rows = [
        {"category": "for", "result": "won", "probAtCheck": 0.6, "move": -0.05},
        {"category": "for", "result": "lost", "probAtCheck": 0.5, "move": 0.02},
        {"category": "for", "result": "pending", "probAtCheck": 0.55, "move": None},
        {"category": "veto", "result": "lost", "probAtCheck": 0.6, "move": 0.1},
    ]
    s = summarize(rows)
    assert s["for"]["checks"] == 3 and s["for"]["settled"] == 2 and s["for"]["rate"] == 0.5
    assert s["for"]["expected"] == 0.55 and s["for"]["avgMove"] == -0.015
    assert s["for"]["shortened"] == 1 and s["for"]["drifted"] == 1
    assert s["veto"]["won"] == 0 and s["none"]["checks"] == 0
