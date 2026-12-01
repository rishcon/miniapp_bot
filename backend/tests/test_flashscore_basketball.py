"""Баскетбол из Flashscore (синтетические данные в формате HAR 01.12.2026): Единая лига ВТБ, четверти,
овертайм, рынки «матч с овертаймом» и «основное время»."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Match
from app.models.football import FootballMatch, MatchTeamStat
from app.services import flashscore_network as net
from app.services import flashscore_sync as fs
from tests.test_flashscore_network import settings as fs_settings

NOW = datetime(2035, 2, 10, 12, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86400
HDR = ("ZA÷РОССИЯ: Единая лига ВТБ¬ZEE÷tplVTB001¬ZB÷158¬ZY÷Россия¬ZC÷stgVTB001¬ZE÷seaVTB001¬"
       "ZL÷/basketball/russia/vtb-united-league/¬")
CSKA, ZENIT = ("bC000001", "ЦСКА", "cska-moscow"), ("bZ000001", "Зенит", "zenit-st-petersburg")
UNICS, LOKO = ("bU000001", "УНИКС", "unics-kazan"), ("bL000001", "Локомотив Кубань", "lokomotiv-kuban")


def ev(eid, ts, h, a, ab, ac, score=None, quarters=None, ot=None, regular=None):
    s = f"AA÷{eid}¬AD÷{ts}¬AB÷{ab}¬AC÷{ac}¬PX÷{h[0]}¬AE÷{h[1]}¬WU÷{h[2]}¬PY÷{a[0]}¬AF÷{a[1]}¬WV÷{a[2]}¬"
    if score:
        s += f"AG÷{score[0]}¬AH÷{score[1]}¬"
    for (kh, ka), q in zip((("BA", "BB"), ("BC", "BD"), ("BE", "BF"), ("BG", "BH")), quarters or [], strict=False):
        s += f"{kh}÷{q[0]}¬{ka}÷{q[1]}¬"
    if ot:
        s += f"BI÷{ot[0]}¬BJ÷{ot[1]}¬"
    if regular:
        s += f"AT÷{regular[0]}¬AU÷{regular[1]}¬"
    return s


RESULTS = [ev("bk000001", T - DAY, CSKA, ZENIT, "3", "10", (92, 88), [(20, 22), (25, 18), (19, 24), (20, 20)], (8, 4), (84, 84))]
FIXTURES = [ev("bk000002", T + DAY, UNICS, LOKO, "1", "1")]


def page():
    r = "SA÷3¬~" + HDR + "~" + "~".join(RESULTS) + "~A1÷¬"
    f = "SA÷3¬~" + HDR + "~" + "~".join(FIXTURES) + "~A1÷¬"
    return (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{r}`,\n}};\n"
            f"cjs.initialFeeds['fixtures'] = {{\n data: `{f}`,\n}};</script></html>")


SEASONS = {"data": {"getTournamentSeasons": {
    "requested": {"tournamentId": "seaVTB001", "tournamentTemplateId": "tplVTB001", "start": "2034", "end": "2035",
                  "isCurrent": True, "tournamentStages": {"requested": {"id": "stgVTB001", "leagueNames": {
                      "country": "Россия", "tournament": "Единая лига ВТБ"}}}}, "other": []}}}
SUMMARY = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "stats": [{"values": [{"type": "total_rebounds", "name": "Всего подборов", "label": "41", "value": "41"}]}]},
    {"id": "epA", "type": {"side": "AWAY"}, "stats": [{"values": [{"type": "total_rebounds", "name": "Всего подборов", "label": "35", "value": "35"}]}]}]}}}
LINEUP = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "name": "ЦСКА", "lineup": {"players": [{"id": "p1", "listName": "Шенгелия", "number": "23"}],
     "formation": None, "groups": [{"groupType": "STARTERS", "playerIds": ["p1"]}], "coaches": {"players": []}, "usedSubstitutions": []}}]}}}
MISSING = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "lineup": {"missingPlayers": [], "unsureMissingPlayers": []}}]}}}
FORM = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "table": {"rows": [{"values": [{"label": "1."}]}], "tournamentStage": {"id": "stgVTB001"}},
     "participants": [{"participant": {"id": "bU000001", "lastEvents": []}}]},
    {"id": "epA", "type": {"side": "AWAY"}, "table": {"rows": [{"values": [{"label": "4."}]}], "tournamentStage": {"id": "stgVTB001"}},
     "participants": [{"participant": {"id": "bL000001", "lastEvents": []}}]}]}}}


def odds_body():
    groups = []
    for bid in (471, 547, 1291):
        groups += [
            {"bookmakerId": bid, "bettingType": "HOME_AWAY", "bettingScope": "FULL_TIME_OVER_TIME", "odds": [
                {"eventParticipantId": "epH", "value": "1.55", "active": True}, {"eventParticipantId": "epA", "value": "2.45", "active": True}]},
            {"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FULL_TIME_OVER_TIME", "odds": [
                {"selection": "OVER", "handicap": {"value": "160.5"}, "value": "1.90", "active": True},
                {"selection": "UNDER", "handicap": {"value": "160.5"}, "value": "1.90", "active": True}]},
            {"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FULL_TIME", "odds": [
                {"selection": "OVER", "handicap": {"value": "158.5"}, "value": "1.88", "active": True},
                {"selection": "UNDER", "handicap": {"value": "158.5"}, "value": "1.92", "active": True}]},
            {"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FIRST_QUARTER", "odds": [
                {"selection": "OVER", "handicap": {"value": "40.5"}, "value": "1.85", "active": True},
                {"selection": "UNDER", "handicap": {"value": "40.5"}, "value": "1.95", "active": True}]},
        ]
    names = {471: "1xBet.kz", 547: "Fonbet.kz", 1291: "Oinabet"}
    return {"data": {"findOddsByEventId": {"settings": {"bookmakers": [{"bookmaker": {"id": b, "name": n}} for b, n in names.items()]},
                                           "odds": groups}}}


class Fake:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        assert "flashscore.ninja" not in request.url.host
        if request.url.host == "static.flashscore.com":
            return httpx.Response(200, content=b"PNG")
        if path.endswith("pq_graphql"):
            h = request.url.params["_hash"]
            assert h not in ("dplie", "dtsce", "epmsse", "epmsd"), h
            body = {"lph": SEASONS, "dsos2": SUMMARY, "dlie2": LINEUP, "dmpe2": MISSING, "dsof": FORM, "oce": odds_body()}[h]
            return httpx.Response(200, text=json.dumps(body))
        pages = {"/basketball/": '<a href="/basketball/russia/">Россия</a>',
                 "/basketball/russia/": ('<a href="/basketball/russia/super-league/">Суперлига</a>'
                                         '<a href="/basketball/russia/vtb-united-league/">Единая лига ВТБ</a>'),
                 "/basketball/russia/vtb-united-league/": page()}
        if path in pages:
            return httpx.Response(200, text=pages[path])
        assert not path.startswith(("/football/", "/hockey/", "/tennis/")), path
        return httpx.Response(404, text="not found")


def test_vtb_cycle_quarters_overtime_odds_and_settlement() -> None:
    from app.services.lifecycle import _score
    from app.services.odds import latest_quotes

    s = fs_settings()
    assert s.flashscore_for("basketball") and not s.api_sports_enabled_for("basketball")
    fake = Fake()
    with SessionLocal() as db:
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["bk-vtb-united-league"], history=False, client=c)
        assert rep.blocked == []
        assert net.page_link(db, "bk-vtb-united-league").external_id == "/basketball/russia/vtb-united-league/"

        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "bk000001"))
        assert fm.ht_home is None and fm.extra["periods"][0] == [20, 22] and fm.extra["regular"] == [84, 84]
        card = db.get(Match, "fs-basketball-bk000001")
        assert card.sport == "basketball" and card.payload["score"] == "92:88"
        labels = [p["label"] for p in card.payload["periodScores"]]
        assert labels == ["1-я четверть", "2-я четверть", "3-я четверть", "4-я четверть", "Овертайм", "Основное время"]
        assert _score(card, "regular_time") == (84, 84)  # основное время — по четвертям
        assert _score(card, "match") == (92, 88)  # «матч с овертаймом» — итоговый счёт
        stat = db.scalar(select(MatchTeamStat).where(MatchTeamStat.football_match_id == fm.id))
        assert stat.stat_key == "total_rebounds" and float(stat.home_value) == 41

        up = db.get(Match, "fs-basketball-bk000002")
        quotes = [q for q in latest_quotes(db, up.id) if q.bookmaker == "1xBet.kz"]
        sel = {(q.market, q.period, q.line) for q in quotes if q.selectable}
        assert ("win", "match", None) in sel and ("total", "match", Decimal("160.5")) in sel
        assert ("total", "regular_time", Decimal("158.5")) in sel
        assert not any(q.period == "first_quarter" and q.selectable for q in quotes)  # четверти — только для показа
        details = fs.football_details(db, card)
        assert details["sport"] == "basketball" and details["metrics"] == {"home": None, "away": None}


def test_basketball_odds_mapping() -> None:
    from app.services.flashscore_odds import bet_id

    assert bet_id("HOME_AWAY", "FULL_TIME_OVER_TIME", "basketball") == "fs:ml:ot"
    assert bet_id("OVER_UNDER", "FULL_TIME", "basketball") == "fs:ou:ft"
    assert bet_id("OVER_UNDER", "FIRST_QUARTER", "basketball") == "fs:ou:1q"
    assert bet_id("HOME_AWAY", "FULL_TIME", "hockey") is None  # в хоккее HOME_AWAY — возврат при ничьей, не переносится
    assert Decimal("160.5") % 1 == Decimal("0.5")


def test_manual_pages_override_wrong_auto_link() -> None:
    from app.services import entity_matching as em

    with SessionLocal() as db:
        em.set_link(db, "flashscore", "competition_page", "bk-eurobasket-women",
                    "/basketball/europe/small-countries-european-championship-women/", "probable", sport="basketball")
        db.commit()
        net.ensure_manual_pages(db)
        link = net.page_link(db, "bk-eurobasket-women")
        assert link.external_id == "/basketball/europe/eurobasket-women/" and link.status == "manual"
        assert net.page_link(db, "bk-americup-men").external_id == "/basketball/world/americup/"


def test_odds_table_lists_all_markets_and_bookmakers() -> None:
    from app.services.odds import odds_table

    s = fs_settings()
    with SessionLocal() as db:
        with net.make_client(db, s, transport=httpx.MockTransport(Fake()), sleep=lambda _: None) as c:
            net.run_cycle(db, s, NOW, competition_ids=["bk-vtb-united-league"], history=False, client=c)
        t = odds_table(db, db.get(Match, "fs-basketball-bk000002"))
    assert t["available"] and t["bookmakers"][0] == "1xBet.kz" and set(t["bookmakers"]) == {"1xBet.kz", "Fonbet.kz", "Oinabet"}
    titles = [m["title"] for m in t["markets"]]
    assert titles[0].startswith("Тотал · Основное время") or titles[0].startswith("Исход")
    win = next(m for m in t["markets"] if m["id"] == "win:match")
    assert [r["label"] for r in win["rows"]] == ["П1 · УНИКС", "П2 · Локомотив Кубань"]
    assert win["rows"][0]["quotes"] == {"1xBet.kz": 1.55, "Fonbet.kz": 1.55, "Oinabet": 1.55}
    assert any(m["id"] == "total:first_quarter" for m in t["markets"])  # четверти показываются, хоть и не в экспресс
