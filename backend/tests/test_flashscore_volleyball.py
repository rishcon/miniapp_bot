"""Волейбол из Flashscore (синтетические данные в формате HAR 01.12.2026): партии, тотал и фора по очкам;
малые линии форы (партии или очки — не различимо) не переносятся."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Match
from app.models.football import FootballMatch
from app.services import flashscore_network as net
from app.services.flashscore_odds import bet_id
from tests.test_flashscore_network import settings as fs_settings

NOW = datetime(2036, 3, 10, 12, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86400
HDR = ("ZA÷ПОЛЬША: TAURON Liga¬ZEE÷tplPLS001¬ZB÷176¬ZY÷Польша¬ZC÷stgPLS001¬ZE÷seaPLS001¬ZL÷/volleyball/poland/tauron-liga/¬")
WAR, GDA = ("vW000001", "Проект Варшава", "projekt-warszawa"), ("vG000001", "Трефл Гданьск", "trefl-gdansk")
ZAK, RES = ("vZ000001", "ЗАКСА", "zaksa"), ("vR000001", "Ресовия", "resovia")


def ev(eid, ts, h, a, ab, ac, sets=None, points=None):
    s = f"AA÷{eid}¬AD÷{ts}¬AB÷{ab}¬AC÷{ac}¬PX÷{h[0]}¬AE÷{h[1]}¬WU÷{h[2]}¬PY÷{a[0]}¬AF÷{a[1]}¬WV÷{a[2]}¬"
    if sets:
        s += f"AG÷{sets[0]}¬AH÷{sets[1]}¬AT÷{sets[0]}¬AU÷{sets[1]}¬"
    for (kh, ka), p in zip((("BA", "BB"), ("BC", "BD"), ("BE", "BF"), ("BG", "BH"), ("BI", "BJ")), points or [], strict=False):
        s += f"{kh}÷{p[0]}¬{ka}÷{p[1]}¬"
    return s


RESULTS = [ev("vb000001", T - DAY, WAR, GDA, "3", "3", (2, 3), [(27, 25), (25, 18), (25, 27), (20, 25), (13, 15)])]
FIXTURES = [ev("vb000002", T + DAY, ZAK, RES, "1", "1")]


def page():
    r = "SA÷12¬~" + HDR + "~" + "~".join(RESULTS) + "~A1÷¬"
    f = "SA÷12¬~" + HDR + "~" + "~".join(FIXTURES) + "~A1÷¬"
    return (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{r}`,\n}};\n"
            f"cjs.initialFeeds['fixtures'] = {{\n data: `{f}`,\n}};</script></html>")


SEASONS = {"data": {"getTournamentSeasons": {
    "requested": {"tournamentId": "seaPLS001", "tournamentTemplateId": "tplPLS001", "start": "2035", "end": "2036",
                  "isCurrent": True, "tournamentStages": {"requested": {"id": "stgPLS001", "leagueNames": {
                      "country": "Польша", "tournament": "PlusLiga"}}}}, "other": []}}}
FORM = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "participants": [{"participant": {"id": "vZ000001", "lastEvents": []}}]},
    {"id": "epA", "type": {"side": "AWAY"}, "participants": [{"participant": {"id": "vR000001", "lastEvents": []}}]}]}}}


def odds_body():
    groups = []
    for bid in (471, 547, 1291):
        groups += [
            {"bookmakerId": bid, "bettingType": "HOME_AWAY", "bettingScope": "FULL_TIME", "odds": [
                {"eventParticipantId": "epH", "value": "1.60", "active": True}, {"eventParticipantId": "epA", "value": "2.30", "active": True}]},
            {"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FULL_TIME", "odds": [
                {"selection": "OVER", "handicap": {"value": "181.5"}, "value": "1.85", "active": True},
                {"selection": "UNDER", "handicap": {"value": "181.5"}, "value": "1.95", "active": True}]},
            {"bookmakerId": bid, "bettingType": "ASIAN_HANDICAP", "bettingScope": "FULL_TIME", "odds": [
                {"eventParticipantId": "epH", "handicap": {"value": "-1.5"}, "value": "2.10", "active": True},
                {"eventParticipantId": "epA", "handicap": {"value": "1.5"}, "value": "1.70", "active": True},
                {"eventParticipantId": "epH", "handicap": {"value": "-4.5"}, "value": "1.90", "active": True},
                {"eventParticipantId": "epA", "handicap": {"value": "4.5"}, "value": "1.90", "active": True}]},
            {"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FIRST_SET", "odds": [
                {"selection": "OVER", "handicap": {"value": "45.5"}, "value": "1.85", "active": True},
                {"selection": "UNDER", "handicap": {"value": "45.5"}, "value": "1.95", "active": True}]},
        ]
    names = {471: "1xBet.kz", 547: "Fonbet.kz", 1291: "Oinabet"}
    return {"data": {"findOddsByEventId": {"settings": {"bookmakers": [{"bookmaker": {"id": b, "name": n}} for b, n in names.items()]},
                                           "odds": groups}}}


class Fake:
    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert "flashscore.ninja" not in request.url.host
        if request.url.host == "static.flashscore.com":
            return httpx.Response(200, content=b"PNG")
        if path.endswith("pq_graphql"):
            h = request.url.params["_hash"]
            assert h in ("lph", "dsof", "oce"), f"у волейбола не запрашивается {h}"
            return httpx.Response(200, text=json.dumps({"lph": SEASONS, "dsof": FORM, "oce": odds_body()}[h]))
        pages = {"/volleyball/": '<a href="/volleyball/poland/">Польша</a>',
                 "/volleyball/poland/": ('<a href="/volleyball/poland/tauron-liga/">TAURON Liga</a>'
                                         '<a href="/volleyball/poland/tauron-liga-women/">TAURON Liga - Женщины</a>'),
                 "/volleyball/poland/tauron-liga/": page()}
        if path in pages:
            return httpx.Response(200, text=pages[path])
        return httpx.Response(404, text="not found")


def test_volleyball_cycle_sets_points_markets_and_settlement() -> None:
    from app.services.lifecycle import _score, settle_selection
    from app.services.odds import latest_quotes

    s = fs_settings()
    assert s.flashscore_for("volleyball") and not s.api_sports_enabled_for("volleyball")
    with SessionLocal() as db:
        with net.make_client(db, s, transport=httpx.MockTransport(Fake()), sleep=lambda _: None) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["vb-pol-top-men"], history=False, client=c)
        assert rep.blocked == []
        assert net.page_link(db, "vb-pol-top-men").external_id == "/volleyball/poland/tauron-liga/"
        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "vb000001"))
        assert fm.ht_home is None and fm.extra["sets"][4] == [13, 15]
        card = db.get(Match, "fs-volleyball-vb000001")
        assert card.payload["score"] == "2:3" and card.payload["periodScores"][0] == {"label": "1-я партия", "home": 27, "away": 25}
        assert _score(card, "match_points") == (110, 110)
        assert _score(card, "match") == (2, 3)
        assert settle_selection("handicap", "home", Decimal("1.5"), *_score(card, "match_sets")) == "won"  # 2+1,5 > 3

        up = db.get(Match, "fs-volleyball-vb000002")
        quotes = [q for q in latest_quotes(db, up.id) if q.bookmaker == "1xBet.kz"]
        sel = {(q.market, q.period, q.line) for q in quotes if q.selectable}
        assert ("win", "match", None) in sel and ("total", "match_points", Decimal("181.5")) in sel
        assert ("handicap", "match_points", Decimal("-4.5")) in sel
        # линии до ±2,5 (партии или очки — не различимо) не переносятся вовсе
        assert not any(q.market == "handicap" and abs(q.line) <= Decimal("2.5") for q in latest_quotes(db, up.id))


def test_volleyball_handicap_split_by_line() -> None:
    assert bet_id("ASIAN_HANDICAP", "FULL_TIME", "volleyball", "-1.5") is None
    assert bet_id("ASIAN_HANDICAP", "FULL_TIME", "volleyball", "11.5") == "fs:ahp:pt"
    assert bet_id("OVER_UNDER", "FIRST_SET", "volleyball", "45.5") is None


def test_api_card_merged_when_start_differs_by_an_hour_but_both_teams_match() -> None:
    """API-Sports 18:00, Flashscore 19:00 (реальный случай 01.12.2026): обе команды совпали — одна карточка."""
    from datetime import timedelta

    s = fs_settings()
    start = datetime.fromtimestamp(T + DAY, timezone.utc) - timedelta(hours=1)
    with SessionLocal() as db:
        db.add(Match(id="as-volleyball-999", sport="volleyball", competition_id="vb-pol-top-men", date=start.date().isoformat(),
                     start_time=start, status="upcoming", is_demo=False,
                     payload={"id": "as-volleyball-999", "sport": "volleyball", "participantA": "Zaksa", "participantB": "Resovia",
                              "provider": {"name": "api-sports", "homeId": 1, "awayId": 2}}))
        db.commit()
        with net.make_client(db, s, transport=httpx.MockTransport(Fake()), sleep=lambda _: None) as c:
            net.run_cycle(db, s, NOW, competition_ids=["vb-pol-top-men"], history=False, client=c)
        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "vb000002"))
        assert fm.match_id == "as-volleyball-999"
        assert db.get(Match, "fs-volleyball-vb000002") is None  # дубль не остался
