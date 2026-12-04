"""Winline (регион RU во Flashscore) и выбор лучшего коэффициента среди 1xBet и Winline."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.db import SessionLocal
from app.providers.flashscore.client import FlashscoreClient, merge_odds
from app.providers.flashscore.har_importer import Document
from app.services import flashscore_sync as fs
from app.services.express import best_candidate
from app.services.odds import Quote
from tests.test_flashscore_odds import settings

T = datetime(2026, 12, 2, tzinfo=timezone.utc)


def oce(book_id: int, name: str, values: tuple[str, str, str]) -> dict:
    return {"data": {"findOddsByEventId": {
        "settings": {"bookmakers": [{"bookmaker": {"id": book_id, "name": name}}]},
        "odds": [{"bookmakerId": book_id, "bettingType": "HOME_DRAW_AWAY", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "pA", "value": values[0], "opening": values[0], "active": True},
            {"eventParticipantId": None, "value": values[1], "opening": values[1], "active": True},
            {"eventParticipantId": "pB", "value": values[2], "opening": values[2], "active": True}]}]}}}


def test_merge_adds_other_region_bookmakers_without_duplicates() -> None:
    base = oce(471, "1xBet.kz", ("1.80", "3.6", "4.2"))
    extra = oce(454, "Winline.ru", ("1.90", "3.5", "4.0"))
    extra["data"]["findOddsByEventId"]["odds"].append(oce(471, "1xBet.kz", ("9", "9", "9"))["data"]["findOddsByEventId"]["odds"][0])
    merge_odds(base, extra)
    root = base["data"]["findOddsByEventId"]
    assert [g["bookmakerId"] for g in root["odds"]] == [471, 454]
    assert [b["bookmaker"]["id"] for b in root["settings"]["bookmakers"]] == [471, 454]


def _client(handler) -> FlashscoreClient:
    return FlashscoreClient(site_url="https://fs.test", graphql_url="https://gql.test", project_id="46",
                            permission="тест", enabled=True, interval_sec=0, max_requests=10,
                            extra_odds_geos=(("RU", "RU-MOW"),), transport=httpx.MockTransport(handler),
                            sleep=lambda _: None)


def test_client_merges_regions_and_marks_failed_region() -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        geo = request.url.params["geoIpCode"]
        body = oce(471, "1xBet.kz", ("1.80", "3.6", "4.2")) if geo == "KZ" else oce(454, "Winline.ru", ("1.90", "3.5", "4.0"))
        return httpx.Response(200, json=body)

    with _client(ok) as c:
        doc = c.odds("EV1")
        assert c.requests == 2 and "_partialGeos" not in doc.data
        assert {g["bookmakerId"] for g in doc.data["data"]["findOddsByEventId"]["odds"]} == {471, 454}

    def ru_fails(request: httpx.Request) -> httpx.Response:
        if request.url.params["geoIpCode"] == "RU":
            return httpx.Response(500, text="err")
        return httpx.Response(200, json=oce(471, "1xBet.kz", ("1.80", "3.6", "4.2")))

    with _client(ru_fails) as c:
        doc = c.odds("EV1")
        assert doc is not None and doc.data["_partialGeos"] == ["RU"]


def test_failed_region_keeps_previous_quotes_present(monkeypatch) -> None:
    def odds_match(ctx, doc):
        return fs._ensure_event(ctx, doc.ref or "", doc.fetched_at), {"pA": "home", "pB": "away"}

    monkeypatch.setattr(fs, "_odds_match", odds_match)
    full = oce(471, "1xBet.kz", ("1.80", "3.6", "4.2"))
    merge_odds(full, oce(454, "Winline.ru", ("1.90", "3.5", "4.0")))
    partial = oce(471, "1xBet.kz", ("1.75", "3.6", "4.3"))
    partial["_partialGeos"] = ["RU"]
    with SessionLocal() as db:
        for i, data in enumerate((full, partial)):
            doc = Document("graphql", "odds", "https://example/odds", {"_hash": "oce", "eventId": "WL1"},
                           T + timedelta(minutes=i), 200, json.dumps(data), data=data, ref="WL1")
            fs.import_documents(db, [doc], source_file=None, kind="test_import", refresh=False)
        fm = fs.fm_by_external(db, "WL1")
        books = {k[0] for k in fm.details["oddsLast"]["keys"]}
        assert books == {471, 454}  # Winline не снят: его запрос не удался, а не котировка исчезла
        db.rollback()


def q(book: str, side: str, value: str) -> Quote:
    return Quote(bookmaker=book, market="win", period="regular_time", side=side, line=None, value=Decimal(value),
                 selectable=True, fetched_at=T, source_updated_at=None, provider_label=side, provider="flashscore")


def test_best_candidate_takes_highest_odds_among_preferred() -> None:
    prices = {"1xBet.kz": ("1.80", "3.6", "4.2"), "Winline.ru": ("1.90", "3.5", "4.0"),
              "Fonbet.kz": ("2.00", "3.4", "3.9"), "Oinabet": ("1.85", "3.5", "4.1")}
    quotes = [q(b, s, v) for b, vals in prices.items() for s, v in zip(("home", "draw", "away"), vals)]
    from types import SimpleNamespace

    match = SimpleNamespace(id="m1", start_time=T + timedelta(hours=10), sport="football")
    cand = best_candidate(match, quotes, settings(odds_bookmakers=["1xBet", "Winline"]))
    # Fonbet даёт 2.00, но не входит в предпочтительные: лучший среди 1xBet и Winline — Winline 1.90
    assert cand.quote.bookmaker == "Winline.ru" and cand.odds == Decimal("1.90")
    assert [(x.bookmaker, x.value) for x in cand.compare] == [("Winline.ru", Decimal("1.90")), ("1xBet.kz", Decimal("1.80"))]
    assert cand.view.bookmakers == 4  # вероятность — по всем конторам


def test_recheck_moves_to_better_bookmaker_instead_of_cancelling(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.services import lifecycle

    leg = {"odds": 1.90, "selection": {"market": "win", "period": "regular_time", "side": "home", "line": None,
                                       "bookmaker": "Winline.ru"},
           "oddsQuote": {"bookmaker": "Winline.ru", "fetchedAt": T.isoformat()}}
    # Winline снял котировку, у 1xBet она осталась
    monkeypatch.setattr(lifecycle, "latest_quotes", lambda db, mid: [q("1xBet.kz", "home", "1.82"), q("Fonbet.kz", "home", "2.1")])
    s = settings(odds_bookmakers=["1xBet", "Winline"])
    out, notes = lifecycle._check_quote(None, SimpleNamespace(id="m1"), dict(leg), s, T + timedelta(minutes=1))
    assert out.get("status") != "cancelled" and out["bookmakerMissing"] is True
    assert [(e["bookmaker"], e["odds"]) for e in out["oddsCompare"]] == [("1xBet.kz", 1.82)]
    # контора выбирается для всего экспресса: у Winline комбинация недоступна → весь экспресс у 1xBet
    out.update(matchId="m1", status="preliminary", participantA="A", participantB="B",
               startTimeIso=(T + timedelta(minutes=30)).isoformat())
    notes = lifecycle.rebalance_bookmaker([out], s, T + timedelta(minutes=1))
    assert out["selection"]["bookmaker"] == "1xBet.kz" and out["odds"] == 1.82
    assert "у 1xBet: 1.82" in notes[0] and "недоступна" in notes[0]


def test_winline_ru_inactive_quotes_dropped_and_excluded() -> None:
    """Winline.ru во Flashscore приходит с active=false и заморожен (04.12.2026): не используется."""
    from app.config import get_settings
    from app.models.football import OddsOpenLatest
    from app.services.flashscore_odds import current_quotes, presence_key

    with SessionLocal() as db:
        from tests.test_flashscore_odds import make_match

        fm = make_match(db, "WLACT", T + timedelta(hours=10))
        rows = [(454, "Winline.ru", False), (471, "1xBet.kz", True)]
        for bid, name, active in rows:
            db.add(OddsOpenLatest(football_match_id=fm.id, source="flashscore", bookmaker_id=bid, bookmaker=name,
                                  market="HOME_DRAW_AWAY", scope="FULL_TIME", selection="home", line=None, opening=1.9,
                                  latest=1.9, active=active, result=None, fetched_at=T))
        fm.details = {"oddsLast": {"fetchedAt": T.isoformat(), "keys": [
            presence_key(bid, "HOME_DRAW_AWAY", "FULL_TIME", "home", None) for bid, _, _ in rows]}}
        db.flush()
        odds, _ = current_quotes(db, fm)
        assert [o.bookmaker for o in odds] == ["1xBet.kz"]
        db.rollback()
    s = get_settings()
    assert not s.bookmaker_allowed("Winline.ru") and s.bookmaker_allowed("Winline.kz")
    assert s.flashscore_extra_odds_geo_list == ()


def test_volleyball_needs_two_bookmakers_others_three() -> None:
    from types import SimpleNamespace

    quotes = [q(b, s, v) for b, vals in {"1xBet.kz": ("1.80", "3.6", "4.2"), "Olimpbet": ("1.85", "3.5", "4.1")}.items()
              for s, v in zip(("home", "draw", "away"), vals)]
    vb = [Quote(bookmaker=x.bookmaker, market="win", period="match", side=x.side, line=None, value=x.value,
                selectable=True, fetched_at=T, source_updated_at=None, provider_label=x.side, provider="flashscore")
          for x in quotes if x.side != "draw"]
    s = settings(odds_bookmakers=["1xBet", "Winline", "Olimpbet"], express_min_bookmakers=3,
                 express_min_bookmakers_by_sport="volleyball:2")
    t0 = T + timedelta(hours=10)
    assert best_candidate(SimpleNamespace(id="f", start_time=t0, sport="football"), quotes, s) is None
    cand = best_candidate(SimpleNamespace(id="v", start_time=t0, sport="volleyball"), vb, s)
    assert cand is not None and cand.view.bookmakers == 2 and cand.quote.bookmaker == "Olimpbet"


def test_min_bookmakers_by_competition_overrides_sport() -> None:
    s = settings(express_min_bookmakers=3, express_min_bookmakers_by_sport="volleyball:2,hk-nhl:2")
    assert s.min_bookmakers_for("hockey", "hk-nhl") == 2
    assert s.min_bookmakers_for("hockey", "hk-khl") == 3
    assert s.min_bookmakers_for("volleyball", None) == 2
    assert s.min_bookmakers_for("football", "fb-eng-premier-league") == 3
