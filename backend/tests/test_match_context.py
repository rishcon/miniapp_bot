"""Статистика и контекст карточки матча + сохранение данных при синхронизации."""

from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import delete

from app.db import SessionLocal
from app.models import HeadToHeadCache, Match, OddsSnapshot, ProviderMatchLink, SyncRun, utcnow
from app.providers.api_sports import ApiSportsClient
from app.services.match_context import completeness, enrich_match, fetch_injuries, odds_history
from app.services.sync import merge_payload

NOW = utcnow()


def payload(mid: str, home: tuple[str, str], away: tuple[str, str], start, status="upcoming", score=None, city="Dortmund") -> dict:
    return {"id": mid, "sport": "football", "participantA": home[1], "participantB": away[1], "tournament": "Бундеслига",
            "city": city, "status": status, "score": score, "startTimeIso": start.isoformat(),
            "provider": {"externalId": mid.split("-")[-1], "homeId": home[0], "awayId": away[0]},
            "lineups": {"confirmed": False, "sideAPlayers": [], "sideBPlayers": []}, "weather": {"applicable": False}}


BVB, B04, FCB, SGE = ("165", "Borussia Dortmund"), ("168", "Bayer Leverkusen"), ("157", "Bayern"), ("169", "Eintracht")


@pytest.fixture()
def matches():
    rows = [
        ("mc-1", BVB, B04, NOW + timedelta(hours=10), "upcoming", None),
        ("mc-2", FCB, BVB, NOW - timedelta(days=4), "finished", "1:2"),   # Дортмунд в гостях выиграл
        ("mc-3", BVB, SGE, NOW - timedelta(days=11), "finished", "0:0"),
        ("mc-4", B04, SGE, NOW - timedelta(days=3), "finished", "0:3"),   # Байер проиграл дома
        ("mc-5", SGE, BVB, NOW + timedelta(days=4), "upcoming", None),
    ]
    with SessionLocal() as db:
        _clean(db)
        for mid, h, a, start, status, score in rows:
            db.add(Match(id=mid, sport="football", competition_id="fb-ger-bundesliga", date=start.date().isoformat(),
                         start_time=start, status=status, is_demo=False, payload=payload(mid, h, a, start, status, score)))
        db.commit()
    yield
    with SessionLocal() as db:
        _clean(db)


def _clean(db) -> None:
    db.execute(delete(OddsSnapshot).where(OddsSnapshot.match_id.like("mc-%")))
    db.execute(delete(SyncRun).where(SyncRun.kind == "odds", SyncRun.params["matchId"].as_string().like("mc-%")))
    db.execute(delete(ProviderMatchLink).where(ProviderMatchLink.match_id.like("mc-%")))
    db.execute(delete(Match).where(Match.id.like("mc-%")))
    db.execute(delete(HeadToHeadCache))
    db.commit()


class Api:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        h = {"x-ratelimit-requests-remaining": "70"}
        if request.url.path == "/injuries":
            return httpx.Response(200, headers=h, json={"errors": [], "response": [
                {"team": {"id": 165}, "player": {"name": "E. Can", "type": "Missing Fixture", "reason": "Knee Injury"}},
                {"team": {"id": 168}, "player": {"name": "P. Schick", "type": "Questionable", "reason": "Illness"}},
            ]})
        if request.url.path == "/fixtures/headtohead":
            def fx(i, date, hs, as_, home, away):  # noqa: ANN001, ANN202
                return {"fixture": {"id": i, "date": date, "timestamp": None, "status": {"short": "FT"}, "venue": {}},
                        "league": {"id": 78, "name": "Bundesliga", "season": 2025},
                        "teams": {"home": {"id": int(home[0]), "name": home[1]}, "away": {"id": int(away[0]), "name": away[1]}},
                        "goals": {"home": hs, "away": as_}, "score": {}}
            return httpx.Response(200, headers=h, json={"errors": [], "response": [
                fx(1, "2026-04-11T16:30:00+00:00", 0, 1, BVB, B04), fx(2, "2025-11-29T16:30:00+00:00", 1, 2, B04, BVB)]})
        return httpx.Response(404)


