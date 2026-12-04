"""Winline.kz: разбор рынков, привязка матчей, коэффициенты как дополнительный поставщик."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.db import SessionLocal
from app.models import Match, ProviderMatchLink, SyncRun
from app.providers.winline import WinlineClient, parse_event
from app.services import winline_sync as wl
from app.services.flashscore_odds import mirror_to_snapshots
from app.services.odds import latest_quotes
from tests.test_flashscore_odds import MARKET, add_quotes, make_match, settings


def o(oid: int, odds: float, active: bool = True) -> dict:
    return {"id": oid, "odds": odds, "state": 1, "active": active}


def mk(mid: int, outcomes: list[dict], spec: str = "") -> dict:
    return {"id": mid, "state": 1, "status": 1, "specifiers": spec, "outcomes": outcomes}


def event(eid: int, start: datetime, home: str, away: str, markets: list[dict], product: str = "prematch") -> dict:
    return {"id": eid, "product": product, "scheduled": int(start.timestamp() * 1000),
            "competitors": [{"name": away, "qualifier": "away"}, {"name": home, "qualifier": "home"}],
            "markets": markets}


FOOTBALL = [
    mk(1, [o(1, 1.96), o(2, 3.4), o(3, 4.1)]),
    mk(18, [o(12, 2.18), o(13, 1.68)], "total=2.5"),
    mk(16, [o(1714, 2.26), o(1715, 1.59)], "hcp=-1.5"),
    mk(68, [o(12, 1.8), o(13, 2.0)], "total=1.5"),  # 1-й тайм — не берём
    mk(18, [o(12, 1.5, active=False), o(13, 2.5)], "total=3.5"),
]


def test_parse_football_handicap_from_home_and_swapped() -> None:
    odds = parse_event(event(1, datetime.now(timezone.utc), "А", "Б", FOOTBALL), "football")
    got = {(o.market, o.period, o.side, o.line, o.value) for o in odds}
    assert ("win", "regular_time", "draw", None, Decimal("3.4")) in got
    assert ("total", "regular_time", "over", Decimal("2.5"), Decimal("2.18")) in got
    # hcp=-1.5 — с позиции хозяев: П1(−1.5), П2(+1.5)
    assert ("handicap", "regular_time", "home", Decimal("-1.5"), Decimal("2.26")) in got
    assert ("handicap", "regular_time", "away", Decimal("1.5"), Decimal("1.59")) in got
    assert ("total", "regular_time", "over", Decimal("3.5"), Decimal("1.5")) not in got  # неактивная котировка
    assert len(odds) == 8 and all(o.bookmaker == "Winline.kz" for o in odds)
    swapped = {(o.side, o.line) for o in parse_event(event(1, datetime.now(timezone.utc), "Б", "А", FOOTBALL), "football", True)
               if o.market == "handicap"}
    assert swapped == {("away", Decimal("-1.5")), ("home", Decimal("1.5"))}


def test_parse_basketball_overtime_and_volleyball_points() -> None:
    bb = [mk(1, [o(1, 1.07), o(2, 27), o(3, 9)]), mk(219, [o(4, 1.06), o(5, 9)]),
          mk(225, [o(12, 1.66), o(13, 2.14)], "total=171.5"),
          mk(236, [o(12, 1.5), o(13, 2.4)], "quarternr=1|total=41.5")]  # четверть — не берём
    got = {(o.market, o.period, o.side, o.line) for o in parse_event(event(2, datetime.now(timezone.utc), "А", "Б", bb), "basketball")}
    assert ("win", "match", "home", None) in got and ("win", "regular_time", "draw", None) in got
    assert ("total", "match", "over", Decimal("171.5")) in got and len(got) == 7
    vb = [mk(186, [o(4, 1.33), o(5, 2.87)]), mk(237, [o(1714, 1.8), o(1715, 1.9)], "hcp=-8.5"),
          mk(237, [o(1714, 1.5), o(1715, 2.4)], "hcp=-1.5"), mk(238, [o(12, 1.85), o(13, 1.85)], "total=179.5")]
    got = {(o.market, o.period, o.line) for o in parse_event(event(3, datetime.now(timezone.utc), "А", "Б", vb), "volleyball")}
    assert ("handicap", "match_points", Decimal("-8.5")) in got and ("handicap", "match_points", Decimal("8.5")) in got
    assert ("handicap", "match_points", Decimal("-1.5")) not in got  # партии или очки — не различить
    assert ("total", "match_points", Decimal("179.5")) in got


def test_link_refresh_merge_and_removal() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=10)
    s = settings(winline_enabled=True, winline_request_interval_sec=0)
    with SessionLocal() as db:
        fm = make_match(db, "WLKZ1", start)
        add_quotes(db, fm, now, MARKET)
        mirror_to_snapshots(db, fm)
        match = db.get(Match, fm.match_id)
        home, away = match.payload["participantA"], match.payload["participantB"]
        db.commit()
        ev = event(117000001, start + timedelta(minutes=5), home, away, FOOTBALL)
        state = {"listed": True}
        bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            bodies.append(body)
            q = body["query"]
            if "sport_id" in q:
                return httpx.Response(200, json=[ev] if q["sport_id"] == 149 else [])
            return httpx.Response(200, json=[ev] if state["listed"] else [])

        client = WinlineClient(interval_sec=0, max_requests=20, transport=httpx.MockTransport(handler), sleep=lambda _: None)
        run = wl.link_events(db, s, now, client=client)
        assert run.status == "ok" and run.details["counts"]["new"] == 1
        assert db.query(ProviderMatchLink).filter_by(provider="winline", match_id=match.id).one().external_id == "117000001"

        orun = wl.refresh_odds(db, s, now=now, client=client)
        assert orun.status == "ok" and orun.details["counts"]["updated"] == 1
        assert bodies[-1]["query"] == {"id": {"$in": [117000001]}} and "markets" in bodies[-1]["with"]
        books = {q.bookmaker for q in latest_quotes(db, match.id)}
        assert {"1xBet.kz", "Winline.kz"} <= books  # Flashscore не затёрт Winline'ом и наоборот

        # повтор без изменений — без новой записи о получении, только время проверки
        n_runs = db.query(SyncRun).filter_by(provider="winline", kind="odds").count()
        later = now + timedelta(minutes=10)
        assert wl.refresh_odds(db, s, now=later, client=client).details["counts"]["same"] == 1
        assert db.query(SyncRun).filter_by(provider="winline", kind="odds").count() == n_runs

        # «Обновить» по матчу — не чаще раза в минуту
        assert wl.refresh_odds(db, s, [match.id], now=later, client=client) is None

        # матч пропал из линии — котировки Winline сняты
        state["listed"] = False
        assert wl.refresh_odds(db, s, now=later + timedelta(minutes=10), client=client).details["counts"]["removed"] == 1
        books = {q.bookmaker for q in latest_quotes(db, match.id)}
        assert "Winline.kz" not in books and "1xBet.kz" in books
        client.close()
        db.rollback()


def test_refresh_skips_mismatched_link() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=5)
    s = settings(winline_enabled=True, winline_request_interval_sec=0)
    with SessionLocal() as db:
        mid = "as-volleyball-WLKZ2"
        db.add(Match(id=mid, sport="volleyball", competition_id="fb-eng-premier-league", date=start.date().isoformat(),
                     start_time=start, status="upcoming", is_demo=False,
                     payload={"participantA": "Оренбург", "participantB": "Енисей Красноярск"}))
        db.add(ProviderMatchLink(provider="winline", sport="volleyball", external_id="555", match_id=mid, source_updated_at=now))
        db.commit()
        evs = [event(555, start, "Зенит", "Динамо", [mk(186, [o(4, 1.7), o(5, 2.1)])])]
        client = WinlineClient(interval_sec=0, max_requests=3, sleep=lambda _: None,
                               transport=httpx.MockTransport(lambda r: httpx.Response(200, json=evs)))
        run = wl.refresh_odds(db, s, [mid], now=now, client=client)
        assert run.details["counts"]["mismatch"] == 1
        assert not [q for q in latest_quotes(db, mid) if q.provider == "winline"]
        client.close()
        db.rollback()
        db.query(ProviderMatchLink).filter(ProviderMatchLink.match_id == mid).delete()
        db.query(Match).filter(Match.id == mid).delete()
        db.commit()
