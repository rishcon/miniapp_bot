"""Тесты поставщика теннисных данных (docs.tennis-api.com) и его интеграции."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app.config import Settings
from app.db import SessionLocal
from app.models import (
    DataSource,
    HeadToHeadCache,
    Match,
    OddsSnapshot,
    ProviderMatchLink,
    SyncRun,
    TennisPlayerCache,
    TennisRankingCache,
    utcnow,
)
from app.providers.base import ProviderError, QuotaExceeded
from app.providers.open_meteo import OpenMeteoClient
from app.providers.tennis import (
    PROVIDER,
    TennisApiClient,
    normalize_past_match,
    normalize_player_profile,
    normalize_ranking_entry,
    normalize_result_match,
    normalize_surface,
    normalize_upcoming_match,
    parse_tennis_score,
)
from app.services.tennis_sync import (
    enrich_tennis_match,
    known_tennis_remaining,
    map_tennis_competition,
    record_tennis_quota_checkpoint,
    sync_tennis_rankings,
    sync_tennis_results,
    sync_tennis_upcoming,
)
from app.services.weather import update_match_weather

FIX = Path(__file__).parent / "fixtures" / "tennis"


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


@pytest.fixture()
def clean_tennis_db():
    def _wipe() -> None:
        with SessionLocal() as db:
            db.execute(delete(OddsSnapshot).where(OddsSnapshot.provider == PROVIDER))
            db.execute(delete(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER))
            db.execute(delete(Match).where(Match.sport == "tennis", Match.is_demo.is_(False)))
            db.execute(delete(SyncRun).where(SyncRun.provider == PROVIDER))
            db.execute(delete(TennisPlayerCache))
            db.execute(delete(TennisRankingCache))
            db.execute(delete(HeadToHeadCache).where(HeadToHeadCache.sport == "tennis"))
            db.execute(delete(DataSource).where(DataSource.id == "src-tennis-api"))
            db.commit()

    _wipe()
    yield
    _wipe()


def test_normalize_real_tennis_fixtures() -> None:
    upcoming = load("upcoming_matches.json")["matches"]
    parsed_up = [normalize_upcoming_match(m) for m in upcoming]
    assert all(x is not None for x in parsed_up)
    first = parsed_up[0]
    assert first is not None
    assert first.tour == "atp" and first.surface_name == "I.hard" and first.is_indoor is True
    assert first.match.country == "Italy" and first.match.city is None
    assert len(first.odds) >= 2 and first.odds[0].bookmaker == "Marathonbet"

    results = load("results_atp.json")["data"]
    retired = normalize_result_match(results[0], "atp")
    assert retired is not None and retired.result_type == "retired"
    assert retired.match.score_home == 1 and retired.match.score_away == 0
    completed = normalize_result_match(results[1], "atp")
    assert completed is not None and completed.match.score_home == 2 and completed.match.score_away == 1
    assert len(completed.match.periods) == 3

    prof = normalize_player_profile(load("player_profile.json"), "atp")
    assert prof.name == "Carlos Alcaraz" and prof.current_rank == 3 and "Right-Handed" in (prof.plays or "")

    past = [normalize_past_match(r, "atp") for r in load("player_past_matches.json")["data"]]
    assert past and past[0].winner_id == "68074" and past[0].surface_name == "I.hard"


def test_parse_tennis_score_and_surfaces() -> None:
    assert parse_tennis_score("6-3 6-4") == (2, 0, [{"label": "1-й сет", "home": 6, "away": 3}, {"label": "2-й сет", "home": 6, "away": 4}])
    assert parse_tennis_score("7-6(4) 4-1 ret.") == (1, 0, [{"label": "1-й сет", "home": 7, "away": 6}, {"label": "2-й сет", "home": 4, "away": 1}])
    assert parse_tennis_score("w/o") == (None, None, [])
    assert normalize_surface({"id": 2, "name": "Clay"}) == (2, "Clay", False)
    assert normalize_surface(None, 3) == (3, "I.hard", True)


def test_competition_mapping_atp_wta_grand_slam_and_exclusions() -> None:
    def _sample(tour: str, rank_id: int, name: str):
        raw = {
            "id": 1, "date": "2026-11-30T10:00:00Z", "type": tour,
            "tournament": {"id": 10, "name": name, "rankId": rank_id, "court": {"id": 1, "name": "Hard"}},
            "player1": {"id": 1, "name": "A"}, "player2": {"id": 2, "name": "B"},
        }
        return normalize_upcoming_match(raw)

    assert map_tennis_competition(_sample("atp", 4, "Australian Open")) == "tn-australian-open-men"
    assert map_tennis_competition(_sample("wta", 4, "Wimbledon")) == "tn-wimbledon-women"
    assert map_tennis_competition(_sample("atp", 3, "ATP Masters Rome")) == "tn-atp-masters-1000"
    assert map_tennis_competition(_sample("wta", 3, "WTA 1000 Madrid")) == "tn-wta-1000"
    assert map_tennis_competition(_sample("atp", 2, "Dubai Duty Free Championships")) == "tn-atp-500"
    assert map_tennis_competition(_sample("atp", 2, "ATP Geneva Open")) == "tn-atp-250"
    assert map_tennis_competition(_sample("atp", 7, "Nitto ATP Finals")) == "tn-atp-finals"
    assert map_tennis_competition(_sample("atp", 1, "Chisinau Challenger")) is None
    assert map_tennis_competition(_sample("wta", 0, "ITF W15")) is None


def test_client_quota_cache_retries_and_errors() -> None:
    calls: list[str] = []
    checkpoints: list[int | None] = []
    remaining = [10]
    fail_next = [httpx.Response(429)]

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        assert req.headers.get("X-RapidAPI-Key") == "secret-tennis-key"
        if fail_next:
            return fail_next.pop(0)
        remaining[0] -= 1
        return httpx.Response(200, headers={"x-ratelimit-requests-remaining": str(remaining[0])}, json={"data": [], "hasNextPage": False})

    with TennisApiClient(
        "secret-tennis-key",
        reserve=5,
        on_quota_update=checkpoints.append,
        transport=httpx.MockTransport(handler),
        sleep=lambda _s: None,
    ) as c:
        c.rankings("atp")  # 1 ретрай после 429 -> 2 вызова
        assert c.remaining_today == 9
        assert checkpoints == [49, 9]
        c.rankings("atp")  # из кеша без HTTP-вызова
        assert len(calls) == 2

    no_header_calls = 0

    def no_header(_req: httpx.Request) -> httpx.Response:
        nonlocal no_header_calls
        no_header_calls += 1
        return httpx.Response(200, json={"data": [], "hasNextPage": False})

    with TennisApiClient(
        "secret-tennis-key",
        daily_limit=7,
        reserve=5,
        transport=httpx.MockTransport(no_header),
    ) as c:
        c.rankings("atp")
        assert c.remaining_today == 6
        c.rankings("wta")
        assert c.remaining_today == 5
        with pytest.raises(QuotaExceeded):
            c.player_profile("atp", 1)
        assert no_header_calls == 2

    with TennisApiClient("secret-tennis-key", reserve=5, initial_remaining=5, transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(QuotaExceeded):
            c.rankings("wta")

    def forbidden(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "plan_restricted"})

    with TennisApiClient("secret-tennis-key", transport=httpx.MockTransport(forbidden)) as c:
        with pytest.raises(ProviderError) as exc:
            c.player_profile("atp", 1)
        assert "403" in str(exc.value) and "secret-tennis-key" not in str(exc.value)


def test_tennis_quota_checkpoint_survives_new_session(clean_tennis_db) -> None:
    record_tennis_quota_checkpoint(23)
    with SessionLocal() as db:
        assert known_tennis_remaining(db) == 23
        row = db.scalar(
            select(SyncRun)
            .where(SyncRun.provider == PROVIDER, SyncRun.kind == "quota_checkpoint")
            .order_by(SyncRun.id.desc())
        )
        assert row is not None and row.requests_made == 1 and row.quota_remaining == 23


def test_sync_upcoming_results_and_doubles_activity(clean_tennis_db) -> None:
    now = utcnow()
    start_iso = (now + timedelta(hours=10)).isoformat().replace("+00:00", "Z")
    start_iso_2 = (now + timedelta(hours=14)).isoformat().replace("+00:00", "Z")
    past_iso = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")

    def handler(req: httpx.Request) -> httpx.Response:
        h = {"x-ratelimit-requests-remaining": "40"}
        if req.url.path == "/tennis/v2/upcoming/matches/atp":
            return httpx.Response(200, headers=h, json={
                "hasNextPage": False,
                "matches": [
                    {
                        "id": 9001, "matchId": 9001, "liveMatchId": "101-102-5001-10",
                        "date": start_iso, "startTime": start_iso, "startTimeStatus": "scheduled", "type": "atp",
                        "tournament": {"id": 5001, "name": "Roland Garros", "rankId": 4, "country": "FRA",
                                       "city": "Paris", "court": {"id": 2, "name": "Clay"},
                                       "countryDetails": {"name": "France", "acronym": "FRA"}},
                        "round": {"id": 10, "name": "1/2"},
                        "player1": {"id": 101, "name": "Carlos Alcaraz", "countryAcr": "ESP", "odd": "1.55", "oddBookmaker": "Marathonbet"},
                        "player2": {"id": 102, "name": "Jannik Sinner", "countryAcr": "ITA", "odd": "2.45", "oddBookmaker": "Marathonbet"},
                        "odds": {"bookmaker": "Pinnacle", "id1_o": "101", "id2_o": "102", "k1": 1.60, "k2": 2.40, "total": 3.5, "totalUnit": "sets", "ktb": 1.85, "ktm": 1.95},
                    },
                    {
                        "id": 9002, "matchId": 9002, "liveMatchId": "101-201-5001-11",
                        "date": start_iso_2, "startTime": start_iso_2, "startTimeStatus": "scheduled", "type": "atp",
                        "tournament": {"id": 5001, "name": "Roland Garros Doubles", "rankId": 4, "country": "FRA",
                                       "court": {"id": 2, "name": "Clay"}},
                        "round": {"id": 11, "name": "1/4"},
                        "player1": {"id": 9101, "name": "Alcaraz/Nadal", "members": [{"id": 101, "name": "Carlos Alcaraz"}, {"id": 201, "name": "Rafael Nadal"}]},
                        "player2": {"id": 9102, "name": "Pair B", "members": [{"id": 301, "name": "Player X"}, {"id": 302, "name": "Player Y"}]},
                    },
                    {
                        "id": 9003, "matchId": 9003, "date": start_iso, "type": "atp",
                        "tournament": {"id": 5002, "name": "M15 ITF", "rankId": 0, "court": {"id": 1, "name": "Hard"}},
                        "player1": {"id": 401, "name": "C"}, "player2": {"id": 402, "name": "D"},
                    },
                ],
            })
        if req.url.path == "/tennis/v2/upcoming/matches/wta":
            return httpx.Response(200, headers=h, json={"hasNextPage": False, "matches": []})
        if req.url.path == "/tennis/v2/atp/results/2026-11-28":
            # Победитель (102) стоит первым — противоположно порядку в upcoming (home=101, away=102)
            return httpx.Response(200, headers=h, json={
                "hasNextPage": False,
                "data": [{
                    "id": "res-1", "matchKey": "101-102-5001-10", "date": past_iso,
                    "player1Id": 102, "player2Id": 101, "tournamentId": 5001, "roundId": 10,
                    "result": "6-4 7-6(4)", "result_type": "completed",
                    "player1": {"id": 102, "name": "Jannik Sinner"},
                    "player2": {"id": 101, "name": "Carlos Alcaraz"},
                    "tournament": {"id": 5001, "name": "Roland Garros", "rankId": 4, "courtId": 2},
                }],
            })
        if req.url.path == "/tennis/v2/wta/results/2026-11-28":
            return httpx.Response(200, headers=h, json={"hasNextPage": False, "data": []})
        return httpx.Response(404)

    settings = Settings(env="dev", tennis_api_key="k")
    with SessionLocal() as db, TennisApiClient("k", transport=httpx.MockTransport(handler), sleep=lambda _s: None) as c:
        run = sync_tennis_upcoming(db, c, settings)
        assert run.status == "ok" and run.items_saved == 1  # ITF и пары отфильтрованы из основного списка
        source = db.get(DataSource, "src-tennis-api")
        assert source is not None and source.status == "online"
        m = db.get(Match, "tn-atp-9001")
        assert m is not None and m.competition_id == "tn-roland-garros-men"
        assert m.payload["surface"] == "Clay" and m.payload["participantACountryCode"] == "es"
        assert m.payload["city"] == "Paris"
        assert len(m.payload["upcomingDoublesA"]) == 1  # парный матч учтён в нагрузке Алькараса!
        snaps = list(db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == "tn-atp-9001")))
        assert len(snaps) >= 4  # Marathonbet + Pinnacle win + total sets

        res_run = sync_tennis_results(db, c, date(2026, 11, 28), settings.timezone_default)
        assert res_run.items_saved == 1
        m_after = db.get(Match, "tn-atp-9001")
        assert m_after.status == "finished"
        assert m_after.payload["score"] == "0:2"  # счёт выровнен под home=Alcaraz (0), away=Sinner (2)
        assert m_after.payload["periodScores"] == [{"label": "1-й сет", "home": 4, "away": 6}, {"label": "2-й сет", "home": 6, "away": 7}]


def test_enrich_tennis_rankings_profiles_doubles_and_indoor_weather(clean_tennis_db) -> None:
    now = utcnow()
    start_iso = (now + timedelta(hours=8)).isoformat().replace("+00:00", "Z")
    yesterday_iso = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")

    def handler(req: httpx.Request) -> httpx.Response:
        h = {"x-ratelimit-requests-remaining": "35"}
        if req.url.path == "/tennis/v2/atp/ranking/singles":
            return httpx.Response(200, headers=h, json={
                "hasNextPage": False,
                "data": [{"position": 1, "rankingPoints": 11000, "date": "2026-11-23T00:00:00Z",
                          "player": {"id": 101, "name": "Carlos Alcaraz", "countryAcr": "ESP", "country": {"name": "Spain", "acronym": "ESP"}}}],
            })
        if req.url.path == "/tennis/v2/wta/ranking/singles":
            return httpx.Response(200, headers=h, json={"hasNextPage": False, "data": []})
        if req.url.path == "/tennis/v2/atp/player/profile/101":
            return httpx.Response(200, headers=h, json={
                "data": {"id": 101, "name": "Carlos Alcaraz", "currentRank": 1, "points": 11000,
                         "bestRank": {"position": 1}, "information": {"plays": "Right-Handed, Two-Handed Backhand", "coach": "Juan Carlos Ferrero"}}
            })
        if req.url.path == "/tennis/v2/atp/player/profile/102":
            return httpx.Response(200, headers=h, json={
                "data": {"id": 102, "name": "Jannik Sinner", "currentRank": 2, "points": 9500,
                         "information": {"plays": "Right-Handed"}}
            })
        if "/surface-summary/" in req.url.path:
            return httpx.Response(200, headers=h, json={"data": [{"court": "I.hard", "wins": 22, "losses": 3}]})
        if req.url.path == "/tennis/v2/atp/player/past-matches/101":
            return httpx.Response(200, headers=h, json={
                "data": [{
                    "id": "pm-1", "date": yesterday_iso, "result": "6-4 6-4", "result_type": "completed",
                    "player1": {"id": 9101, "name": "Alcaraz/Nadal", "members": [{"id": 101, "name": "Carlos Alcaraz"}, {"id": 201, "name": "Rafael Nadal"}]},
                    "player2": {"id": 9102, "name": "Pair B", "members": [{"id": 301, "name": "X"}, {"id": 302, "name": "Y"}]},
                    "tournament": {"id": 5001, "name": "Paris Masters Doubles", "court": {"id": 3, "name": "I.hard"}},
                }]
            })
        if req.url.path == "/tennis/v2/atp/player/past-matches/102":
            return httpx.Response(200, headers=h, json={"data": []})
        if req.url.path == "/tennis/v2/atp/h2h/matches/101/102":
            return httpx.Response(200, headers=h, json={
                "data": [{
                    "date": "2026-10-01T12:00:00Z", "result": "6-3 7-5",
                    "player1": {"id": 101, "name": "Carlos Alcaraz"},
                    "player2": {"id": 102, "name": "Jannik Sinner"},
                    "tournament": {"name": "Beijing", "court": {"id": 1, "name": "Hard"}},
                }]
            })
        return httpx.Response(404)

    settings = Settings(env="dev", tennis_api_key="k")
    with SessionLocal() as db, TennisApiClient("k", transport=httpx.MockTransport(handler), sleep=lambda _s: None) as c:
        assert sync_tennis_rankings(db, c, settings) == 1
        # Повторный вызов в пределах TTL не делает HTTP-запросов
        calls_before = c.requests_made
        assert sync_tennis_rankings(db, c, settings) == 0
        assert c.requests_made == calls_before

        m = Match(
            id="tn-atp-enrich", sport="tennis", competition_id="tn-atp-masters-1000",
            date=now.date().isoformat(), start_time=now + timedelta(hours=8), status="upcoming", is_demo=False,
            payload={
                "id": "tn-atp-enrich", "sport": "tennis", "participantA": "Carlos Alcaraz", "participantB": "Jannik Sinner",
                "city": "Paris", "surface": "I.hard", "surfaceLabel": "Хард (зал)", "isIndoor": True,
                "startTimeIso": start_iso, "provider": {"homeId": "101", "awayId": "102", "tour": "atp"},
                "weather": {"applicable": False},
            },
        )
        db.add(m)
        db.commit()

        # Крытый корт не запрашивает Open-Meteo
        geo = OpenMeteoClient(transport=httpx.MockTransport(lambda _r: pytest.fail("Open-Meteo не должен вызываться для крытого корта")))
        update_match_weather(db, geo, m)
        enrich_tennis_match(db, m, c, settings, fetch_remote=True, now=now)
        p = db.get(Match, "tn-atp-enrich").payload

        assert p["weather"]["applicable"] is False and "Крытый корт" in p["weather"]["noteIfNotApplicable"]
        assert "Right-Handed" in p["tennisPlayerTraits"]["summary"]
        assert "Хард (зал): 22–3" in p["tennisPlayerTraits"]["explanation"]
        assert p["tennisDoublesParticipation"]["available"] is True
        assert "1 матч" in p["tennisDoublesParticipation"]["playerADoubles"]
        assert "[Пара/Микст]" in p["recentA"][0]["tournament"]
        assert "парный/микст" in p["fatigueAndTravel"]["explanation"]
        assert len(p["headToHead"]) == 1
        assert p["limitations"]["completenessPct"] > 50