def test_sync_merge_keeps_enrichment() -> None:
    old = {"status": "upcoming", "score": None, "prediction": {"outcomeText": "Тотал меньше"}, "weather": {"applicable": True},
           "news": [1], "reports": {"preliminary": {}}}
    new = {"status": "finished", "score": "2:1", "prediction": {"outcomeText": "Анализ не выполнен"}, "weather": {"applicable": False}}
    merged = merge_payload(old, new)
    assert merged["status"] == "finished" and merged["score"] == "2:1"
    assert merged["prediction"]["outcomeText"] == "Тотал меньше" and merged["weather"]["applicable"] and merged["news"] == [1]


def test_enrich_recent_upcoming_fatigue_h2h_injuries(matches) -> None:
    api = Api()
    client = ApiSportsClient("football", "k", transport=httpx.MockTransport(api), sleep=lambda _s: None)
    with SessionLocal() as db:
        m = db.get(Match, "mc-1")
        assert fetch_injuries(db, client, m)
        enrich_match(db, m, client, geo=None)
        p = db.get(Match, "mc-1").payload

        assert [r["outcome"] for r in p["recentA"]] == ["W", "D"]  # 2:1 в гостях, затем 0:0
        assert p["recentA"][0] == {**p["recentA"][0], "opponent": "Bayern", "homeOrAway": "away", "score": "2:1"}
        assert p["recentB"][0]["outcome"] == "L" and p["recentB"][0]["score"] == "0:3"
        assert p["upcomingSchedule"][0]["opponent"] == "Eintracht" and p["upcomingSchedule"][0]["daysRest"] == 3
        assert "4 дн." in p["fatigueAndTravel"]["summary"] and "3 дн." in p["fatigueAndTravel"]["summary"]
        assert p["headToHead"][0]["score"] == "0:1" and p["headToHead"][0]["winner"] == "away"
        assert p["injuries"]["sideA"][0] == {"name": "E. Can", "role": "", "reason": "травма колена", "status": "out"}
        assert p["injuries"]["sideB"][0]["status"] == "questionable"
        assert "Турнирная таблица" in p["limitations"]["missingBlocks"]
        assert 0 < p["limitations"]["completenessPct"] < 100

        # очные встречи из кеша — второй запрос не нужен
        enrich_match(db, db.get(Match, "mc-1"), client, geo=None)
        assert api.calls.count("/fixtures/headtohead") == 1


def test_enrich_without_client_makes_no_requests(matches) -> None:
    with SessionLocal() as db:
        enrich_match(db, db.get(Match, "mc-1"), client=None, geo=None)
        p = db.get(Match, "mc-1").payload
        assert p["recentA"] and "headToHead" not in p or p.get("headToHead") is None or p["headToHead"] == []


def test_odds_history_from_snapshots(matches) -> None:
    with SessionLocal() as db:
        t0 = NOW - timedelta(hours=5)
        for i, value in enumerate(["2.10", "1.95"]):
            db.add(OddsSnapshot(match_id="mc-1", provider="api-sports", bookmaker="1xBet", market="win", period="regular_time",
                                side="home", line=None, value=Decimal(value), provider_bet_id="1", provider_label="Home",
                                fetched_at=t0 + timedelta(hours=i * 3)))
        db.add(SyncRun(provider="api-sports", sport="football", kind="odds", status="ok", params={"matchId": "mc-1"},
                       details={"present": [["1xBet", "1", "Home"]]}, finished_at=NOW))
        db.commit()
        h = odds_history(db, db.get(Match, "mc-1"))
        assert h["available"] and h["openingOdds"] == 2.10 and h["currentOdds"] == 1.95
        assert len(h["timeline"]) == 2 and "2.10 → 1.95" in h["movementSummary"]


def test_completeness_counts_only_applicable() -> None:
    m = Match(sport="hockey", payload={"oddsHistory": {"available": True}, "recentA": [1], "newsCheckedAt": "x"})
    c = completeness(m)
    assert "Составы" not in c["missingBlocks"] and "Погода" not in c["missingBlocks"]
    assert c["completenessPct"] == round(4 / 9 * 100)
