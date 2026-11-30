"""Адаптер API-Sports на реальных образцах ответов (tests/fixtures/api_sports)."""

import json
from datetime import date, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Competition, Match, ProviderMatchLink, SyncRun
from app.providers.api_sports import ApiSportsClient, map_status, normalize_game, normalize_league
from app.providers.base import ProviderError, QuotaExceeded
from app.services.coverage import coverage_rows, render_markdown, update_coverage
from app.services.sync import sync_games_by_date

FIX = Path(__file__).parent / "fixtures" / "api_sports"
SPORTS = ("football", "hockey", "basketball", "volleyball")


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeApi:
    """Транспорт httpx: отдаёт фикстуры, считает запросы, умеет сбоить."""

    def __init__(self, sport: str, remaining: int = 90, fail_first: list[httpx.Response] | None = None) -> None:
        self.sport = sport
        self.remaining = remaining
        self.calls: list[str] = []
        self.fail_first = list(fail_first or [])
        self.seen_keys: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        self.seen_keys.add(request.headers.get("x-apisports-key", ""))
        if request.url.path == "/status":
            return httpx.Response(200, json={"errors": [], "response": {"requests": {"current": 100 - self.remaining, "limit_day": 100}}})
        if self.fail_first:
            return self.fail_first.pop(0)
        self.remaining -= 1
        headers = {"x-ratelimit-requests-remaining": str(self.remaining)}
        if request.url.path == "/leagues":
            return httpx.Response(200, json=load(f"{self.sport}_leagues.json"), headers=headers)
        return httpx.Response(200, json=load(f"{self.sport}_games.json"), headers=headers)


def client_for(fake: FakeApi, **kw: object) -> ApiSportsClient:
    return ApiSportsClient(fake.sport, "secret-key", transport=httpx.MockTransport(fake), sleep=lambda _s: None, **kw)


@pytest.mark.parametrize("sport", SPORTS)
def test_normalize_real_samples(sport: str) -> None:
    for item in load(f"{sport}_games.json")["response"]:
        m = normalize_game(item, sport)
        assert m.sport == sport and m.external_id and m.league_external_id
        assert m.start_time.tzinfo == timezone.utc
        assert m.home.name and m.away.name
        assert map_status(m.provider_status) is not None, m.provider_status
        if m.status == "finished":
            assert m.score_home is not None and m.score_away is not None
            assert m.periods, "у завершённого матча есть детализация периодов"
        if m.status == "upcoming":
            assert m.score_home is None


def test_period_details_per_sport() -> None:
    hk = next(normalize_game(i, "hockey") for i in load("hockey_games.json")["response"] if i["status"]["short"] == "FT")
    assert hk.periods[0]["label"] == "1-й период" and isinstance(hk.periods[0]["home"], int)
    vb = next(normalize_game(i, "volleyball") for i in load("volleyball_games.json")["response"] if i["status"]["short"] == "FT")
    assert vb.periods[0]["label"] == "1-я партия"
    bk = next(normalize_game(i, "basketball") for i in load("basketball_games.json")["response"] if i["status"]["short"] == "FT")
    assert bk.score_home == sum(p["home"] for p in bk.periods if p["home"] is not None)


def test_status_mapping() -> None:
    assert map_status("NS") == "upcoming" and map_status("TBD") == "upcoming"
    assert map_status("PST") == "postponed" and map_status("CANC") == "cancelled"
    assert map_status("AOT") == "finished" and map_status("S3") == "live"
    assert map_status("???") is None


def test_league_current_season_is_not_last_in_list() -> None:
    raw = {"league": {"id": 1, "name": "X"}, "country": {"name": "Y"},
           "seasons": [{"year": 2026, "current": True, "coverage": {"odds": True}}, {"year": 2020, "current": False}]}
    info = normalize_league(raw, "football")
    assert info.current_season == "2026" and info.coverage["odds"] is True


def test_quota_reserve_blocks_request() -> None:
    fake = FakeApi("football", remaining=10)
    with client_for(fake, reserve=10, initial_remaining=10) as c, pytest.raises(QuotaExceeded):
        c.games_by_date(date(2026, 11, 29))
    assert fake.calls == []  # запрос не отправлен, /status тоже (он расходует квоту)


