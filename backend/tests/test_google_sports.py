"""Google Sports (SerpApi): нормализация, сопоставление, кеш, квота, ошибки, карточки матчей.
Фикстуры — реальные ответы 29.11.2026, очищенные от ключа и ссылок (tests/fixtures/serpapi)."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import (
    Competition,
    CompetitionStat,
    ExternalEntityLink,
    ExternalGame,
    Match,
    ProviderMatchLink,
    SerpApiRequest,
    StandingsSnapshot,
    SyncRun,
    utcnow,
)
from app.providers.serpapi import SerpApiClient, SerpApiError, sanitize, sports_params
from app.services import google_sports_sync as gs
from app.services.google_search import parse_date, results, sports_results_summary

FIX = Path(__file__).parent / "fixtures" / "serpapi"


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _football_serpapi_rollback(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """SerpApi для футбола по умолчанию выключен (источник — Flashscore); модуль проверяется в режиме отката."""
    monkeypatch.setenv("FOOTBALL_SERPAPI_ENABLED", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("FOOTBALL_SERPAPI_ENABLED", raising=False)
    get_settings.cache_clear()


def serp_settings(**kw) -> Settings:  # noqa: ANN003
    return Settings(**{**get_settings().model_dump(), "serpapi_key": "test-key", "serpapi_enabled": True,
                       "football_serpapi_enabled": True,
                       "serpapi_daily_limit": 7, "serpapi_monthly_limit": 250, "serpapi_monthly_reserve": 30, **kw})


class FakeSerp:
    """Подставной клиент: отдаёт фикстуры по kgmid/tab, считает платные вызовы."""

    def __init__(self, error: SerpApiError | None = None) -> None:
        self.calls: list[dict] = []
        self.error = error
        self.billed_requests = 0

    def account(self) -> dict:
        return {"plan_searches_left": 240, "searches_per_month": 250, "plan_renewal_date": "2026-12-29"}

    def search(self, params: dict) -> dict:
        self.calls.append(params)
        if self.error:
            raise self.error
        name = {("/m/09gqx", "sn"): "laliga_standings", ("/m/09gqx", "gm"): "laliga_games",
                ("/m/09gqx", "st"): "laliga_stats", ("/m/03ykpkx", "sn"): "khl_standings"}.get((params.get("kgmid"), params.get("tab")))
        return load(name) if name else load("volleyball_search")


@pytest.fixture(autouse=True)
def clean():
    def wipe() -> None:
        with SessionLocal() as db:
            for model in (CompetitionStat, StandingsSnapshot):
                db.execute(delete(model))
            db.execute(delete(ExternalGame))
            db.execute(delete(ProviderMatchLink).where(ProviderMatchLink.provider == "google"))
            db.execute(delete(ExternalEntityLink))
            db.execute(delete(SerpApiRequest))
            db.execute(delete(SyncRun).where(SyncRun.kind.in_(("serp_account",))))
            db.execute(delete(Match).where(Match.id.like("gs-%")))
            db.commit()
    wipe()
    yield
    wipe()


def confirm_laliga(db) -> None:
    db.add(ExternalEntityLink(provider="google", entity_type="competition", internal_ref="fb-esp-la-liga", external_id="/m/09gqx",
                              name="La Liga", sport="football", status="confirmed", evidence={"rule": "wikidata"}))
    db.commit()


def add_match(db, mid: str, home: tuple[str, str], away: tuple[str, str], start, status="upcoming", score=None) -> None:
    db.add(Match(id=mid, sport="football", competition_id="fb-esp-la-liga", date=start.date().isoformat(), start_time=start,
                 status=status, is_demo=False, payload={"id": mid, "participantA": home[1], "participantB": away[1],
                                                        "tournament": "Примера", "status": status, "score": score,
                                                        "provider": {"homeId": home[0], "awayId": away[0]}}))
    db.commit()


# --- нормализация ---------------------------------------------------------------------------

def test_normalize_laliga_standings() -> None:
    t = gs.normalize_standings(load("laliga_standings"))
    assert t["seasonName"] == "2026–27" and t["seasonKgmid"]
    rows = t["groups"][0]["rows"]
    assert len(rows) == 20 and rows[0]["participant"] == "Barcelona"
    r = rows[0]
    assert (r["played"], r["wins"], r["draws"], r["losses"], r["goalsFor"], r["goalsAgainst"], r["points"]) == (13, 12, 0, 1, 51, 15, 36)
    assert r["form"] == ["W", "L", "W", "W", "W"] and r["kgmid"] == "/m/0hvgt"
    assert rows[-1]["note"] == "Relegation"


def test_normalize_khl_divisions_without_rank() -> None:
    t = gs.normalize_standings(load("khl_standings"))
    assert len(t["groups"]) == 4 and sum(len(g["rows"]) for g in t["groups"]) == 22
    first = t["groups"][0]["rows"][0]
    assert first["position"] == 1 and first["positionFromOrder"] is True
    assert first["draws"] is None and first["overtimeLosses"] is not None and first["diff"]
    assert t["groups"][0]["name"] == "Группа 1 · дивизион 1"  # источник не даёт названий


def test_normalize_games_and_stats() -> None:
    games = gs.normalize_games(load("laliga_games"))
    assert games and all(len(g["teams"]) == 2 and g["kgmid"] for g in games)
    assert {g["status"] for g in games} <= {"finished", "upcoming", "live"}
    athletic = next(g for g in games if g["teams"][0]["name"] == "Athletic Club")
    assert athletic["venue"] == "San Mamés Stadium"  # хозяева — первые (проверено по стадионам)
    stats = gs.normalize_stats(load("laliga_stats"))
    assert [c["category"] for c in stats] == ["Goals", "Assists", "Yellow cards", "Red cards"]
    assert stats[0]["players"][0]["name"] == "Raphinha" and stats[0]["players"][0]["value"] == 15


def test_volleyball_search_has_no_structured_table() -> None:
    body = load("volleyball_search")
    s = sports_results_summary(body)
    assert s["present"] and s["standings_rows"] == 0 and s["games"] == 0
    assert results(body)[0]["link"].startswith("https://")


def test_parse_date_never_invents() -> None:
    now = utcnow()
    assert (now - parse_date("3 days ago", now)).days == 3
    assert parse_date("Nov 27, 2026").day == 27
    assert parse_date("вчера вечером") is None


# --- сопоставление --------------------------------------------------------------------------

def test_match_team_rules() -> None:
    teams = {"530": "Atletico Madrid", "531": "Athletic Club", "529": "Barcelona", "543": "Real Betis"}
    assert gs.match_team(teams, "FC Barcelona", "Barcelona")[:2] == ("529", "confirmed")
    assert gs.match_team(teams, "Atlético Madrid", "Atlético")[:2] == ("530", "confirmed")  # без диакритики
    assert gs.match_team(teams, "Atlético")[:2] == ("530", "probable")  # начало названия; Athletic Club — другое слово
    assert gs.match_team(teams, "Real Betis Balompié", "Betis")[1] in ("confirmed", "probable")
    assert gs.match_team(teams, "Levante UD", "Levante")[0] is None
    # общий город не связывает разные клубы
    assert gs.match_team({"901": "RCD Espanyol de Barcelona"}, "FC Barcelona", "Barcelona")[0] is None
    # краткое имя — начало нашего названия
    hk = {"1": "SKA St. Petersburg", "2": "CSKA Moscow", "3": "Dynamo Moscow", "4": "Dinamo Minsk"}
    assert gs.match_team(hk, "SKA")[:2] == ("1", "probable")
    assert gs.match_team(hk, "CSKA")[:2] == ("2", "probable")
    assert gs.match_team({"5": "Dynamo Moscow", "6": "Dynamo Riga"}, "Dynamo")[1] == "ambiguous"


# --- квота и кеш ----------------------------------------------------------------------------

def test_budget_limits() -> None:
    s = serp_settings(serpapi_daily_limit=2)
    with SessionLocal() as db:
        assert gs.budget(db, s).allowed
        for i in range(2):
            db.add(SerpApiRequest(cache_key=f"k{i}", engine="google_sports", purpose="t", params={}, status="ok", billed=True))
        db.commit()
        b = gs.budget(db, s)
        assert not b.allowed and "дневной" in b.reason
        assert not gs.budget(db, serp_settings(serpapi_enabled=False)).allowed
        db.add(SyncRun(provider="serpapi", sport="all", kind="serp_account", status="ok",
                       details={"plan_searches_left": 31}, started_at=utcnow() - timedelta(minutes=1)))
        db.commit()
        b = gs.budget(db, serp_settings(serpapi_daily_limit=10))
        assert not b.allowed and "резерв" in b.reason


def test_fetch_cache_stale_and_persistence() -> None:
    s = serp_settings()
    fake = FakeSerp()
    params = sports_params("/m/09gqx", "football", "league", "standings")
    with SessionLocal() as db:
        first = gs.fetch(db, fake, s, params, "standings", timedelta(hours=48))
        assert first.origin == "fresh" and len(fake.calls) == 1
        again = gs.fetch(db, fake, s, params, "standings", timedelta(hours=48))
        assert again.origin == "cache" and len(fake.calls) == 1  # кеш в БД — переживает перезапуск
        row = db.scalar(select(SerpApiRequest))
        assert row.billed and "api_key" not in json.dumps(row.params)
        row.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
        exhausted = serp_settings(serpapi_daily_limit=1)
        stale = gs.fetch(db, fake, exhausted, params, "standings", timedelta(hours=48))
        assert stale.origin == "stale" and stale.data and "квота" in stale.reason and len(fake.calls) == 1


def test_fetch_pending_dedup_and_errors() -> None:
    s = serp_settings()
    params = sports_params("/m/09gqx", "football", "league", "games")
    with SessionLocal() as db:
        db.add(SerpApiRequest(cache_key=gs.cache_key(params), engine="google_sports", purpose="games", params={}, status="pending"))
        db.commit()
        fake = FakeSerp()
        got = gs.fetch(db, fake, s, params, "games", timedelta(hours=1))
        assert got.origin == "none" and "выполняется" in got.reason and fake.calls == []
        db.execute(delete(SerpApiRequest))
        db.commit()
        got = gs.fetch(db, FakeSerp(SerpApiError("SerpApi 401: неверный ключ", status_code=401)), s, params, "games", timedelta(hours=1))
        row = db.scalar(select(SerpApiRequest))
        assert got.data is None and row.status == "error" and row.billed is False
        got = gs.fetch(db, FakeSerp(SerpApiError("SerpApi: Google Sports hasn't returned any results for this search.", billed=True)),
                       s, sports_params("/m/09gqx", "football", "league", "players"), "players", timedelta(hours=72))
        empty = db.scalar(select(SerpApiRequest).where(SerpApiRequest.status == "empty"))
        assert empty is not None and empty.billed  # «нет данных» кешируется, повторно не спрашиваем


def test_client_errors_and_sanitize() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "account" in request.url.path:
            return httpx.Response(200, json={"api_key": "secret-xyz", "account_email": "a@b.c", "plan_searches_left": 10})
        if request.url.params.get("q") == "limit":
            return httpx.Response(429, json={"error": "Your account has run out of searches."})
        return httpx.Response(401, json={"error": "Invalid API key secret-xyz"})

    with SerpApiClient("secret-xyz", transport=httpx.MockTransport(handler)) as c:
        info = c.account()
        assert "api_key" not in info and "account_email" not in info and info["plan_searches_left"] == 10
        with pytest.raises(SerpApiError) as exc:
            c.search({"engine": "google", "q": "x"})
        assert exc.value.status_code == 401 and "secret-xyz" not in str(exc.value)
        with pytest.raises(SerpApiError) as exc:
            c.search({"engine": "google", "q": "limit"})
        assert exc.value.retryable and exc.value.status_code == 429
    clean = sanitize({"search_parameters": {"api_key": "k", "q": "x"}, "search_metadata": {"id": "1", "raw_html_file": "u"}})
    assert clean == {"search_parameters": {"q": "x"}, "search_metadata": {"id": "1"}}


# --- интеграция ------------------------------------------------------------------------------

def test_standings_games_link_and_cards() -> None:
    s = serp_settings()
    fake = FakeSerp()
    now = utcnow()
    with SessionLocal() as db:
        confirm_laliga(db)
        games = gs.normalize_games(load("laliga_games"))
        g = next(x for x in games if x["status"] == "finished")
        start = gs._parse_time(g["startTime"])
        home, away = g["teams"]
        # Наш матч из API-Sports с тем же временем, но наш счёт отличается — конфликт фиксируется, не заменяется
        add_match(db, "gs-1", ("900", home["name"]), ("901", away["name"]), start, "finished", "9:9")
        add_match(db, "gs-2", ("900", home["name"]), ("902", "Real Madrid"), now + timedelta(days=2))

        comp = db.get(Competition, "fb-esp-la-liga")
        snap, got = gs.refresh_standings(db, fake, comp, s)
        assert got.origin == "fresh" and snap.season_name == "2026–27"
        n, _ = gs.refresh_games(db, fake, comp, s)
        assert n == len(games)
        linked = db.scalar(select(ExternalGame).where(ExternalGame.match_id == "gs-1"))
        assert linked is not None and linked.data["homeFirst"] is True and linked.data["conflict"]["ours"] == "9:9"
        assert db.get(Match, "gs-1").payload["score"] == "9:9"
        # повтор — без дубликатов и без новых запросов
        gs.refresh_games(db, fake, comp, s)
        assert db.query(ExternalGame).count() == n and len(fake.calls) == 2

        rows, source = gs.standings_block(db, db.get(Match, "gs-2"))
        assert len(rows) == 20 and "Google Sports" in source and "устарели" not in source
        assert any(r["isHighlighted"] for r in rows)
        snap.valid_until = now - timedelta(minutes=1)
        db.commit()
        assert "устарели" in gs.standings_block(db, db.get(Match, "gs-2"))[1]


def test_enrich_uses_google_table_and_reason_without_it() -> None:
    from app.services.match_context import enrich_match

    s = serp_settings()
    with SessionLocal() as db:
        add_match(db, "gs-3", ("529", "Barcelona"), ("541", "Real Madrid"), utcnow() + timedelta(days=1))
        enrich_match(db, db.get(Match, "gs-3"))
        p = db.get(Match, "gs-3").payload
        assert p["standings"] == [] and "не сопоставлен" in p["standingsSource"]
        confirm_laliga(db)
        gs.refresh_standings(db, FakeSerp(), db.get(Competition, "fb-esp-la-liga"), s)
        enrich_match(db, db.get(Match, "gs-3"))
        p = db.get(Match, "gs-3").payload
        assert len(p["standings"]) == 20 and p["standingsSource"].startswith("Google Sports")
        assert "Турнирная таблица" not in p["limitations"]["missingBlocks"]


def test_run_sync_without_serpapi_or_dry_run_makes_no_requests() -> None:
    with SessionLocal() as db:
        confirm_laliga(db)
        report = gs.run_sync(db, serp_settings(serpapi_enabled=False), None, competition_ids=["fb-esp-la-liga"])
        assert report.requests == 0 and db.query(SerpApiRequest).count() == 0
        report = gs.run_sync(db, serp_settings(), None, competition_ids=["fb-esp-la-liga"], dry_run=True)
        assert report.requests == 0 and any("dry-run" in line for line in report.lines)


def test_run_sync_respects_max_requests() -> None:
    fake = FakeSerp()
    with SessionLocal() as db:
        confirm_laliga(db)
        report = gs.run_sync(db, serp_settings(), fake, competition_ids=["fb-esp-la-liga"], max_requests=1, include_stats=True)
        assert report.requests == 1 and len(fake.calls) == 1


def test_snippet_certainty_capped() -> None:
    from app.ai.news import NewsFact, NewsResult, cap_certainty
    from app.models import Publication

    pubs = {"P1": Publication(source_id="google-search", title="t", summary="s"), "P2": Publication(source_id="bbc-football", title="t", summary="s")}
    r = NewsResult(relevant_publications=["P1", "P2"], facts=[
        NewsFact(publication_id="P1", team="home", kind="injury", statement="x", certainty="confirmed"),
        NewsFact(publication_id="P2", team="home", kind="injury", statement="y", certainty="confirmed")])
    cap_certainty(r, pubs)
    assert [f.certainty for f in r.facts] == ["reported", "confirmed"]


def test_api_key_is_redacted_from_http_logs() -> None:
    import logging

    from app.providers.serpapi import RedactApiKey, install_log_redaction

    install_log_redaction()
    assert any(isinstance(f, RedactApiKey) for f in logging.getLogger("httpx").filters)
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, "HTTP Request: GET %s", (
        "https://serpapi.com/account.json?api_key=supersecret123&x=1",), None)
    RedactApiKey().filter(record)
    assert "supersecret123" not in record.getMessage() and "api_key=***&x=1" in record.getMessage()
