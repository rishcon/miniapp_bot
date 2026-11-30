"""Сетевой режим Flashscore на подменённом транспорте (реальных запросов нет; данные синтетические)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import ExternalEntityLink, Match, SyncRun
from app.models.football import FootballMatch, MatchLineup, MatchPlayerStat, MatchTeamStat, Season
from app.providers.flashscore.client import FlashscoreAccessNotPermitted, FlashscoreClient
from app.services import flashscore_network as net
from app.services.football_metrics import compute_table

NOW = datetime(2032, 4, 10, 12, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86400
HDR = ("ZA÷ЕВРОПА: Лига чемпионов¬ZEE÷tplCL0001¬ZB÷6¬ZY÷Европа¬ZC÷stgCL0001¬ZE÷seaCL0001¬"
       "ZL÷/football/europe/champions-league/¬")
TEAMS = [("tA000001", "Альфа", "alfa"), ("tB000001", "Бета", "beta"), ("tC000001", "Гамма", "gamma"), ("tD000001", "Дельта", "delta")]


def ev(eid, ts, h, a, ab, rnd, score=None):
    s = (f"AA÷{eid}¬AD÷{ts}¬AB÷{ab}¬AC÷{ab}¬ER÷Тур {rnd}¬PX÷{h[0]}¬AE÷{h[1]}¬WU÷{h[2]}¬OA÷{h[0]}.png¬"
         f"PY÷{a[0]}¬AF÷{a[1]}¬WV÷{a[2]}¬OB÷{a[0]}.png¬")
    if score:
        s += f"AG÷{score[0]}¬AH÷{score[1]}¬BC÷0¬BD÷0¬"
    return s


A, B, C, D = TEAMS
RESULTS = [ev("cl000001", T - 14 * DAY, A, B, "3", 1, (2, 1)), ev("cl000002", T - 14 * DAY, C, D, "3", 1, (0, 0)),
           ev("cl000003", T - 2 * DAY, A, C, "3", 2, (1, 1)), ev("cl000004", T - 2 * DAY, B, D, "3", 2, (3, 0))]
FIXTURES = [ev("cl000005", T + DAY, D, A, "1", 3), ev("cl000006", T + DAY, B, C, "1", 3)]


def page(results, fixtures, hdr=HDR):
    r = "SA÷1¬~" + hdr + "~" + "~".join(results) + "~A1÷¬"
    f = "SA÷1¬~" + hdr + "~" + "~".join(fixtures) + "~A1÷¬"
    return (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{r}`,\n}};\n"
            f"cjs.initialFeeds['fixtures'] = {{\n data: `{f}`,\n}};</script></html>")


SEASONS = {"data": {"getTournamentSeasons": {
    "requested": {"tournamentId": "seaCL0001", "tournamentTemplateId": "tplCL0001", "start": "2031", "end": "2032",
                  "isCurrent": True, "tournamentStages": {"requested": {"id": "stgCL0001", "leagueNames": {
                      "country": "Европа", "tournament": "Лига чемпионов"}}}},
    "other": [{"tournamentId": "seaCL0OLD", "start": "2030", "end": "2031", "winners": [None]}, None]}}}
LINEUP = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "name": "Альфа", "lineup": {
        "players": [{"id": "pA000001", "listName": "Альфов", "number": "9", "playerRoles": [{"title": "Капитан"}]}],
        "formation": {"name": "4-4-2", "lines": []}, "groups": [{"groupType": "STARTERS", "playerIds": ["pA000001"]}],
        "coaches": {"players": []}, "usedSubstitutions": []}},
    {"id": "epA", "type": {"side": "AWAY"}, "name": "Гамма", "lineup": {
        "players": [{"id": "pC000001", "listName": "Гаммов", "number": "10"}], "formation": {"name": "4-3-3", "lines": []},
        "groups": [{"groupType": "STARTERS", "playerIds": ["pC000001"]}], "coaches": {"players": []}, "usedSubstitutions": []}}]}}}
SUMMARY = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "stats": [{"values": [{"type": "expected_goals", "name": "xG", "label": "1.20", "value": "1.2"}]}]},
    {"id": "epA", "type": {"side": "AWAY"}, "stats": [{"values": [{"type": "expected_goals", "name": "xG", "label": "0.80", "value": "0.8"}]}]}]}}}
PMS = {"data": {"findEventPMSById": {"teams": [], "players": [], "stats": {"types": [], "typeGroups": [], "entries": [
    {"playerId": "pA000001", "typeId": "MATCH_MINUTES_PLAYED", "value": "90", "rawValue": "90"}]}}}}
MISSING = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "lineup": {"missingPlayers": [{"reason": "Травма", "player": {"participantId": "pD000009", "name": "Травмов"}}],
                                                         "unsureMissingPlayers": []}}]}}}
PREDICTED = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "name": "Дельта", "predictedLineup": {
        "players": [{"id": "pD000001", "listName": "Дельтов", "number": "5"}], "formation": {"name": "5-3-2", "lines": []},
        "groups": [{"groupType": "PREDICTED_STARTERS", "playerIds": ["pD000001"]}], "coaches": {"players": []}}}]}}}
FORM = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "table": {"rows": [{"values": [{"label": "3."}]}], "tournamentStage": {"id": "stgCL0001"}},
     "participants": [{"participant": {"id": "tD000001", "lastEvents": []}}]},
    {"id": "epA", "type": {"side": "AWAY"}, "table": {"rows": [{"values": [{"label": "1."}]}], "tournamentStage": {"id": "stgCL0001"}},
     "participants": [{"participant": {"id": "tA000001", "lastEvents": []}}]}]}}}
SCORERS = {"data": {"findEventTopScorersById": {"aggregatedStatsTypes": [{"id": "AVG_GOALS", "label": "Голы команды (ср.)"}],
    "teams": [{"id": "tD000001", "eventParticipant": {"type": {"side": "HOME"}},
               "aggregatedStatsEntries": [{"typeId": "AVG_GOALS", "value": "1.50", "rawValue": "1.5"}],
               "topScorers": [{"playerId": "pD000001", "listName": "Дельтов", "goals": 4}]}]}}}
ODDS = {"data": {"findOddsByEventId": {"settings": {"bookmakers": [{"bookmaker": {"id": 471, "name": "1xBet.kz"}}]},
    "odds": [{"bookmakerId": 471, "bettingType": "HOME_DRAW_AWAY", "bettingScope": "FULL_TIME", "odds": [
        {"eventParticipantId": "epH", "value": "2.1", "opening": "2.0"}, {"eventParticipantId": None, "value": "3.3", "opening": "3.4"},
        {"eventParticipantId": "epA", "value": "3.5", "opening": "3.6"}]}]}}}
UPCOMING = {"cl000005", "cl000006", "cl000007"}
NO_LINEUP = {"data": {"findEventById": {"eventParticipants": [{"id": "epH", "type": {"side": "HOME"}, "lineup": {}}]}}}
FOOTBALL = '<a href="/football/europe/">Европа</a><a href="/football/england/">Англия</a>'
EUROPE = ('<a class="leftMenu__href" href="/football/europe/uefa-youth-league/">Молодежная Лига чемпионов</a>'
          '<a class="leftMenu__href" href="/football/europe/champions-league/">Лига чемпионов</a>')


class Fake:
    def __init__(self, deny_graphql: bool = False) -> None:
        self.results, self.fixtures = list(RESULTS), list(FIXTURES)
        self.calls: list[httpx.Request] = []
        self.deny_graphql = deny_graphql

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if "flashscore.ninja" in request.url.host:
            raise AssertionError("закрытые фиды не должны запрашиваться")
        if request.url.host == "static.flashscore.com":
            return httpx.Response(200, content=b"PNG-logo")
        if path.endswith("pq_graphql"):
            if self.deny_graphql and "odds" not in path:
                return httpx.Response(401, text="Unauthorized")
            h = request.url.params["_hash"]
            if h == "oce":
                assert request.url.params.get("geoIpSubdivisionCode")
            if h == "dlie2" and request.url.params.get("eventId") in UPCOMING:
                return httpx.Response(200, text=json.dumps(NO_LINEUP))  # официальной заявки ещё нет
            body = {"lph": SEASONS, "dlie2": LINEUP, "dsos2": SUMMARY, "epmsse": PMS, "epmsd": PMS, "dmpe2": MISSING,
                    "dplie": PREDICTED, "dsof": FORM, "dtsce": SCORERS, "oce": ODDS}[h]
            return httpx.Response(200, text=json.dumps(body))
        if path == "/football/":
            return httpx.Response(200, text=FOOTBALL)
        if path == "/football/europe/":
            return httpx.Response(200, text=EUROPE)
        if path == "/football/europe/champions-league/":
            return httpx.Response(200, text=page(self.results, self.fixtures))
        if path == "/football/europe/champions-league-2030-2031/results/":
            return httpx.Response(200, text=page([ev("old00001", T - 300 * DAY, A, D, "3", 7, (1, 0))], [],
                                                 HDR.replace("seaCL0001", "seaCL0OLD")))
        return httpx.Response(404, text="not found")


def settings(**kw) -> Settings:
    base = get_settings().model_dump()
    base.update({"flashscore_network_enabled": True, "flashscore_usage_permission": "тест", "flashscore_request_interval_sec": 0,
                 "flashscore_details_days_back": 3, "flashscore_details_days_ahead": 2, "flashscore_history_seasons": 5})
    base.update(kw)
    return Settings(**base)


def reset_fetched(db) -> None:
    """Сбросить отметки «уже получено», чтобы цикл снова обратился к подробностям матчей."""
    for fm in db.scalars(select(FootballMatch)):
        fm.details = {k: v for k, v in (fm.details or {}).items() if k != "netFetched"}
    db.commit()


def client(fake: Fake, s: Settings, db) -> FlashscoreClient:
    return net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None)


def test_client_requires_permission() -> None:
    with pytest.raises(FlashscoreAccessNotPermitted):
        FlashscoreClient(site_url="https://x", graphql_url="https://y", project_id="46", permission="", enabled=True)
    with pytest.raises(FlashscoreAccessNotPermitted):
        FlashscoreClient(site_url="https://x", graphql_url="https://y", project_id="46", permission="есть", enabled=False)
    assert not get_settings().flashscore_network_allowed  # по умолчанию сетевой сбор выключен


def test_football_sources_switched_off_by_default() -> None:
    s = get_settings()
    assert s.football_provider == "flashscore"
    assert not s.api_sports_enabled_for("football") and s.api_sports_enabled_for("hockey")
    assert not s.serpapi_enabled_for("football") and s.serpapi_enabled_for("basketball")
    from app.worker import make_clients

    clients = make_clients(Settings(**{**s.model_dump(), "api_sports_key": "k"}))
    assert "football" not in clients and "hockey" in clients
    for c in clients.values():
        c.close()


def test_full_cycle_discovery_cards_history_and_resync() -> None:
    from app.models import Competition

    s = settings()
    fake = Fake()
    with SessionLocal() as db:
        comp = db.get(Competition, "fb-uefa-champions-league")
        comp.coverage = {**(comp.coverage or {}), "api-sports": {"providerName": "UEFA Champions League"}}
        db.commit()
        with client(fake, s, db) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["fb-uefa-champions-league"], client=c)
        assert rep.blocked == []
        assert not any("x-fsign" in r.headers for r in fake.calls)
        assert not any("cookie" in r.headers for r in fake.calls)
        link = net.page_link(db, "fb-uefa-champions-league")
        assert link.external_id == "/football/europe/champions-league/" and link.status == "confirmed"  # не молодёжная
        assert db.get(ExternalEntityLink, db.scalar(select(ExternalEntityLink.id).where(
            ExternalEntityLink.provider == "flashscore", ExternalEntityLink.entity_type == "competition",
            ExternalEntityLink.internal_ref == "fb-uefa-champions-league"))).external_id == "tplCL0001"

        fms = {f.external_id: f for f in db.scalars(select(FootballMatch).where(FootballMatch.competition_id == "fb-uefa-champions-league"))}
        assert {"cl000001", "cl000005", "old00001"} <= set(fms)
        old_season = db.scalar(select(Season).where(Season.external_id == "seaCL0OLD"))
        assert old_season.availability["historyFetched"] and old_season.availability["partial"]
        done = fms["cl000003"]
        assert db.scalar(select(MatchLineup).where(MatchLineup.football_match_id == done.id)) is not None
        xg = db.scalar(select(MatchTeamStat).where(MatchTeamStat.football_match_id == done.id, MatchTeamStat.stat_key == "expected_goals"))
        assert float(xg.home_value) == 1.2 and xg.group_label == "Сводка поставщика"
        assert db.scalar(select(MatchPlayerStat).where(MatchPlayerStat.football_match_id == done.id)) is not None
        up = fms["cl000005"]
        assert (up.details or {}).get("missing", {}).get("home")[0]["reason"] == "Травма"

        cards = {m.id: m for m in db.scalars(select(Match).where(Match.competition_id == "fb-uefa-champions-league"))}
        assert "fs-football-cl000005" in cards and "fs-football-cl000003" in cards
        assert "fs-football-cl000001" not in cards  # вне окна карточек (−3 дня)
        card = cards["fs-football-cl000005"].payload
        assert card["participantA"] == "Дельта" and card["status"] == "upcoming"
        assert "Расчёт SPORTIQ" in card["standingsSource"] and len(card["standings"]) == 4
        assert "3-е место" in card["standingsSource"]  # официальное место из dsof
        assert card["participantA"] == "Дельта" and card["participantALogoUrl"].startswith("/media/logos/")
        assert card["lineups"]["formationOrFormat"].startswith("5-3-2") and "вероятный" in card["lineups"]["source"]
        up_fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "cl000005"))
        assert up_fm.details["topScorers"]["home"]["topScorers"][0]["goals"] == 4
        from app.models.football import OddsOpenLatest
        assert db.query(OddsOpenLatest).filter(OddsOpenLatest.football_match_id == up_fm.id).count() == 3
        assert card["recentSource"].startswith("Рассчитано SPORTIQ")
        assert card["injuries"]["sideA"][0]["reason"] == "Травма"
        n_cards, n_calls = len(cards), len(fake.calls)

        # повторный цикл: без новых матчей, без дублей; подробности не запрашиваются повторно
        with client(fake, s, db) as c:
            net.run_cycle(db, s, NOW, competition_ids=["fb-uefa-champions-league"], client=c)
        graphql_again = [r for r in fake.calls[n_calls:] if r.url.path.endswith("pq_graphql")]
        assert all(r.url.params["_hash"] in ("dlie2", "dmpe2") for r in graphql_again)  # только предстоящие (обновление составов)
        assert db.query(Match).filter(Match.competition_id == "fb-uefa-champions-league").count() == n_cards

        # новый матч и результат предстоящего: появляются без ручного импорта
        fake.fixtures = [ev("cl000006", T + DAY, B, C, "1", 3), ev("cl000007", T + 2 * DAY, C, A, "1", 4)]
        fake.results = RESULTS + [ev("cl000005", T + DAY, D, A, "3", 3, (0, 2))]
        with client(fake, s, db) as c:
            net.run_cycle(db, s, NOW + timedelta(days=1, hours=3), competition_ids=["fb-uefa-champions-league"], client=c)
        assert db.get(Match, "fs-football-cl000007") is not None
        finished = db.get(Match, "fs-football-cl000005")
        assert finished.status == "finished" and finished.payload["score"] == "0:2"
        assert db.query(FootballMatch).filter(FootballMatch.external_id == "cl000005").count() == 1


def test_denied_resource_is_not_requested_again() -> None:
    s = settings()
    fake = Fake(deny_graphql=True)
    with SessionLocal() as db:
        reset_fetched(db)
        with client(fake, s, db) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["fb-uefa-champions-league"], client=c)
        assert rep.blocked and "graphql" in rep.blocked[0]
        assert "graphql" in net.blocked_resources(db, NOW)
        before = len([r for r in fake.calls if r.url.path.endswith("pq_graphql")])
        with client(fake, s, db) as c:
            net.run_cycle(db, s, NOW, competition_ids=["fb-uefa-champions-league"], client=c)
        assert len([r for r in fake.calls if r.url.path.endswith("pq_graphql")]) == before
        # снять отметку (после ручной проверки причины)
        for run in db.scalars(select(SyncRun).where(SyncRun.kind == "flashscore_blocked")):
            run.details = {**(run.details or {}), "cleared": True}
        db.commit()
        assert "graphql" not in net.blocked_resources(db, NOW)


def test_budget_exhaustion_keeps_progress() -> None:
    s = settings(flashscore_cycle_request_limit=1)
    with SessionLocal() as db:
        for run in db.scalars(select(SyncRun).where(SyncRun.kind == "flashscore_blocked")):
            run.details = {**(run.details or {}), "cleared": True}
        reset_fetched(db)
        with client(Fake(), s, db) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["fb-uefa-champions-league"], client=c)
        assert rep.requests == 1 and any("лимит" in x for x in rep.lines)


def test_computed_table_completeness() -> None:
    with SessionLocal() as db:
        season = db.scalar(select(Season).where(Season.external_id == "seaCL0001"))
        if season is None:
            pytest.skip("нет данных цикла")
        t = compute_table(db, "fb-uefa-champions-league", season.id, as_of=NOW)
        assert t["complete"] and t["rows"][0]["points"] >= t["rows"][-1]["points"]
        # удаляем один матч тура 1 — таблица становится неполной и в карточке не показывается
        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "cl000002"))
        fm.round = "Тур 9"
        db.commit()
        t2 = compute_table(db, "fb-uefa-champions-league", season.id, as_of=NOW)
        assert not t2["complete"] and 1 in t2["missingRounds"]
        fm.round = "Тур 1"
        db.commit()


def test_score_candidate_rules() -> None:
    from app.models import Competition

    comp = Competition(id="x", sport="football", name="Лига чемпионов", country="Европа", gender="men", kind="cup",
                       coverage={"api-sports": {"providerName": "UEFA Champions League"}})
    assert net.score_candidate(comp, "/football/europe/champions-league/", "Лига чемпионов") >= 3
    assert net.score_candidate(comp, "/football/europe/uefa-youth-league/", "Молодежная Лига чемпионов") == 1
    assert net.score_candidate(comp, "/football/europe/champions-league-women/", "Лига чемпионов (жен.)") == 0
