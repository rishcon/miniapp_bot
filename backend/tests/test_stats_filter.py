"""Статистика против исхода (11.12.2026): доводы по индивидуальному тоталу и «обе забьют», отсев исходов,
против которых явно цифры команд, и «один автор — один голос» у мнений экспертов."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.services import rationale
from app.services.express import Candidate, stats_filter
from app.services.experts import unique_tips
from app.services.odds import MarketView, Quote
from tests.test_book_totals import T
from tests.test_flashscore_odds import settings


def recent(*scores: str) -> list[dict]:
    return [{"score": s, "outcome": "W"} for s in scores]


BAYER = recent("3:1", "4:5", "2:1", "2:0", "4:0")  # 15 голов в 5 матчах — с позиции команды
BESIKTAS = recent("6:2", "1:1", "2:1", "4:2", "3:0")  # пропускает 1.2 за игру
LEAKY = recent("1:3", "0:4", "2:3", "1:3", "0:2")  # пропускает 3.0 за игру


def card(a_recent: list[dict], b_recent: list[dict]) -> dict:
    return {"participantA": "Байер", "participantB": "Бешикташ", "sport": "football",
            "recentA": a_recent, "recentB": b_recent}


def leg(market: str, side: str, line: float | None) -> dict:
    return {"participantA": "Байер", "participantB": "Бешикташ", "sport": "football",
            "selection": {"market": market, "period": "regular_time", "side": side, "line": line}}


def by_kind(points: list[dict]) -> dict[str, dict]:
    return {p["kind"]: p for p in points}


def test_individual_total_points() -> None:
    pts = by_kind(rationale.build(card(BAYER, BESIKTAS), leg("individual_total", "home_under", 2.5)))
    assert pts["attack"]["stance"] == "against"
    assert "15 гола в 5 последних матчах (3.0 за игру)" in pts["attack"]["text"]
    assert pts["defence"]["stance"] == "for"  # соперник пропускает мало — довод «за» меньше
    assert rationale.stats_against(list(pts.values())) == []  # есть «за» по цифрам — исход можно брать

    pts = rationale.build(card(BAYER, LEAKY), leg("individual_total", "home_under", 2.5))
    assert rationale.stats_against(pts)  # и атака, и оборона соперника против «меньше»
    over = by_kind(rationale.build(card(BAYER, LEAKY), leg("individual_total", "home_over", 2.5)))
    assert over["attack"]["stance"] == "for" and over["defence"]["stance"] == "for"


def test_btts_point() -> None:
    yes = by_kind(rationale.build(card(BAYER, BESIKTAS), leg("btts", "yes", None)))["btts"]
    assert yes["stance"] == "for"  # обе команды забивают почти всегда
    no = rationale.build(card(BAYER, BESIKTAS), leg("btts", "no", None))
    assert rationale.stats_against(no)
    dry = recent("0:0", "1:0", "0:1", "0:0", "1:0")
    assert by_kind(rationale.build(card(dry, dry), leg("btts", "yes", None)))["btts"]["stance"] == "against"


def cand_with(payload: dict, market: str, side: str, line: str | None) -> Candidate:
    quote = Quote(bookmaker="1xBet.kz", market=market, period="regular_time", side=side,
                  line=Decimal(line) if line else None, value=Decimal("1.80"), selectable=True, fetched_at=T,
                  source_updated_at=None, provider_label="", provider="flashscore")
    match = SimpleNamespace(id=f"m-{side}", sport="football", competition_id="c", start_time=T, payload=payload)
    view = MarketView(market, "regular_time", side, quote.line, [0.56, 0.56, 0.56])
    return Candidate(match, quote, view, (quote,))  # type: ignore[arg-type]


def test_stats_filter_removes_contradicting_pick() -> None:
    keep = cand_with(card(BAYER, BESIKTAS), "individual_total", "home_under", "2.5")
    drop = cand_with(card(BAYER, LEAKY), "individual_total", "home_under", "2.5")
    cands = [keep, drop]
    rejected = stats_filter(cands, settings(express_stats_filter=True))
    assert cands == [keep]
    assert len(rejected) == 1 and rejected[0]["reasons"][0].startswith("Статистика против: Атака: Байер")
    cands = [keep, drop]
    assert stats_filter(cands, settings(express_stats_filter=False)) == [] and len(cands) == 2


def tip(site: str, author: str, sel: dict | None, ext: str, pick: str = "ИТМ1(2,5)") -> SimpleNamespace:
    return SimpleNamespace(match_id="m1", site=site, author=author, selection=sel, pick_raw=pick, external_id=ext)


def test_one_author_one_vote() -> None:
    sel = {"market": "individual_total", "period": "regular_time", "side": "home_under", "line": "2.5"}
    tips = [tip("legalbet", "Евгений Моравский", sel, "a"), tip("legalbet", "евгений  моравский", sel, "b"),
            tip("legalbet", "Евгений Моравский", {**sel, "side": "home_over"}, "c"),  # другая ставка — свой голос
            tip("vprognoze", "Евгений Моравский", sel, "d"),  # другой сайт — свой голос
            tip("legalbet", "", None, "e", "угловые ТБ 9.5"), tip("legalbet", "", None, "f", "угловые ТБ 9.5")]
    assert [t.external_id for t in unique_tips(tips)] == ["a", "c", "d", "e", "f"]  # без автора — не склеиваются


def test_author_vote_one_per_match() -> None:
    """Один автор — один голос на матч: «больше 2.5» и «больше 3» одного автора — один голос «за»."""
    from app.services.experts import author_vote

    assert author_vote(["for", "for"]) == "for"
    assert author_vote(["for", None, "neutral"]) == "for"
    assert author_vote(["against", "against"]) == "against"
    assert author_vote(["for", "against"]) == "neutral"
    assert author_vote([None, None]) is None
