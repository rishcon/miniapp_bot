"""Сомнения перед матчем (25.12.2026): сравнение кэфа со сборкой, мнения экспертов против, кнопка «Заменить событие»
и теневые варианты «все исходы матча», «убирать при новостях», «убирать при сомнениях»."""

from __future__ import annotations

from types import SimpleNamespace

from app.bot.main import notification_keyboard
from app.services import experts, lifecycle, messages, track_record as tr
from app.services import express as ex
from tests.test_book_totals import T, cand
from tests.test_express_format import cfg

SEL = {"market": "total", "period": "regular_time", "side": "under", "line": 5.5}


def leg(mid: str = "m1", odds: float = 1.75, **kw) -> dict:
    return {"matchId": mid, "participantA": "Барыс", "participantB": "Трактор", "sport": "hockey", "odds": odds,
            "outcomeText": "Тотал меньше (5.5)", "status": "preliminary", "startTimeIso": "2026-12-25T14:30:00Z",
            "selection": SEL, "market": {"probabilityPct": 51.3}, **kw}


def against(n: int, total: int, support: int = 0, stance: str = "neutral") -> dict:
    return {"experts": {"stance": stance, "support": support, "against": n, "total": total, "ai": None}}


def test_odds_are_compared_with_build_not_with_manual_refresh() -> None:
    versions = [SimpleNamespace(payload={"legs": [leg(odds=o)]}) for o in (1.86, 1.75, 1.75)]
    base = lifecycle.build_base(versions)
    assert base["legs"][0]["odds"] == 1.86
    r = lifecycle.prematch_review(base["legs"][0], leg(), True, "hockey", T)
    assert r["pros"][0]["text"].startswith("Кэф со сборки снизился 1.86 → 1.75") and r["doubt"] is False
    # событие заменили — сравнение с кэфами на момент замены
    swapped = versions + [SimpleNamespace(payload={"legs": [leg("m2", 1.60)]}), SimpleNamespace(payload={"legs": [leg("m2", 1.50)]})]
    assert lifecycle.build_base(swapped)["legs"][0]["odds"] == 1.60


def test_experts_against_is_a_warning_and_a_doubt() -> None:
    r = lifecycle.prematch_review(leg(), leg(**against(2, 4)), True, "hockey", T)
    assert r["cons"][0]["text"] == "Эксперты: против ставки 2 из 4 прогнозов, за — 0." and r["doubt"] is True
    assert not lifecycle.leg_doubt(leg(**against(1, 1)))  # одно мнение — не повод
    assert not lifecycle.leg_doubt(leg(**against(2, 5, support=3)))
    assert lifecycle.leg_doubt(leg(precheck={"verdict": "veto"}))
    assert not lifecycle.leg_doubt(leg(precheck={"verdict": "veto"}) | {"status": "cancelled"})


def test_compatible_line_is_not_shown_as_against() -> None:
    """«Больше 4.5» и «меньше 5.5» могут пройти вместе — это не мнение против."""
    text = "Команды играют открыто и много забивают, поэтому ждём результативный матч без сухих периодов и пауз."
    tips = [{"direction": "over", "pick": f"Тотал больше ({x})", "text": text,
             "selection": {**SEL, "side": "over", "line": str(x)}} for x in (4.5, 5.5)]
    card = {"experts": {"groups": [{"key": "over", "label": "Тотал больше", "count": 4}], "tips": tips}}
    points = experts.leg_points(card, leg(**against(2, 4)))
    assert points[0]["text"] == "Эксперты: за ставку 0, против 2 из 4 прогнозов на тотал (остальные с ней совместимы)."
    assert points[0]["stance"] == "against"
    quote = next(p for p in points if p["kind"] == "expert")
    assert "Тотал больше (5.5)" in quote["text"]


