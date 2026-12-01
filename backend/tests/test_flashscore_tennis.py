"""Теннис: матч Tennis API ↔ событие Flashscore (синтетические данные в формате HAR 01.12.2026)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Match
from app.models.football import FootballMatch
from app.services import flashscore_network as net
from app.services import flashscore_tennis as ft
from tests.test_flashscore_network import settings as fs_settings

NOW = datetime(2034, 1, 5, 6, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86400
HDR = ("ZA÷ATP - ОДИНОЧНЫЙ РАЗРЯД: Adelaide (Австралия), хард¬ZEE÷tplADL01¬ZB÷3473162¬ZC÷stgADL01¬ZE÷seaADL01¬"
       "ZL÷/tennis/atp-singles/adelaide/¬ZAF÷ATP - Одиночный разряд¬")
DRAPER = ("pDRA0001", "Дрейпер Д.", "draper-jack")
MINAUR = ("pMIN0001", "Де Минор А.", "de-minaur-alex")
OTHER1, OTHER2 = ("pOTH0001", "Иванов И.", "ivanov-ivan"), ("pOTH0002", "Петров П.", "petrov-petr")


def ev(eid, ts, h, a, ab, ac, sets=None, games=None):
    s = (f"AA÷{eid}¬AD÷{ts}¬AB÷{ab}¬AC÷{ac}¬PX÷{h[0]}¬AE÷{h[1]}¬WU÷{h[2]}¬JA÷epH¬"
         f"PY÷{a[0]}¬AF÷{a[1]}¬WV÷{a[2]}¬JB÷epA¬")
    if sets:
        s += f"AG÷{sets[0]}¬AH÷{sets[1]}¬"
    for (kh, ka), g in zip((("BA", "BB"), ("BC", "BD"), ("BE", "BF")), games or [], strict=False):
        s += f"{kh}÷{g[0]}¬{ka}÷{g[1]}¬"
    return s


def page(results, fixtures):
    r = "SA÷2¬~" + HDR + "~" + "~".join(results) + "~A1÷¬"
    f = "SA÷2¬~" + HDR + "~" + "~".join(fixtures) + "~A1÷¬"
    return (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{r}`,\n}};\n"
            f"cjs.initialFeeds['fixtures'] = {{\n data: `{f}`,\n}};</script></html>")


def odds(result_home="NONE", result_away="NONE"):
    groups = []
    for bid in (471, 547, 1291):
        groups.append({"bookmakerId": bid, "bettingType": "HOME_AWAY", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "epH", "value": "2.30", "opening": "2.2", "active": True, "result": result_home},
            {"eventParticipantId": "epA", "value": "1.62", "opening": "1.7", "active": True, "result": result_away}]})
        groups.append({"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FULL_TIME", "odds": [
            {"selection": "OVER", "handicap": {"value": "22.5"}, "value": "1.90", "active": True, "result": "NONE"},
            {"selection": "UNDER", "handicap": {"value": "22.5"}, "value": "1.90", "active": True, "result": "NONE"}]})
        groups.append({"bookmakerId": bid, "bettingType": "ASIAN_HANDICAP", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "epA", "handicap": {"value": "-3.5"}, "value": "1.95", "active": True, "result": "NONE"},
            {"eventParticipantId": "epH", "handicap": {"value": "3.5"}, "value": "1.85", "active": True, "result": "NONE"}]})
    names = {471: "1xBet.kz", 547: "Fonbet.kz", 1291: "Oinabet"}
    return {"data": {"findOddsByEventId": {"settings": {"bookmakers": [{"bookmaker": {"id": b, "name": n}} for b, n in names.items()]},
                                           "odds": groups}}}


FORM = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "participants": [{"participant": {"id": "pDRA0001", "lastEvents": []}}]},
    {"id": "epA", "type": {"side": "AWAY"}, "participants": [{"participant": {"id": "pMIN0001", "lastEvents": []}}]}]}}}
SUMMARY = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "stats": []}, {"id": "epA", "type": {"side": "AWAY"}, "stats": []}]}}}


class Fake:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        # в списке Flashscore Дрейпер — хозяин, у Tennis API — второй игрок (обратный порядок)
        self.fixtures = [ev("tnADL001", T + DAY, DRAPER, MINAUR, "1", "1"), ev("tnADL002", T + DAY, OTHER1, OTHER2, "1", "1")]
        self.results: list[str] = []
        self.odds = odds()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        assert "flashscore.ninja" not in request.url.host
        if request.url.host == "static.flashscore.com":
            return httpx.Response(200, content=b"PNG")
        if path.endswith("pq_graphql"):
            h = request.url.params["_hash"]
            assert h in ("oce", "dsof", "dsos2"), f"у тенниса не запрашивается {h}"
            return httpx.Response(200, text=json.dumps({"oce": self.odds, "dsof": FORM, "dsos2": SUMMARY}[h]))
        if path == "/tennis/":
            return httpx.Response(200, text=('<a href="/tennis/atp-singles/adelaide/">Аделаида</a>'
                                             '<a href="/tennis/atp-singles/adelaide-2/">Аделаида 2</a>'
                                             '<a href="/tennis/atp-singles/brisbane/">Брисбен</a>'
                                             '<a href="/tennis/wta-singles/adelaide/">Аделаида</a>'))
        if path == "/tennis/atp-singles/adelaide/":
            return httpx.Response(200, text=page(self.results, self.fixtures))
        if path == "/tennis/atp-singles/adelaide-2/":
            return httpx.Response(200, text=page([], []))
        assert not path.startswith(("/football/", "/hockey/")), path
        return httpx.Response(404, text="not found")


def tennis_api_card(db, start: datetime) -> Match:
    m = Match(id="tn-api-ADL1", sport="tennis", competition_id="tn-atp-250", date=start.date().isoformat(),
              start_time=start, status="upcoming", is_demo=False, payload={
                  "id": "tn-api-ADL1", "sport": "tennis", "competitionId": "tn-atp-250", "tournament": "Adelaide International",
                  "participantA": "Alex de Minaur", "participantB": "Jack Draper", "tennisTour": "atp", "status": "upcoming",
                  "startTimeIso": start.isoformat().replace("+00:00", "Z"), "score": None, "periodScores": [],
                  "provider": {"name": "tennis-api", "externalId": "777", "tour": "atp", "resultType": "completed"},
                  "lineups": {"sideAName": "Alex de Minaur", "sideBName": "Jack Draper"}})
    db.add(m)
    db.commit()
    return m


def test_name_and_page_rules() -> None:
    assert ft.same_player("Alex de Minaur", "de-minaur-alex")
    assert ft.same_player("Alvaro Guillen Meza", "guillen-meza-alvaro")
    assert not ft.same_player("Alex de Minaur", "draper-jack")
    links = [("/tennis/atp-singles/adelaide/", "Аделаида"), ("/tennis/atp-singles/adelaide-2/", "Аделаида 2"),
             ("/tennis/atp-singles/australian-open/", "AO"), ("/tennis/wta-singles/adelaide/", "Аделаида")]
    assert ft.candidate_pages("Adelaide International", links, "/tennis/atp-singles/") == [
        "/tennis/atp-singles/adelaide-2/", "/tennis/atp-singles/adelaide/"]
    assert ft.candidate_pages("Australian Open", links, "/tennis/atp-singles/") == ["/tennis/atp-singles/australian-open/"]
    assert ft.russian_tournament("ATP - ОДИНОЧНЫЙ РАЗРЯД: Adelaide (Австралия), хард") == "Adelaide (Австралия)"
    assert ft.russian_tournament("ATP - ОДИНОЧНЫЙ РАЗРЯД: Открытый чемпионат Австралии (Австралия), хард") == \
        "Открытый чемпионат Австралии (Австралия)"


def test_tennis_link_odds_names_and_retirement_settlement() -> None:
    from app.services.lifecycle import leg_result
    from app.services.odds import latest_quotes

    s = fs_settings()
    assert s.flashscore_for("tennis") and "tennis" in net.network_sports(s)
    fake = Fake()
    with SessionLocal() as db:
        card = tennis_api_card(db, NOW + timedelta(days=1, hours=1))  # порядок игры: время у поставщиков различается
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["tn-atp-250"], history=False, client=c)
        assert rep.blocked == [] and rep.counts.get("tennis_linked") == 1
        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "tnADL001"))
        assert fm.match_id == card.id and fm.extra["swapped"] is True
        assert db.scalar(select(FootballMatch).where(FootballMatch.external_id == "tnADL002")).match_id is None
        assert db.get(Match, "fs-tennis-tnADL001") is None  # карточку ведёт Tennis API, дублей нет

        card = db.get(Match, card.id)
        p = card.payload
        assert p["participantA"] == "Де Минор А." and p["participantB"] == "Дрейпер Д."  # по-русски, порядок Tennis API
        assert p["participantAEn"] == "Alex de Minaur" and p["tournament"] == "Adelaide (Австралия)"
        assert p["tournamentEn"] == "Adelaide International"

        quotes = [q for q in latest_quotes(db, card.id) if q.selectable and q.bookmaker == "1xBet.kz"]
        win = {q.side: q.value for q in quotes if q.market == "win"}
        assert win == {"home": Decimal("1.62"), "away": Decimal("2.3")}  # де Минор у Flashscore — гость
        assert {q.period for q in quotes if q.market in ("total", "handicap")} == {"match_games"}
        hc = {q.side: q.line for q in quotes if q.market == "handicap"}
        assert hc == {"home": Decimal("-3.5"), "away": Decimal("3.5")}

        # повторный цикл: страница турнира уже известна — /tennis/ не запрашивается
        n = len(fake.calls)
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            net.run_cycle(db, s, NOW + timedelta(hours=2), competition_ids=["tn-atp-250"], history=False, client=c)
        assert not any(r.url.path == "/tennis/" for r in fake.calls[n:])

        # отказ Дрейпера во 2-м сете: у Flashscore «Завершен / отказ» (8), де Минор выиграл — так и рассчитано
        fake.fixtures = [ev("tnADL002", T + DAY, OTHER1, OTHER2, "1", "1")]
        fake.results = [ev("tnADL001", T + DAY, DRAPER, MINAUR, "3", "8", sets=(0, 1), games=[(4, 6), (1, 2)])]
        fake.odds = odds(result_home="LOST", result_away="WON")
        later = NOW + timedelta(days=1, hours=4)
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            net.run_cycle(db, s, later, competition_ids=["tn-atp-250"], history=False, client=c)
        card = db.get(Match, card.id)
        assert card.status == "finished" and card.payload["score"] == "1:0"
        assert card.payload["periodScores"] == [{"label": "1-й сет", "home": 6, "away": 4},
                                                {"label": "2-й сет", "home": 2, "away": 1}]
        leg = {"status": "preliminary", "selection": {"market": "win", "period": "match", "side": "home", "line": None,
                                                      "bookmaker": "1xBet.kz"}}
        assert leg_result(card, leg, db)[0] == "won"
        leg_total = {"status": "preliminary", "selection": {"market": "total", "period": "match_games", "side": "over",
                                                            "line": "22.5", "bookmaker": "1xBet.kz"}}
        # тотал источник ещё не рассчитал (NONE), а матч завершён отказом — событие ждёт, счёт не придумывается
        assert leg_result(card, leg_total, db)[0] == "pending"


def test_tennis_api_sync_keeps_russian_names() -> None:
    from app.services.tennis_sync import _merge_tennis_payload

    old = {"participantA": "Де Минор А.", "participantB": "Дрейпер Д.", "tournament": "Adelaide (Австралия)",
           "namesSource": "flashscore", "participantALogoUrl": "/media/logos/a.png", "status": "upcoming"}
    new = {"participantA": "Alex de Minaur", "participantB": "Jack Draper", "tournament": "Adelaide International",
           "status": "finished", "participantALogoUrl": None}
    merged = _merge_tennis_payload(old, new)
    assert merged["participantA"] == "Де Минор А." and merged["participantAEn"] == "Alex de Minaur"
    assert merged["tournament"] == "Adelaide (Австралия)" and merged["tournamentEn"] == "Adelaide International"
    assert merged["status"] == "finished" and merged["participantALogoUrl"] == "/media/logos/a.png"


def test_games_period_settlement() -> None:
    from app.services.lifecycle import _score

    m = Match(id="x", sport="tennis", payload={"score": "2:1", "periodScores": [
        {"label": "1-й сет", "home": 6, "away": 1}, {"label": "2-й сет", "home": 3, "away": 6},
        {"label": "3-й сет", "home": 7, "away": 6}]})
    assert _score(m, "match_games") == (16, 13)
    assert _score(m, "match") == (2, 1)
