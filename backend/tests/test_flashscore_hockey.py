"""Хоккей из Flashscore (сетевой режим на подменённом транспорте; данные синтетические).

Формат повторяет проверенные 01.12.2026 ответы: страница турнира /hockey/<страна>/<турнир>/ со встроенными
results/fixtures, счёт по периодам BA…BF, овертайм BG/BH, основное время AT/AU; рынки FULL_TIME — основное время.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy import select

from app.config import Settings
from app.db import SessionLocal
from app.models import Competition, Match
from app.models.football import FootballMatch, MatchLineup, MatchTeamStat
from app.providers.flashscore import matches
from app.services import flashscore_network as net
from app.services import flashscore_sync as fs
from tests.test_flashscore_network import settings as fs_settings

NOW = datetime(2033, 1, 20, 12, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
DAY = 86400
HDR = "ZA÷РОССИЯ: КХЛ¬ZEE÷tplKHL001¬ZB÷158¬ZY÷Россия¬ZC÷stgKHL001¬ZE÷seaKHL001¬ZL÷/hockey/russia/khl/¬"
TEAMS = [("hA000001", "Металлург Мг", "metallurg-magnitogorsk"), ("hB000001", "Трактор", "traktor-chelyabinsk"),
         ("hC000001", "ЦСКА", "cska-moscow"), ("hD000001", "СКА", "ska-st-petersburg")]
A, B, C, D = TEAMS


def ev(eid, ts, h, a, ab, ac, score=None, periods=None, ot=None, regular=None):
    s = (f"AA÷{eid}¬AD÷{ts}¬AB÷{ab}¬AC÷{ac}¬PX÷{h[0]}¬AE÷{h[1]}¬WU÷{h[2]}¬"
         f"PY÷{a[0]}¬AF÷{a[1]}¬WV÷{a[2]}¬")
    if score:
        s += f"AG÷{score[0]}¬AH÷{score[1]}¬"
    for (kh, ka), pair in zip((("BA", "BB"), ("BC", "BD"), ("BE", "BF")), periods or [], strict=False):
        s += f"{kh}÷{pair[0]}¬{ka}÷{pair[1]}¬"
    if ot:
        s += f"BG÷{ot[0]}¬BH÷{ot[1]}¬"
    if regular:
        s += f"AT÷{regular[0]}¬AU÷{regular[1]}¬"
    return s


# Завершён в основное время 3:5; после овертайма 4:5 (основное время 4:4); предстоящий
RESULTS = [ev("hk000001", T - DAY, A, B, "3", "3", (3, 5), [(2, 1), (0, 1), (1, 3)], regular=(3, 5)),
           ev("hk000002", T - DAY, C, D, "3", "10", (4, 5), [(0, 2), (1, 2), (3, 0)], ot=(0, 1), regular=(4, 4))]
FIXTURES = [ev("hk000003", T + DAY, D, A, "1", "1")]


def page(results, fixtures):
    r = "SA÷4¬~" + HDR + "~" + "~".join(results) + "~A1÷¬"
    f = "SA÷4¬~" + HDR + "~" + "~".join(fixtures) + "~A1÷¬"
    return (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{r}`,\n}};\n"
            f"cjs.initialFeeds['fixtures'] = {{\n data: `{f}`,\n}};</script></html>")


SEASONS = {"data": {"getTournamentSeasons": {
    "requested": {"tournamentId": "seaKHL001", "tournamentTemplateId": "tplKHL001", "start": "2032", "end": "2033",
                  "isCurrent": True, "tournamentStages": {"requested": {"id": "stgKHL001", "leagueNames": {
                      "country": "Россия", "tournament": "КХЛ"}}}},
    "other": []}}}
SUMMARY = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "stats": [{"values": [{"type": "shots_on_goal", "name": "Ударов в створ", "label": "25", "value": "25"}]}]},
    {"id": "epA", "type": {"side": "AWAY"}, "stats": [{"values": [{"type": "shots_on_goal", "name": "Ударов в створ", "label": "30", "value": "30"}]}]}]}}}
LINEUP = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "name": "Металлург Мг", "lineup": {
        "players": [{"id": "pH000001", "listName": "Вратарёв", "number": "30"}], "formation": {"name": "4 звена", "lines": []},
        "groups": [{"groupType": "STARTERS", "playerIds": ["pH000001"]}], "coaches": {"players": []}, "usedSubstitutions": []}},
    {"id": "epA", "type": {"side": "AWAY"}, "name": "Трактор", "lineup": {
        "players": [{"id": "pB000001", "listName": "Защитников", "number": "5"}], "formation": {"name": "4 звена", "lines": []},
        "groups": [{"groupType": "STARTERS", "playerIds": ["pB000001"]}], "coaches": {"players": []}, "usedSubstitutions": []}}]}}}
MISSING = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "lineup": {"missingPlayers": [{"reason": "Травма", "player": {"participantId": "pD000009", "name": "Травмов"}}],
                                                         "unsureMissingPlayers": []}}]}}}
FORM = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epH", "type": {"side": "HOME"}, "table": {"rows": [{"values": [{"label": "2."}]}], "tournamentStage": {"id": "stgKHL001"}},
     "participants": [{"participant": {"id": "hD000001", "lastEvents": []}}]},
    {"id": "epA", "type": {"side": "AWAY"}, "table": {"rows": [{"values": [{"label": "5."}]}], "tournamentStage": {"id": "stgKHL001"}},
     "participants": [{"participant": {"id": "hA000001", "lastEvents": []}}]}]}}}


def odds_body(bookmakers=((471, "1xBet.kz"), (547, "Fonbet.kz"), (1291, "Oinabet"))):
    groups = []
    for bid, _ in bookmakers:
        groups.append({"bookmakerId": bid, "bettingType": "HOME_DRAW_AWAY", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "epH", "value": "1.80", "opening": "1.85", "active": True},
            {"eventParticipantId": None, "value": "4.20", "opening": "4.10", "active": True},
            {"eventParticipantId": "epA", "value": "3.90", "opening": "3.80", "active": True}]})
        groups.append({"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FULL_TIME", "odds": [
            {"selection": "OVER", "handicap": {"value": "5.5"}, "value": "1.95", "opening": "1.9", "active": True},
            {"selection": "UNDER", "handicap": {"value": "5.5"}, "value": "1.85", "opening": "1.9", "active": True}]})
        groups.append({"bookmakerId": bid, "bettingType": "OVER_UNDER", "bettingScope": "FIRST_PERIOD", "odds": [
            {"selection": "OVER", "handicap": {"value": "1.5"}, "value": "1.70", "opening": "1.7", "active": True},
            {"selection": "UNDER", "handicap": {"value": "1.5"}, "value": "2.05", "opening": "2.0", "active": True}]})
    return {"data": {"findOddsByEventId": {"settings": {"bookmakers": [{"bookmaker": {"id": b, "name": n}} for b, n in bookmakers]},
                                           "odds": groups}}}


class Fake:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        assert "flashscore.ninja" not in request.url.host, "закрытые фиды не запрашиваются"
        if request.url.host == "static.flashscore.com":
            return httpx.Response(200, content=b"PNG")
        if path.endswith("pq_graphql"):
            h = request.url.params["_hash"]
            assert h not in ("dplie", "dtsce", "epmsse", "epmsd"), f"у хоккея нет ресурса {h}"
            body = {"lph": SEASONS, "dsos2": SUMMARY, "dlie2": LINEUP, "dmpe2": MISSING, "dsof": FORM, "oce": odds_body()}[h]
            return httpx.Response(200, text=json.dumps(body))
        pages = {"/hockey/": '<a href="/hockey/russia/">Россия</a><a href="/hockey/usa/">США</a>',
                 "/hockey/russia/": ('<a href="/hockey/russia/vhl/">ВХЛ</a>'
                                     '<a href="/hockey/russia/khl/">КХЛ</a>'),
                 "/hockey/russia/khl/": page(RESULTS, FIXTURES)}
        if path in pages:
            return httpx.Response(200, text=pages[path])
        assert not path.startswith("/football/"), "в хоккейном цикле футбольные страницы не нужны"
        return httpx.Response(404, text="not found")


def hockey_settings(**kw) -> Settings:
    return fs_settings(**kw)


def test_hockey_switches_from_api_sports_only_with_network_permission() -> None:
    s = hockey_settings()
    assert s.flashscore_for("hockey") and not s.api_sports_enabled_for("hockey")
    assert not s.api_sports_enabled_for("volleyball") and s.api_sports_enabled_for("football") is False
    assert hockey_settings(flashscore_usage_permission="").api_sports_enabled_for("hockey")  # без права — откат
    assert hockey_settings(hockey_api_sports_enabled=True).api_sports_enabled_for("hockey")
    assert not hockey_settings(flashscore_sports="football").flashscore_for("hockey")
    assert net.network_sports(s) == ("football", "hockey", "tennis", "basketball", "volleyball")


def test_event_list_keeps_hockey_period_fields() -> None:
    _, events = matches.parse_event_list("SA÷4¬~" + HDR + "~" + RESULTS[1] + "~A1÷¬", "results")
    sc = events[0].score
    assert (sc.home, sc.away) == (4, 5)
    assert sc.parts["AT"] == 4 and sc.parts["AU"] == 4 and sc.parts["BG"] == 0 and sc.parts["BH"] == 1


def test_hockey_cycle_cards_periods_odds_and_settlement() -> None:
    from app.services.lifecycle import _score
    from app.services.odds import latest_quotes

    s = hockey_settings()
    fake = Fake()
    with SessionLocal() as db:
        comp = db.get(Competition, "hk-khl")
        comp.coverage = {**(comp.coverage or {}), "api-sports": {"providerName": "KHL"}}
        db.commit()
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["hk-khl"], history=False, client=c)
        assert rep.blocked == []
        assert net.page_link(db, "hk-khl").external_id == "/hockey/russia/khl/"

        fms = {f.external_id: f for f in db.scalars(select(FootballMatch).where(FootballMatch.competition_id == "hk-khl"))}
        ot = fms["hk000002"]
        assert ot.ht_home is None and "secondHalf" not in (ot.extra or {})  # таймов в хоккее нет
        assert ot.extra["periods"] == [[0, 2], [1, 2], [3, 0]] and ot.extra["overtime"] == [0, 1]
        assert ot.extra["regular"] == [4, 4]

        card = db.get(Match, "fs-hockey-hk000002")
        assert card is not None and card.sport == "hockey" and card.payload["score"] == "4:5"
        labels = [p["label"] for p in card.payload["periodScores"]]
        assert labels == ["1-й период", "2-й период", "3-й период", "Овертайм", "Основное время"]
        assert _score(card, "regular_time") == (4, 4)  # экспресс рассчитывается по основному времени
        regular = db.get(Match, "fs-hockey-hk000001")
        assert _score(regular, "regular_time") == (3, 5)

        done = fms["hk000001"]
        stat = db.scalar(select(MatchTeamStat).where(MatchTeamStat.football_match_id == done.id))
        assert stat.stat_key == "shots_on_goal" and float(stat.home_value) == 25
        assert db.scalar(select(MatchLineup).where(MatchLineup.football_match_id == done.id)).formation == "4 звена"
        assert regular.payload["footballDetails"]["available"] is True

        up = db.get(Match, "fs-hockey-hk000003")
        assert up.payload["injuries"]["sideA"][0]["reason"] == "Травма"
        quotes = [q for q in latest_quotes(db, up.id) if q.selectable]
        assert {q.period for q in quotes} == {"regular_time"}  # 1-й период в экспресс не идёт
        assert {q.bookmaker for q in quotes} == {"1xBet.kz", "Fonbet.kz", "Oinabet"}
        assert any(q.market == "total" and q.line == Decimal("5.5") for q in quotes)
        assert {q.side for q in quotes if q.market == "win"} == {"home", "draw", "away"}
        # football_details для хоккея: без футбольных показателей (xG и т. п.)
        details = fs.football_details(db, up)
        assert details["sport"] == "hockey" and details["metrics"] == {"home": None, "away": None}


def test_hockey_parts_exclude_missing_resources() -> None:
    fm = FootballMatch(source="flashscore", external_id="x", status="upcoming")
    assert set(net.parts_for(fm, "hockey")) == {"lineups", "missing", "form", "odds"}
    assert "predicted" in net.parts_for(fm, "football")
    fm.status = "finished"
    assert set(net.parts_for(fm, "hockey")) == {"lineups", "summary_stats", "odds"}


def test_har_import_skips_other_sport_folders(tmp_path: Path) -> None:
    root = tmp_path / "flashscore"
    assert fs.is_football_har_path(root, root / "Football" / "a.har")
    assert fs.is_football_har_path(root, root / "a.har")
    assert not fs.is_football_har_path(root, root / "hockey" / "a.har")
    assert not fs.is_football_har_path(root, root / "Basketball" / "x" / "a.har")



def test_recheck_of_api_sports_leg_uses_api_sports(monkeypatch) -> None:  # noqa: ANN001
    """Событие, отобранное по котировке API-Sports, после переключения хоккея на Flashscore
    перепроверяется у API-Sports, а не через Flashscore (иначе ложное «котировка снята»)."""
    from datetime import timedelta

    from app.services import lifecycle

    s = hockey_settings(api_sports_key="k")
    used: list[str] = []

    class FakeClient:
        def __init__(self, sport, *a, **kw) -> None:  # noqa: ANN001
            self.sport = sport

        def close(self) -> None:
            used.append("closed")

    def fake_api(db, client, match, leg, settings, now):  # noqa: ANN001
        used.append(f"api:{client.sport}")
        return {**leg, "recheckedAt": "x", "status": "preliminary"}, "ok"

    def fake_fs(db, match, leg, settings, now):  # noqa: ANN001
        used.append("flashscore")
        return {**leg, "recheckedAt": "x", "status": "preliminary"}, "ok"

    monkeypatch.setattr(lifecycle, "ApiSportsClient", FakeClient)
    monkeypatch.setattr(lifecycle, "_recheck_leg", fake_api)
    monkeypatch.setattr(lifecycle, "_recheck_leg_flashscore", fake_fs)
    monkeypatch.setattr(lifecycle, "save_version", lambda *a, **kw: SimpleNamespace(version=2, payload={}))
    monkeypatch.setattr(lifecycle, "update_match_prediction", lambda *a, **kw: None)
    monkeypatch.setattr(lifecycle, "_notify", lambda *a, **kw: None)
    monkeypatch.setattr(lifecycle, "express_payload", lambda *a, **kw: {})
    with SessionLocal() as db:
        match = db.scalar(select(Match).where(Match.is_demo.is_(True)).limit(1))
        start = NOW + timedelta(minutes=10)

        def leg(source: str) -> dict:
            return {"matchId": match.id, "sport": "hockey", "startTimeIso": start.isoformat().replace("+00:00", "Z"),
                    "participantA": "A", "participantB": "B", "odds": 1.7, "status": "preliminary",
                    "oddsQuote": {"bookmaker": "1xBet", "source": source}}

        class V:
            version, status, total_odds = 1, "preliminary", 3.0
            payload = {"legs": [leg("API-Sports"), leg("Flashscore")], "verificationStages": [], "changeHistory": []}

        class R:
            id, title, date, versions = "exp-t", "t", "2033-01-20", [V()]

        monkeypatch.setattr(lifecycle, "_active_reports", lambda db: [R()])
        lifecycle.run_rechecks(db, {}, s, NOW)
    assert used == ["api:hockey", "flashscore", "closed"]


def test_network_timeout_skips_one_tournament_and_cycle_continues() -> None:
    """Тайм-аут страницы турнира (после одного повтора) не обрывает цикл: остальное обрабатывается."""
    s = hockey_settings()
    fake = Fake()
    timeouts: list[str] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hockey/russia/khl/":
            timeouts.append(request.url.path)
            raise httpx.ReadTimeout("timed out", request=request)
        return fake(request)

    with SessionLocal() as db:
        comp = db.get(Competition, "hk-khl")
        comp.coverage = {**(comp.coverage or {}), "api-sports": {"providerName": "KHL"}}
        link = net.page_link(db, "hk-khl")
        if link is not None:  # страница могла быть получена в предыдущем тесте — заставить запросить снова
            link.evidence = {k: v for k, v in (link.evidence or {}).items() if k != "pageFetchedAt"}
        db.commit()
        with net.make_client(db, s, transport=httpx.MockTransport(flaky), sleep=lambda _: None) as c:
            rep = net.run_cycle(db, s, NOW, competition_ids=["hk-khl"], history=False, client=c)
        assert len(timeouts) == 2  # запрос и один повтор
        assert rep.counts.get("soft_errors") == 1 and rep.blocked == []
        assert any("hk-khl" in line and "ReadTimeout" in line for line in rep.lines)


def test_league_page_refresh_paced_by_upcoming_matches() -> None:
    """Страница турнира с матчами рядом — раз в час, без матчей рядом — раз в 12 часов."""
    from datetime import timedelta

    from app.models import ExternalEntityLink

    with SessionLocal() as db:
        comp = db.get(Competition, "hk-ahl")
        link = ExternalEntityLink(provider="flashscore", entity_type="competition_page", internal_ref="hk-ahl",
                                  external_id="/hockey/usa/ahl/", status="confirmed", sport="hockey",
                                  evidence={"pageFetchedAt": NOW.isoformat()})
        assert not net.page_due(db, comp, link, NOW + timedelta(hours=2))  # матчей рядом нет — 12 ч
        assert net.page_due(db, comp, link, NOW + timedelta(hours=13))
        db.add(FootballMatch(source="flashscore", external_id="ahl-soon", competition_id="hk-ahl", status="upcoming",
                             start_time=NOW + timedelta(hours=5), format_version="1", extra={}, details={}, completeness={}))
        db.commit()
        assert net.page_due(db, comp, link, NOW + timedelta(hours=1))  # матч через 4 ч — раз в час



def test_active_league_page_comes_before_match_details() -> None:
    """При малом лимите первым запрашивается страница турнира с матчами рядом (статусы и счета для расчёта),
    а не подробности матчей."""
    s = hockey_settings()
    fake = Fake()
    with SessionLocal() as db:
        comp = db.get(Competition, "hk-khl")
        comp.coverage = {**(comp.coverage or {}), "api-sports": {"providerName": "KHL"}}
        db.commit()
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None) as c:
            net.run_cycle(db, s, NOW, competition_ids=["hk-khl"], history=False, client=c)
        link = net.page_link(db, "hk-khl")
        link.evidence = {k: v for k, v in (link.evidence or {}).items() if k != "pageFetchedAt"}
        for fm in db.scalars(select(FootballMatch).where(FootballMatch.competition_id == "hk-khl")):
            fm.details = {k: v for k, v in (fm.details or {}).items() if k != "netFetched"}  # подробности снова нужны
        db.commit()
        n = len(fake.calls)
        with net.make_client(db, s, transport=httpx.MockTransport(fake), sleep=lambda _: None, max_requests=1) as c:
            net.run_cycle(db, s, NOW, competition_ids=["hk-khl"], history=False, client=c)
        assert [r.url.path for r in fake.calls[n:]] == ["/hockey/russia/khl/"]


def test_finished_match_awaited_and_live_score_hidden() -> None:
    """Матч, который уже должен был закончиться, ставит страницу турнира в частое обновление; счёт идущего
    матча (снимок страницы у начала) в карточке не показывается."""
    from datetime import timedelta

    from sqlalchemy import delete

    t0 = NOW + timedelta(days=40)
    with SessionLocal() as db:
        long_ago = FootballMatch(source="flashscore", external_id="khl-fin", competition_id="hk-khl", status="live",
                                 start_time=t0 - timedelta(hours=2, minutes=40), home_score=0, away_score=0,
                                 format_version="1", extra={}, details={}, completeness={})
        just_started = FootballMatch(source="flashscore", external_id="khl-live", competition_id="hk-khl", status="live",
                                     start_time=t0 - timedelta(minutes=40), home_score=0, away_score=0,
                                     format_version="1", extra={}, details={}, completeness={})
        db.add_all([long_ago, just_started])
        db.commit()
        due = net.finishing_competitions(db, t0)
        assert due.get("hk-khl") == [long_ago.id]  # идущий 40 минут — ещё рано
        comp = db.get(Competition, "hk-khl")
        payload = net.card_payload(db, just_started, comp, "fs-hockey-khl-live")
        assert payload["status"] == "live" and payload["score"] is None and payload["periodScores"] == []
        db.execute(delete(FootballMatch).where(FootballMatch.external_id.in_(("khl-fin", "khl-live"))))
        db.commit()


def test_refresh_finishing_updates_card_from_result(monkeypatch) -> None:  # noqa: ANN001
    """Страница турнира дала итог — карточка связанного матча сразу показывает «завершён» и счёт."""
    from datetime import timedelta

    from sqlalchemy import delete

    from app.models import ExternalEntityLink

    t0 = NOW + timedelta(days=41)
    with SessionLocal() as db:
        fm = FootballMatch(source="flashscore", external_id="khl-done", competition_id="hk-khl", status="live",
                           start_time=t0 - timedelta(hours=3), format_version="1", extra={}, details={}, completeness={})
        db.add(fm)
        db.flush()
        m = Match(id="fs-hockey-khl-done", sport="hockey", competition_id="hk-khl", date="2099-01-01",
                  start_time=fm.start_time, status="live", is_demo=False,
                  payload={"participantA": "A", "participantB": "B", "status": "live", "score": None})
        db.add(m)
        fm.match_id = m.id
        if net.page_link(db, "hk-khl") is None:
            db.add(ExternalEntityLink(provider="flashscore", entity_type="competition_page", internal_ref="hk-khl",
                                      external_id="/hockey/russia/khl/", status="confirmed", sport="hockey", evidence={}))
        db.commit()

        def fake_page(db_, client, comp, report, now, force=False):  # noqa: ANN001
            row = db_.get(FootballMatch, fm.id)
            row.status, row.home_score, row.away_score = "finished", 6, 0

        monkeypatch.setattr(net, "sync_competition", fake_page)
        assert net.refresh_finishing(db, object(), t0) == 1  # type: ignore[arg-type]
        card = db.get(Match, "fs-hockey-khl-done")
        assert card.status == "finished" and card.payload["score"] == "6:0"
        db.execute(delete(Match).where(Match.id == "fs-hockey-khl-done"))
        db.execute(delete(FootballMatch).where(FootballMatch.external_id == "khl-done"))
        db.commit()


def test_incomplete_result_is_awaited_and_settled_by_provider(monkeypatch) -> None:  # noqa: ANN001
    """Итог из формы команд (счёт 3:1 без очков партий, стадия не финальная) — страница турнира перечитывается;
    фора по очкам без очков партий рассчитывается так, как рассчитала контора у источника."""
    from datetime import timedelta
    from types import SimpleNamespace

    from sqlalchemy import delete

    from app.services import lifecycle

    t0 = NOW + timedelta(days=42)
    with SessionLocal() as db:
        vb = db.scalar(select(Competition.id).where(Competition.sport == "volleyball"))
        partial = FootballMatch(source="flashscore", external_id="vb-part", competition_id=vb, status="finished",
                                stage_code="1", home_score=3, away_score=1, start_time=t0 - timedelta(hours=2, minutes=30),
                                format_version="1", extra={}, details={}, completeness={})
        full = FootballMatch(source="flashscore", external_id="vb-full", competition_id=vb, status="finished",
                             stage_code="3", home_score=3, away_score=0, start_time=t0 - timedelta(hours=2, minutes=30),
                             format_version="1", extra={"sets": [[25, 20], [25, 18], [25, 22]]}, details={}, completeness={})
        db.add_all([partial, full])
        db.commit()
        assert net.finishing_competitions(db, t0).get(vb) == [partial.id]
        db.execute(delete(FootballMatch).where(FootballMatch.external_id.in_(("vb-part", "vb-full"))))
        db.commit()

    match = SimpleNamespace(status="finished", sport="volleyball", payload={"score": "3:1", "periodScores": []})
    leg = {"status": "preliminary", "selection": {"market": "handicap", "period": "match_points", "side": "away",
                                                   "line": "16.5", "bookmaker": "1xBet.kz"}}
    monkeypatch.setattr(lifecycle, "_provider_result_any", lambda db, m, sel: None)
    assert lifecycle.leg_result(match, leg, db=object())[0] == "pending"  # type: ignore[arg-type]
    monkeypatch.setattr(lifecycle, "_provider_result_any", lambda db, m, sel: "won")
    assert lifecycle.leg_result(match, leg, db=object()) == ("won", "3:1")  # type: ignore[arg-type]


def test_heal_cards_syncs_finished_archive_to_card() -> None:
    """Архив завершён, а карточка «идёт» — самопроверка подтягивает итог без запросов."""
    from datetime import timedelta

    from sqlalchemy import delete

    t0 = NOW + timedelta(days=43)
    with SessionLocal() as db:
        fm = FootballMatch(source="flashscore", external_id="khl-heal", competition_id="hk-khl", status="finished",
                           stage_code="3", home_score=2, away_score=1, start_time=t0 - timedelta(hours=4),
                           format_version="1", extra={}, details={}, completeness={})
        db.add(fm)
        db.flush()
        db.add(Match(id="fs-hockey-khl-heal", sport="hockey", competition_id="hk-khl", date="2099-01-01",
                     start_time=fm.start_time, status="live", is_demo=False,
                     payload={"participantA": "A", "participantB": "B", "status": "live", "score": None}))
        fm.match_id = "fs-hockey-khl-heal"
        db.commit()
        assert net.heal_cards(db, t0) == 1
        card = db.get(Match, "fs-hockey-khl-heal")
        assert card.status == "finished" and card.payload["score"] == "2:1"
        assert net.heal_cards(db, t0) == 0  # повторно — ничего
        db.execute(delete(Match).where(Match.id == "fs-hockey-khl-heal"))
        db.execute(delete(FootballMatch).where(FootballMatch.external_id == "khl-heal"))
        db.commit()



def test_form_skips_finished_match_with_half_score() -> None:
    """Завершённый матч, у которого известен счёт только одной команды, не ломает форму и очные встречи."""
    from app.models.football import Team

    with SessionLocal() as db:
        a = Team(sport="hockey", name="Half A")
        b = Team(sport="hockey", name="Half B")
        db.add_all([a, b]); db.flush()
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        db.add_all([
            FootballMatch(source="flashscore", external_id="half-1", home_team_id=a.id, away_team_id=b.id,
                          status="finished", start_time=start, home_score=2, away_score=None, format_version="t"),
            FootballMatch(source="flashscore", external_id="half-2", home_team_id=b.id, away_team_id=a.id,
                          status="finished", start_time=start.replace(day=2), home_score=1, away_score=1, format_version="t"),
        ])
        db.flush()
        before = datetime(2026, 12, 10, tzinfo=timezone.utc)
        assert [m.external_id for m in fs.team_history(db, a.id, before)] == ["half-2"]
        assert len(fs._h2h(db, a.id, b.id, before, None)) == 1
        db.rollback()
