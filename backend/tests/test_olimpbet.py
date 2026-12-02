"""Olimpbet: разбор рынков, привязка матчей, коэффициенты как дополнительный поставщик."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

from app.db import SessionLocal
from app.models import Match, ProviderMatchLink
from app.providers.olimpbet import OlimpbetClient, parse_event
from app.services import olimpbet_sync as ol
from app.services.express import best_candidate
from app.services.flashscore_odds import mirror_to_snapshots
from app.services.odds import latest_quotes
from tests.test_flashscore_odds import MARKET, add_quotes, make_match, settings


def p(out: int, odd: float, line: str | None = None) -> dict:
    return {"outcomeTypeId": out, "parameters": [{"type": "PARAMETER_VALUE", "value": line}] if line else [],
            "odd": odd, "suspended": None, "tradingStatus": "PROBABILITY_TRADING"}


def event(eid: int, start: datetime, home: str, away: str, markets: list[dict]) -> dict:
    return {"id": eid, "eventDate": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "homeCompetitorIds": [1],
            "competitors": [{"id": 1, "name": home, "type": "TEAM"}, {"id": 2, "name": away, "type": "TEAM"}],
            "probabilities": {"markets": markets}}


FOOTBALL = [
    {"marketId": 1000, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1000, 1.95), p(1001, 3.5), p(1002, 4.0)]},
    {"marketId": 1003, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1006, 2.2, "2.5"), p(1007, 1.72, "2.5")]},
    {"marketId": 1004, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1008, 1.9, "-0.5"), p(1009, 2.0, "0.5")]},
    {"marketId": 1222, "originalCategoryStatus": "CATEGORY_TRADING", "probabilities": [p(1, 1.9, "9.5")]},  # угловые — не берём
]


def test_parse_football_markets_and_swapped_sides() -> None:
    odds = parse_event(event(1, datetime.now(timezone.utc), "А", "Б", FOOTBALL), "football")
    got = {(o.market, o.period, o.side, o.line, o.value) for o in odds}
    assert ("win", "regular_time", "home", None, Decimal("1.95")) in got
    assert ("total", "regular_time", "over", Decimal("2.5"), Decimal("1.72")) in got
    assert ("handicap", "regular_time", "home", Decimal("-0.5"), Decimal("1.9")) in got
    assert len(odds) == 7 and all(o.bookmaker == "Olimpbet" and o.selectable for o in odds)
    swapped = {(o.market, o.side, o.line) for o in parse_event(event(1, datetime.now(timezone.utc), "Б", "А", FOOTBALL), "football", True)}
    assert ("handicap", "away", Decimal("-0.5")) in swapped and ("total", "over", Decimal("2.5")) in swapped


def test_parse_volleyball_drops_small_point_handicaps_and_basketball_uses_overtime() -> None:
    vb = [{"marketId": 1004, "probabilities": [p(1008, 2.0, "2.5"), p(1009, 1.8, "-2.5"), p(1008, 1.9, "4.5")]},
          {"marketId": 1003, "probabilities": [p(1007, 1.9, "180.5")]}]
    odds = parse_event(event(2, datetime.now(timezone.utc), "А", "Б", vb), "volleyball")
    assert {(o.market, o.period, o.line) for o in odds} == {("handicap", "match_points", Decimal("4.5")),
                                                          ("total", "match_points", Decimal("180.5"))}
    bb = [{"marketId": 1060, "probabilities": [p(1147, 1.7), p(1148, 2.2)]},
          {"marketId": 1076, "probabilities": [p(1190, 1.9, "180.5")]}]
    assert {(o.market, o.period, o.side) for o in parse_event(event(3, datetime.now(timezone.utc), "А", "Б", bb), "basketball")} == {
        ("win", "match", "home"), ("win", "match", "away"), ("total", "match", "over")}


def test_link_refresh_and_merge_with_flashscore_quotes() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=10)
    s = settings(olimpbet_enabled=True, olimpbet_request_interval_sec=0, odds_bookmakers=["1xBet", "Winline", "Olimpbet"])
    with SessionLocal() as db:
        fm = make_match(db, "OLB1", start)
        add_quotes(db, fm, now, MARKET)
        mirror_to_snapshots(db, fm)
        match = db.get(Match, fm.match_id)
        home, away = match.payload["participantA"], match.payload["participantB"]
        db.commit()
        ev = event(777, start + timedelta(minutes=5), home, away, FOOTBALL)

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/events":
                items = [ev] if request.url.params["sport-ids"] == "100" else []
                return httpx.Response(200, json={"items": items})
            assert request.url.path == "/api/events/777"
            return httpx.Response(200, json=ev)

        client = OlimpbetClient(interval_sec=0, max_requests=10, transport=httpx.MockTransport(handler), sleep=lambda _: None)
        run = ol.link_events(db, s, now, client=client)
        assert run.status == "ok" and run.details["counts"]["new"] == 1
        assert db.query(ProviderMatchLink).filter_by(provider="olimpbet", match_id=match.id).one().external_id == "777"

        orun = ol.refresh_match_odds(db, s, match.id, now=now, client=client)
        assert orun.status == "ok" and orun.items_received == 7
        quotes = latest_quotes(db, match.id)
        books = {q.bookmaker for q in quotes}
        assert {"1xBet.kz", "Olimpbet"} <= books  # Flashscore не затёрт Olimpbet'ом и наоборот
        cand = best_candidate(match, quotes, s)
        # «больше 2.5»: у 1xBet 1.70 не проходил правило выгодности (1.70 × 0.558 < 0.95), у Olimpbet 1.72 проходит
        # и вероятнее форы −0.5 → выбран; вероятность — по 4 конторам
        assert (cand.quote.market, cand.quote.side, cand.quote.line) == ("total", "over", Decimal("2.5"))
        assert cand.quote.bookmaker == "Olimpbet" and cand.odds == Decimal("1.72") and cand.view.bookmakers == 4
        assert [q.bookmaker for q in cand.compare] == ["Olimpbet", "1xBet.kz"]
        client.close()
        db.rollback()


def test_disabled_olimpbet_makes_no_requests() -> None:
    with SessionLocal() as db:
        assert ol.make_client(db, settings(olimpbet_enabled=False), 5) is None


def test_loose_matching_same_kickoff_one_team_or_similar_spelling() -> None:
    from types import SimpleNamespace

    m = SimpleNamespace(payload={"participantA": "Бельвиль Сенаторс", "participantB": "Уилкс-Берри"})
    assert ol.orientation(m, "Бельвиль Сенаторс", "УБ/Скрэнтон Пингвинс") is None  # строгий проход не принимает
    assert ol.loose_orientation(m, "Бельвиль Сенаторс", "УБ/Скрэнтон Пингвинс") is False
    w = SimpleNamespace(payload={"participantA": "Экзачибаси (Ж)", "participantB": "Tovuz (Ж)"})
    assert ol.loose_orientation(w, "Туран Товуз (жен)", "Экзаджибаши (жен)") is True  # похоже + обратный порядок
    men = SimpleNamespace(payload={"participantA": "Зенит", "participantB": "Динамо"})
    assert ol.loose_orientation(men, "Зенит (жен)", "Динамо (жен)") is None  # пол не совпал
    assert ol.similar("ChKS Chelm", "ХКС Хелм") and ol.similar("Гранд-Рэпидс", "Гранд-Рапидс Гриффинс")
    assert not ol.similar("Торонто", "Монреаль")


def test_latin_names_transliterated() -> None:
    from types import SimpleNamespace

    assert ol.same_name("KNRC (Ж)", "КНРК (жен)") and ol.similar("Palmberg Schwerin (Ж)", "Шверинер (жен)")
    m = SimpleNamespace(payload={"participantA": "Альянс Воллей (Ж)", "participantB": "KNRC (Ж)"})
    assert ol.loose_orientation(m, "Штутгарт (жен)", "КНРК (жен)") is False


def test_only_allowed_bookmakers_are_used(monkeypatch) -> None:
    import app.config as cfg

    now = datetime.now(timezone.utc).replace(microsecond=0)
    with SessionLocal() as db:
        fm = make_match(db, "ALLOW1", now + timedelta(hours=10))
        add_quotes(db, fm, now, MARKET)  # 1xBet.kz, Fonbet.kz, Oinabet
        mirror_to_snapshots(db, fm)
        s = settings(odds_allowed_bookmakers=["1xBet", "Winline", "Olimpbet"])
        monkeypatch.setattr(cfg, "get_settings", lambda: s)
        books = {q.bookmaker for q in latest_quotes(db, fm.match_id)}
        assert books == {"1xBet.kz"}  # Fonbet и Oinabet не участвуют ни в оценке, ни в показе
        db.rollback()


def test_home_competitor_defines_side_one() -> None:
    from app.providers.olimpbet import competitor_names

    ev = {"competitors": [{"id": 809, "name": "Сочи", "type": "TEAM"}, {"id": 812, "name": "Торпедо НН", "type": "TEAM"}],
          "homeCompetitorIds": [812]}
    assert competitor_names(ev) == ("Торпедо НН", "Сочи")
    ev["homeCompetitorIds"] = []
    assert competitor_names(ev) == ("Сочи", "Торпедо НН")


def test_mirrored_odds_are_detected(monkeypatch) -> None:
    from app.providers.api_sports_odds import NormalizedOdd
    from app.services.odds import Quote

    def nq(side, v):
        return NormalizedOdd(bookmaker="Olimpbet", provider_bet_id="ol:1000", provider_label=side, market="win",
                             period="regular_time", side=side, line=None, value=Decimal(v), selectable=True,
                             source_updated_at=None)

    ref = [Quote(bookmaker=b, market="win", period="regular_time", side=s, line=None, value=Decimal(v), selectable=True,
                 fetched_at=datetime.now(timezone.utc), source_updated_at=None, provider_label=s, provider="flashscore")
           for b in ("1xBet.kz", "Winline.ru") for s, v in (("home", "1.48"), ("draw", "5.3"), ("away", "6.01"))]
    monkeypatch.setattr("app.services.odds.latest_quotes", lambda db, mid: ref)
    assert ol.mirrored(None, "m", [nq("home", "5.87"), nq("draw", "5.18"), nq("away", "1.44")]) is True
    assert ol.mirrored(None, "m", [nq("home", "1.44"), nq("draw", "5.18"), nq("away", "5.87")]) is False


def test_refresh_uses_same_name_rules_as_loose_linking() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=5)
    s = settings(olimpbet_enabled=True, olimpbet_request_interval_sec=0)
    with SessionLocal() as db:
        mid = "as-volleyball-OREN"
        db.add(Match(id=mid, sport="volleyball", competition_id="fb-eng-premier-league", date=start.date().isoformat(), start_time=start,
                     status="upcoming", is_demo=False, payload={"participantA": "Оренбург", "participantB": "Енисей Красноярск"}))
        db.add(ProviderMatchLink(provider="olimpbet", sport="volleyball", external_id="555", match_id=mid, source_updated_at=now))
        db.commit()
        markets = [{"marketId": 1001, "probabilities": [p(1003, 1.7), p(1004, 2.1)]}]
        ev = event(555, start, "Оренбуржье", "Енисей", markets)
        client = OlimpbetClient(interval_sec=0, max_requests=3, sleep=lambda _: None,
                                transport=httpx.MockTransport(lambda r: httpx.Response(200, json=ev)))
        run = ol.refresh_match_odds(db, s, mid, now=now, client=client)
        assert run.status == "ok" and run.items_received == 2
        client.close()
        db.rollback()


def test_near_equal_odds_are_not_flipped(monkeypatch) -> None:
    from app.providers.api_sports_odds import NormalizedOdd
    from app.services.odds import Quote

    def nq(side, v):
        return NormalizedOdd(bookmaker="Olimpbet", provider_bet_id="ol:1001", provider_label=side, market="win",
                             period="match", side=side, line=None, value=Decimal(v), selectable=True, source_updated_at=None)

    ref = [Quote(bookmaker="1xBet.kz", market="win", period="match", side=s, line=None, value=Decimal(v), selectable=True,
                 fetched_at=datetime.now(timezone.utc), source_updated_at=None, provider_label=s, provider="flashscore")
           for s, v in (("home", "2.10"), ("away", "1.67"))]
    monkeypatch.setattr("app.services.odds.latest_quotes", lambda db, mid: ref)
    assert ol.mirrored(None, "m", [nq("home", "1.86"), nq("away", "1.92")]) is False


def test_live_score_oriented_to_our_home_and_shown_while_fresh() -> None:
    """Живой счёт Olimpbet — с позиции его хозяина (homeCompetitorIds); у нас хозяин может быть другим —
    счёт и периоды разворачиваются. Показывается, пока свежий (≤ 10 мин), и не поверх итога."""
    from app.providers.olimpbet import live_info

    now = datetime(2027, 2, 1, 19, 30, tzinfo=timezone.utc)
    s = settings(olimpbet_enabled=True, olimpbet_request_interval_sec=0)
    with SessionLocal() as db:
        mid = "fs-football-LIVE1"
        db.add(Match(id=mid, sport="football", competition_id="fb-eng-premier-league", date="2027-02-01",
                     start_time=now - timedelta(minutes=70), status="upcoming", is_demo=False,
                     payload={"sport": "football", "participantA": "Реал Сосьедад", "participantB": "Реал Мадрид",
                              "status": "upcoming", "score": None, "periodScores": []}))
        db.add(ProviderMatchLink(provider="olimpbet", sport="football", external_id="9379128", match_id=mid, source_updated_at=now))
        db.commit()
        # у Olimpbet хозяин — Реал Мадрид (список и homeCompetitorIds указывают на него), счёт 2:0 в его пользу
        live = {"items": [{"id": 9379128, "competitors": [{"id": 36, "name": "Реал Мадрид", "type": "TEAM"},
                                                          {"id": 37, "name": "Реал Сосьедад", "type": "TEAM"}],
                           "homeCompetitorIds": [36], "live": True,
                           "statistics": [{"code": "current_time", "value": "68:01"}, {"code": "score", "value": "2:0"},
                                          {"code": "scores_by_periods", "value": "0:0, 2:0"}]}]}
        assert live_info(live["items"][0], "football")["clock"] == "69′"
        client = OlimpbetClient(interval_sec=0, max_requests=3, sleep=lambda _: None,
                                transport=httpx.MockTransport(lambda r: httpx.Response(200, json=live)))
        assert ol.live_scores(db, s, now=now, client=client) == 1
        client.close()
        m = db.get(Match, mid)
        assert m.payload["live"]["score"] == "0:2" and m.payload["live"]["periods"] == [[0, 0], [0, 2]]
        shown = ol.live_overlay(m.payload, m.status, now + timedelta(minutes=5))
        assert shown["status"] == "live" and shown["score"] == "0:2" and shown["liveClock"] == "69′"
        assert [p["label"] for p in shown["periodScores"]] == ["1-й тайм", "2-й тайм"]
        assert ol.live_overlay(m.payload, m.status, now + timedelta(minutes=11))["score"] is None  # устарел
        assert ol.live_overlay(m.payload, "finished", now)["status"] == "upcoming"  # итог важнее живого счёта
        db.rollback()
        db.query(ProviderMatchLink).filter(ProviderMatchLink.match_id == mid).delete()
        db.query(Match).filter(Match.id == mid).delete()
        db.commit()
