"""Перелёты, отдых, турнирная ситуация и потери в обосновании («как настоящий прогноз»)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import delete

from app.ai.team_places import TeamCities, TeamCity
from app.db import SessionLocal
from app.models import GeoCache, SyncRun, TeamPlace
from app.providers.open_meteo import Location
from app.services import rationale, travel
from tests.test_flashscore_odds import settings

START = datetime(2027, 3, 10, 19, 0, tzinfo=timezone.utc)
COORDS = {"london": (51.50853, -0.12574, "GB"), "liverpool": (53.41058, -2.97794, "GB"), "novosibirsk": (55.0415, 82.9346, "RU")}


class FakeGeo:
    def geocode(self, city, country_code):  # noqa: ANN001, ANN201
        c = COORDS.get(city.lower())
        return Location(name=city, latitude=c[0], longitude=c[1], country_code=c[2]) if c else None


class FakeAI:
    def __init__(self, items):  # noqa: ANN001
        self.items, self.calls = items, 0
        self.responses = SimpleNamespace(parse=self._parse)

    def _parse(self, **kw):  # noqa: ANN003, ANN202
        self.calls += 1
        assert kw["tools"][0]["type"] == "web_search"
        return SimpleNamespace(output_parsed=TeamCities(items=self.items))


def _clean(db) -> None:  # noqa: ANN001
    db.execute(delete(TeamPlace))
    db.execute(delete(GeoCache).where(GeoCache.query_key.in_([f"{k}|{v[2]}" for k, v in COORDS.items()] + ["atlantis|XX"])))
    db.execute(delete(SyncRun).where(SyncRun.kind == "team_places"))
    db.commit()


def test_home_cities_found_by_ai_verified_by_map_and_cached() -> None:
    teams = [{"name": "Тоттенхэм", "sport": "football", "country": "Англия"}, {"name": "Ливерпуль", "sport": "football"},
             {"name": "Фантом", "sport": "football"}]
    ai = FakeAI([TeamCity(index=1, team="Тоттенхэм", city="London", country_code="gb"),
                 TeamCity(index=2, team="Ливерпуль", city="Liverpool", country_code="GB"),
                 TeamCity(index=3, team="Фантом", city="Atlantis", country_code="XX")])  # нет на карте — не принимается
    s = settings(openai_api_key="sk-test")
    with SessionLocal() as db:
        _clean(db)
        assert travel.ensure_places(db, s, teams, ai_client=ai, geo_client=FakeGeo(), now=START) == 2
        assert travel.place(db, "football", "Тоттенхэм").city == "London"
        assert travel.place(db, "football", "Фантом") is None  # «Атлантида» не найдена на карте
        assert travel.km(travel.place(db, "football", "Ливерпуль"), travel.place(db, "football", "Тоттенхэм")) in range(280, 300)
        assert travel.ensure_places(db, s, teams, ai_client=ai, geo_client=FakeGeo(), now=START) == 0
        assert ai.calls == 1  # повторно ничего не ищется (и отклонённую команду — только через 14 дней)
        _clean(db)


def test_schedule_and_story_points() -> None:
    s = settings(openai_api_key="sk-test")
    card = {
        "participantA": "Тоттенхэм", "participantB": "Фулхэм",
        "recentA": [{"date": "2027-03-06", "homeOrAway": "home", "opponent": "Арсенал", "outcome": "W", "score": "2:0"}],
        "recentB": [{"date": "2027-03-08", "homeOrAway": "away", "opponent": "Ливерпуль", "outcome": "L", "score": "0:2"},
                    {"date": "2027-03-04", "homeOrAway": "home", "opponent": "X", "outcome": "W", "score": "1:0"}],
        "standings": [
            {"position": 1, "participant": "Лидер", "points": 40, "played": 20, "note": "Проход дальше - Лига чемпионов"},
            {"position": 4, "participant": "Четвёртый", "points": 33, "played": 20, "note": "Проход дальше - Лига чемпионов"},
            {"position": 7, "participant": "Тоттенхэм", "points": 31, "played": 20, "note": None},
            {"position": 16, "participant": "Фулхэм", "points": 20, "played": 20, "note": None},
            {"position": 18, "participant": "Восемнадцатый", "points": 17, "played": 20, "note": "Вылет - Чемпионшип"},
        ],
        "injuries": {"sideA": [], "sideB": [{"name": "Иванов", "reason": "Травма"}, {"name": "Петров"}, {"name": "Сидоров"}],
                     "source": "Flashscore"},
    }
    with SessionLocal() as db:
        _clean(db)
        travel.ensure_places(db, s, [{"name": n, "sport": "football"} for n in ("Тоттенхэм", "Фулхэм", "Ливерпуль")],
                             ai_client=FakeAI([TeamCity(index=1, team="Тоттенхэм", city="London", country_code="GB"),
                                               TeamCity(index=2, team="Фулхэм", city="London", country_code="GB"),
                                               TeamCity(index=3, team="Ливерпуль", city="Liverpool", country_code="GB")]),
                             geo_client=FakeGeo(), now=START)
        sched = travel.schedule(db, card, "football", START)
        _clean(db)
    assert sched["away"]["restDays"] == 2 and sched["away"]["km"] in range(280, 300) and sched["away"]["games7d"] == 2
    assert sched["home"]["restDays"] == 4 and "km" not in sched["home"] or sched["home"]["km"] < 50
    leg = {"participantA": "Тоттенхэм", "participantB": "Фулхэм", "sport": "football", "outcomeText": "Победа Тоттенхэм",
           "selection": {"market": "win", "side": "home", "line": None}}
    p = {x["kind"]: x for x in rationale.build(card, leg, sched)}
    mot = [x["text"] for x in rationale.build(card, leg, sched) if x["kind"] == "motivation"]
    assert mot[0] == ("Турнир: Тоттенхэм — 7-е место, 31 очко после 20 матчей: до зоны «Лига чемпионов» 2 очка, "
                      "запас над зоной «Чемпионшип» 14 очков, от лидера 9 очков.")
    assert "запас над зоной «Чемпионшип» 3 очка" in mot[1]
    assert p["absences"]["text"].startswith("Потери: у Фулхэм не сыграют 3 — Иванов (травма), Петров, Сидоров")
    assert p["absences"]["stance"] == "for"  # у соперника на 3 потери больше
    sched_texts = [x["text"] for x in rationale.build(card, leg, sched) if x["kind"] == "schedule"]
    assert any("Фулхэм — 2 дня отдыха, прошлый матч на выезде (с Ливерпуль); перелёт Liverpool → London около 2" in t
               for t in sched_texts)
    assert p["rest_gap"]["stance"] == "for" and "на 2 дня больше отдыха" in p["rest_gap"]["text"]


def test_ai_answers_matched_by_index_even_with_echoed_hints() -> None:
    """ИИ повторяет пояснения из запроса («Тоттенхэм (football, …)») — сопоставление по номеру и по названию без скобок."""
    s = settings(openai_api_key="sk-test")
    teams = [{"name": "Тоттенхэм", "sport": "football", "country": "Англия"}, {"name": "Ливерпуль", "sport": "football"}]
    ai = FakeAI([TeamCity(index=1, team="Тоттенхэм — football, страна турнира: Англия", city="London", country_code="GB"),
                 TeamCity(index=7, team="Ливерпуль (football)", city="Liverpool", country_code="GB")])  # неверный номер
    with SessionLocal() as db:
        _clean(db)
        assert travel.ensure_places(db, s, teams, ai_client=ai, geo_client=FakeGeo(), now=START) == 2
        _clean(db)


def test_geocode_accepts_only_populated_places() -> None:
    import httpx

    from app.providers.open_meteo import OpenMeteoClient

    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.params["name"]
        if name == "Nizhny Novgorod":  # Open-Meteo знает по этому написанию только аэропорт
            return httpx.Response(200, json={"results": [{"name": "Аэропорт", "feature_code": "AIRP", "latitude": 56.2, "longitude": 43.8}]})
        return httpx.Response(200, json={"results": [{"name": "Нижний Новгород", "feature_code": "PPLA", "latitude": 56.33,
                                                      "longitude": 44.0, "country_code": "RU"}]})

    with OpenMeteoClient(transport=httpx.MockTransport(handler)) as geo:
        assert geo.geocode("Nizhny Novgorod", "RU") is None
        assert geo.geocode("Нижний Новгород", "RU").name == "Нижний Новгород"