def test_quota_learned_from_headers_then_enforced() -> None:
    fake = FakeApi("football", remaining=12)
    with client_for(fake, reserve=10) as c:
        c.games_by_date(date(2026, 11, 29))  # остаток неизвестен — запрос разрешён
        assert c.remaining_today == 11
        c.games_by_date(date(2026, 11, 30))
        with pytest.raises(QuotaExceeded):
            c.games_by_date(date(2026, 12, 1))
    assert "/status" not in fake.calls


def test_retry_on_429_and_rate_limit_error_in_body() -> None:
    fake = FakeApi("hockey", fail_first=[
        httpx.Response(429),
        httpx.Response(200, json={"errors": {"rateLimit": "Too many requests"}, "response": []}),
    ])
    with client_for(fake) as c:
        matches, _ = c.games_by_date(date(2026, 11, 29))
    assert matches and fake.calls.count("/games") == 3


def test_plan_error_in_body_not_retried_and_key_not_leaked() -> None:
    fake = FakeApi("basketball", fail_first=[httpx.Response(200, json={"errors": {"plan": "Free plans do not have access to this season"}, "response": []})])
    with client_for(fake) as c, pytest.raises(ProviderError) as exc:
        c.games_by_date(date(2026, 11, 29))
    assert "plan" in str(exc.value) and "secret-key" not in str(exc.value)
    assert fake.calls.count("/games") == 1
    assert fake.seen_keys == {"secret-key"}


def test_per_minute_throttle() -> None:
    sleeps: list[float] = []
    now = [0.0]
    fake = FakeApi("volleyball", remaining=90)
    c = ApiSportsClient("volleyball", "k", transport=httpx.MockTransport(fake), sleep=sleeps.append, clock=lambda: now[0])
    for _ in range(11):
        c.leagues()
    assert sleeps and sleeps[0] > 50  # 11-й запрос в ту же минуту ждёт


def test_sync_saves_only_catalog_leagues_and_is_idempotent() -> None:
    fake = FakeApi("football")
    with SessionLocal() as db, client_for(fake) as c:
        run1 = sync_games_by_date(db, c, date(2026, 11, 29))
        assert run1.status == "ok", run1.details
        ours = {str(i["league"]["id"]) for i in load("football_games.json")["response"]}
        mapped = {(comp.provider_ids or {}).get("api-sports") for comp in db.scalars(select(Competition))}
        assert run1.items_saved == len([i for i in load("football_games.json")["response"] if str(i["league"]["id"]) in mapped])
        assert run1.items_saved < run1.items_received  # чужие лиги отфильтрованы
        assert run1.requests_made == 1 and run1.quota_remaining is not None

        run2 = sync_games_by_date(db, c, date(2026, 11, 29))
        links = db.scalars(select(ProviderMatchLink).where(ProviderMatchLink.sport == "football",
                                                           ProviderMatchLink.provider == "api-sports")).all()
        assert len(links) == run2.items_saved == run1.items_saved  # без дублей

        match = db.get(Match, links[0].match_id)
        assert match is not None and match.is_demo is False
        p = match.payload
        assert p["analyticsAvailable"] is False and p["prediction"]["odds"] is None
        assert p["weather"]["applicable"] is False and "недоступны" in p["weather"]["noteIfNotApplicable"]
        assert p["provider"]["name"] == "api-sports"
        assert ours  # фикстура не пустая


def test_sync_records_skipped_run_on_quota() -> None:
    fake = FakeApi("hockey", remaining=5)
    with SessionLocal() as db, client_for(fake, reserve=10, initial_remaining=5) as c:
        run = sync_games_by_date(db, c, date(2026, 11, 29))
        assert run.status == "skipped" and "резерв" in (run.error or "")
        assert db.get(SyncRun, run.id) is not None


def test_coverage_report() -> None:
    fake = FakeApi("volleyball")
    with SessionLocal() as db, client_for(fake) as c:
        update_coverage(db, "volleyball", c.leagues())
        rows = {r["id"]: r for r in coverage_rows(db)}
        assert rows["vb-ita-top-men"]["state"] == "найден" and rows["vb-ita-top-men"]["season"]
        assert rows["bk-vtb-united-league"]["state"] == "не найден у поставщика"
        assert rows["tn-wta-1000"]["state"].startswith("нет у поставщика")
        md = render_markdown(list(rows.values()))
        assert "| volleyball | SuperLega (мужчины) |" in md
