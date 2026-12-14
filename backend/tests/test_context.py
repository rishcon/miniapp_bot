"""Погода (Open-Meteo), новости (RSS) и извлечение сведений из новостей."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import delete, select

from app.ai.explainer import build_facts
from app.ai.news import NewsFact, NewsResult, candidates, extract_match_news, rule_aliases, split_aliases, validate
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import GeoCache, Match, NewsExtraction, Publication, SyncRun, TeamAlias, WeatherSnapshot, utcnow
from app.providers.base import ProviderError
from app.providers.open_meteo import OpenMeteoClient
from app.providers.rss import Feed, parse_feed
from app.services.news import collect_feeds
from app.services.weather import update_match_weather

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title><![CDATA[Dortmund star ruled out for Leverkusen clash]]></title>
<link>https://example.com/a1</link><description><![CDATA[<p>Forward <b>injured</b>, out for 3 weeks.</p>]]></description>
<pubDate>__PUB__</pubDate></item>
<item><title>No link item</title><link>javascript:alert(1)</link></item>
<item><title>Ajax news</title><link>https://example.com/a2</link><description>Ajax won.</description></item>
</channel></rss>"""

# Дата публикации — вчера: старые новости удаляются через RETENTION_DAYS, фиксированная дата «стареет»
RSS = RSS.replace(b"__PUB__", format_datetime(datetime.now(timezone.utc) - timedelta(days=1)).encode())

BOMB = b"""<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<rss><channel><item><title>&lol2;</title><link>https://x</link></item></channel></rss>"""


def test_parse_feed_cleans_and_filters() -> None:
    items = parse_feed(RSS)
    assert [i.url for i in items] == ["https://example.com/a1", "https://example.com/a2"]
    assert items[0].summary == "Forward injured , out for 3 weeks."
    assert items[0].published_at.tzinfo is not None


def test_parse_feed_rejects_entity_bomb() -> None:
    with pytest.raises(ProviderError):
        parse_feed(BOMB)


def test_collect_feeds_dedupes() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=RSS))
    feed = Feed("test-feed", "Test", "https://example.com/rss", "en", ("football",))
    with SessionLocal() as db:
        db.execute(delete(Publication).where(Publication.source_id == "test-feed"))
        db.commit()
        first = collect_feeds(db, [feed], transport=transport)
        second = collect_feeds(db, [feed], transport=transport)
        assert first == {"test-feed": 2} and second == {"test-feed": 0}
        db.execute(delete(Publication).where(Publication.source_id == "test-feed"))
        db.execute(delete(SyncRun).where(SyncRun.kind == "rss"))
        db.commit()


# --- погода ------------------------------------------------------------------

class MeteoApi:
    def __init__(self, found: bool = True) -> None:
        self.found, self.params = found, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.params.append(dict(request.url.params))
        if "geocoding" in request.url.host:
            results = [{"name": "Дортмунд", "latitude": 51.5, "longitude": 7.47, "country_code": "DE"}] if self.found else []
            return httpx.Response(200, json={"results": results} if results else {})
        hour = request.url.params["start_date"]
        times = [f"{hour}T{h:02d}:00" for h in range(24)]
        n = len(times)
        return httpx.Response(200, json={"hourly": {
            "time": times, "temperature_2m": [3.4] * n, "precipitation_probability": [80] * n, "precipitation": [1.2] * n,
            "wind_speed_10m": [6.3] * n, "relative_humidity_2m": [90] * n, "weather_code": [63] * n}})


@pytest.fixture()
def match():
    start = utcnow() + timedelta(hours=12)
    payload = {"id": "ctx-1", "sport": "football", "participantA": "Borussia Dortmund", "participantB": "Bayer Leverkusen",
               "tournament": "Бундеслига", "city": "Dortmund", "startTimeIso": start.isoformat(), "status": "upcoming"}
    with SessionLocal() as db:
        _clean(db)
        db.add(Match(id="ctx-1", sport="football", competition_id="fb-ger-bundesliga", date=start.date().isoformat(),
                     start_time=start, status="upcoming", is_demo=False, payload=payload))
        db.commit()
    yield "ctx-1"
    with SessionLocal() as db:
        _clean(db)


def _clean(db) -> None:
    db.execute(delete(WeatherSnapshot).where(WeatherSnapshot.match_id == "ctx-1"))
    db.execute(delete(NewsExtraction).where(NewsExtraction.match_id == "ctx-1"))
    db.execute(delete(Match).where(Match.id == "ctx-1"))
    db.execute(delete(GeoCache))
    db.execute(delete(Publication).where(Publication.source_id == "bbc-football", Publication.url.like("https://t/%")))
    db.execute(delete(TeamAlias).where(TeamAlias.team_name.in_(["Borussia Dortmund", "Bayer Leverkusen"])))
    db.commit()