def test_message_link_and_keyboard_offer_replacement() -> None:
    link = lifecycle.replace_link("https://x.example/", "exp-2026-12-25-1", "m1")
    assert link == "https://x.example/?replace=exp-2026-12-25-1&leg=m1"
    rows = notification_keyboard(link).inline_keyboard
    assert [r[0].text for r in rows] == ["Заменить событие", "Открыть приложение"]
    assert rows[0][0].web_app.url == link and rows[1][0].web_app.url == "https://x.example/"
    assert len(notification_keyboard("https://x.example/").inline_keyboard) == 1

    report = SimpleNamespace(title="Экспресс №1", date="2026-12-25")
    new = {"totalOdds": 1.75, "status": "preliminary", "legs": [leg(**against(2, 4))]}
    text = messages.rechecked(report, new, new, "Asia/Almaty", {"m1": ["Эксперты: против ставки 2 из 4 прогнозов, за — 0."]},
                              [], replace=(new["legs"][0], True))
    assert "Итог: эксперты против — событие 1." in text and "❗ Эксперты: против ставки 2 из 4" in text
    assert "Можно заменить «Барыс — Трактор» до 19:30 — кнопка ниже." in text
    none = messages.rechecked(report, new, new, "Asia/Almaty", {}, [], replace=(new["legs"][0], False))
    assert "Подходящей замены для «Барыс — Трактор» сейчас нет." in none


def test_prematch_shadow_keeps_replaces_or_skips() -> None:
    calm, doubt = leg("a", 1.40), leg("b", 1.80, **against(2, 3))
    same = lifecycle.prematch_shadow([calm, leg("b", 1.80)], None)
    assert same["variant"] == same["base"]
    option = {"key": "c|win|match|home|", "odds": 1.90, "total": 2.60, "sport": "basketball", "probabilityPct": 52.0}
    swapped = lifecycle.prematch_shadow([calm, doubt], {"options": [option]})
    assert [x["matchId"] for x in swapped["variant"]] == ["a", "c"] and swapped["variant"][1]["line"] is None
    assert round(swapped["variant"][0]["odds"] * swapped["variant"][1]["odds"], 2) == 2.60
    assert lifecycle.prematch_shadow([calm, doubt], {"options": []})["variant"] == []  # замены нет — пропуск


def test_wide_pool_finds_pair_hidden_by_one_outcome_per_match() -> None:
    """Самый вероятный исход матча m2 не даёт пары от 2.50, второй его исход — даёт, и он вероятнее «монетки» m3."""
    a, b1 = cand("m1", {"1xBet": "1.40"}, prob=0.72), cand("m2", {"1xBet": "1.40"}, prob=0.71)
    b2, coin = cand("m2", {"1xBet": "1.80"}, prob=0.56), cand("m3", {"1xBet": "1.95"}, prob=0.51)
    s = cfg(express_min_total_odds=2.5, express_build_min_total_odds=2.5, express_fallback_min_total_odds=0)
    [base] = ex.choose_expresses([a, b1, coin], s)
    assert {c.match.id for c in base} == {"m1", "m3"}
    [wide] = ex.choose_expresses(ex.wide_pool([a, b1, b2, coin], s, 0, None), s)
    assert [(c.match.id, str(c.quote.value)) for c in wide] == [("m1", "1.40"), ("m2", "1.80")]
    assert ex.wide_pool([a, b1], s, 0, None) == []


def test_news_veto_shadow_marks_skipped_express() -> None:
    a, b = cand("m1", {"1xBet": "1.60"}, prob=0.60), cand("m2", {"1xBet": "1.70"}, prob=0.56)
    s = cfg(express_min_total_odds=2.5, express_build_min_total_odds=2.5, express_fallback_min_total_odds=0)
    assert ex.shadow_variants([a, b], [a, b], s, None, {}, 0, 1, {"m2"})["vetoNews"] == [[]]
    assert len(ex.shadow_variants([a, b], [a, b], s, None, {}, 0, 1, set())["vetoNews"][0]) == 2
    assert "vetoNews" not in ex.shadow_variants([a, b], [a, b], s, None, {}, 0, 1)


def test_skipped_express_counts_as_zero_in_track_record() -> None:
    lost = {"status": "lost", "expected": 0.4, "profit": -1.0}
    rows = [{"shadow": {"vetoPrematch": (lost, {1}, None, set())}},
            {"shadow": {"vetoPrematch": (lost, {1}, lost, {1})}}, {"shadow": None}]
    [v] = tr._variants(rows)
    assert v["skipped"] == 1 and v["different"] == 1
    assert (v["bot"]["profit"], v["variant"]["profit"], v["variant"]["decided"]) == (-2.0, -1.0, 1)