def test_weather_block_with_country_filter(match) -> None:
    api = MeteoApi()
    with SessionLocal() as db, OpenMeteoClient(transport=httpx.MockTransport(api)) as client:
        snap = update_match_weather(db, client, db.get(Match, match))
        assert snap is not None and float(snap.wind_ms) == 6.3
        w = db.get(Match, match).payload["weather"]
        assert w["applicable"] and w["temperatureC"] == 3 and w["condition"] == "дождь" and w["precipitationPct"] == 80
        assert "Open-Meteo" in w["source"] and "Открыт ли стадион" in w["source"]
        assert api.params[0]["countryCode"] == "DE"  # страна из каталога турнира
        # координаты города кешируются
        update_match_weather(db, client, db.get(Match, match))
        assert sum("name" in p for p in api.params) == 1


def test_weather_city_not_found_is_unavailable(match) -> None:
    with SessionLocal() as db, OpenMeteoClient(transport=httpx.MockTransport(MeteoApi(found=False))) as client:
        assert update_match_weather(db, client, db.get(Match, match)) is None
        w = db.get(Match, match).payload["weather"]
        assert w["applicable"] is False and "не найден" in w["noteIfNotApplicable"]


# --- новости -----------------------------------------------------------------

def test_aliases() -> None:
    assert "Dortmund" in rule_aliases("Borussia Dortmund")
    assert "Lakers" in rule_aliases("Los Angeles Lakers")
    assert split_aliases(["Knicks, Никс, NYK", "Нью-Йорк Никс (НБА)"]) == ["Knicks", "Никс", "NYK", "Нью-Йорк Никс"]


class FakeOpenAI:
    def __init__(self, result: NewsResult) -> None:
        self.result, self.calls = result, []
        self.responses = SimpleNamespace(parse=self._parse)

    def _parse(self, **kw):  # noqa: ANN003, ANN202
        self.calls.append(kw)
        if kw["text_format"].__name__ == "AliasList":
            out = SimpleNamespace(aliases=["Боруссия Дортмунд", "Байер"])
        else:
            out = self.result
        return SimpleNamespace(output_parsed=out, output=[], usage=SimpleNamespace(input_tokens=500, output_tokens=100),
                               model="gpt-test", status="completed")


def _pub(db, url: str, title: str, summary: str) -> Publication:
    pub = Publication(source_id="bbc-football", url=url, title=title, summary=summary, language="en",
                      published_at=utcnow() - timedelta(hours=2))
    db.add(pub)
    db.commit()
    return pub


def test_news_extraction_flow(match) -> None:
    s = Settings(**{**get_settings().model_dump(), "openai_api_key": "sk-test", "openai_model": "gpt-test"})
    result = NewsResult(relevant_publications=["P1"], facts=[
        NewsFact(publication_id="P1", team="home", kind="injury", statement="Нападающий «Боруссии» выбыл на 3 недели.", certainty="reported")])
    fake = FakeOpenAI(result)
    with SessionLocal() as db:
        _pub(db, "https://t/1", "Dortmund forward ruled out", "Out for 3 weeks with a hamstring injury.")
        _pub(db, "https://t/2", "Ajax beat PSV", "Unrelated.")
        m = db.get(Match, match)
        row = extract_match_news(db, m, s, client=fake)
        assert row.status == "ok"
        payload = db.get(Match, match).payload
        assert payload["news"][0]["url"] == "https://t/1" and "сообщают СМИ" in payload["news"][0]["summary"]
        assert payload["newsFacts"][0]["source"] == "BBC Sport"
        calls = len(fake.calls)
        extract_match_news(db, db.get(Match, match), s, client=fake)  # те же публикации — без вызова
        assert len(fake.calls) == calls

        facts = build_facts({"totalOdds": 3.1, "status": "preliminary", "legs": [{
            "matchId": match, "participantA": "Borussia Dortmund", "participantB": "Bayer Leverkusen", "tournament": "Бундеслига",
            "startTimeIso": payload["startTimeIso"], "outcomeText": "Тотал меньше (3.5)", "gamePeriod": "Основное время",
            "odds": 1.75, "oddsQuote": {"bookmaker": "1xBet", "fetchedAt": payload["startTimeIso"]}, "status": "preliminary"}]},
            matches={match: payload})
        news_fact = next(f for f in facts["facts"] if f["id"] == "L1.news1")
        assert "BBC Sport" not in news_fact["text"] and "По сообщениям СМИ" in news_fact["text"]  # без названий источников


def test_news_validation_rejects_invented_numbers() -> None:
    pubs = {"P1": Publication(title="Dortmund forward ruled out", summary="Out for 3 weeks.")}
    bad = NewsResult(relevant_publications=["P1"], facts=[
        NewsFact(publication_id="P1", team="home", kind="injury", statement="Выбыл на 6 недель, пропустит 12 матчей.", certainty="reported")])
    assert any("числа" in p for p in validate(bad, pubs))
    unknown = NewsResult(relevant_publications=["P7"], facts=[])
    assert validate(unknown, pubs)


def test_candidates_match_by_alias(match) -> None:
    with SessionLocal() as db:
        _pub(db, "https://t/3", "Боруссия Дортмунд объявила состав", "")
        _pub(db, "https://t/4", "Барселона", "")
        found = candidates(db, db.get(Match, match), ["Боруссия Дортмунд", "Dortmund"], ["Leverkusen"])
        assert [p.url for p in found] == ["https://t/3"]
