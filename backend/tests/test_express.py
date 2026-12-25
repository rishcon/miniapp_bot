"""Сборка экспрессов (market-v1) и жизненный цикл: проверка, расчёт, история."""

import itertools
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import (
    ExpressItem,
    ExpressReport,
    ExpressReportVersion,
    HistoryEvent,
    HistoryExpress,
    Match,
    NotificationOutbox,
    OddsSnapshot,
    ProviderMatchLink,
    SyncRun,
    User,
)
from app.providers.api_sports import ApiSportsClient
from app.providers.api_sports_odds import normalize_odds, parse_value
from app.services.express import build_expresses, choose_expresses, total_odds
from app.services.lifecycle import express_result, express_status, run_rechecks, settle, settle_selection
from app.services.odds import fair_probabilities, fetch_match_odds, latest_quotes

FIX = Path(__file__).parent / "fixtures" / "api_sports"
NOW = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)  # 07:00 Алматы
DAY = "2026-12-05"
BOOKS = ["1xBet", "Pinnacle", "Marathonbet", "Bet365"]


def test_parse_value() -> None:
    assert parse_value("1x2", "Home") == ("home", None)
    assert parse_value("moneyline", "Draw") is None
    assert parse_value("total", "Over 2.5") == ("over", Decimal("2.5"))
    # линия в подписи — с позиции хозяев: «Away +1.5» = фора гостей −1.5
    assert parse_value("handicap", "Away +1.5") == ("away", Decimal("-1.5"))
    assert parse_value("handicap", "Away -1.25") == ("away", Decimal("1.25"))
    assert parse_value("handicap", "Home -0.75") == ("home", Decimal("-0.75"))
    assert str(parse_value("handicap", "Away +0")[1]) == "0"
    assert parse_value("team_total_away", "Under 1.5") == ("away_under", Decimal("1.5"))
    assert parse_value("total", "Exactly 2") is None


@pytest.mark.parametrize("sport", ["football", "hockey", "basketball", "volleyball"])
def test_normalize_real_odds_has_1xbet_and_all_markets(sport: str) -> None:
    item = json.loads((FIX / f"{sport}_odds.json").read_text(encoding="utf-8"))["response"][0]
    odds = normalize_odds(item, sport)
    markets = {o.market for o in odds if o.bookmaker == "1xBet"}
    assert {"win", "handicap", "total"} <= markets
    assert all(o.value > 1 for o in odds)


@pytest.mark.parametrize("sport", ["football", "hockey", "basketball", "volleyball"])
def test_handicap_pairs_have_sane_margin_on_real_odds(sport: str) -> None:
    """Пара «хозяева L / гости −L» — один рынок: сумма 1/коэф. даёт обычную маржу 0–15% (неверная пара дала бы ~0.5–0.8)."""
    from app.services.odds import Quote, fair_probabilities

    item = json.loads((FIX / f"{sport}_odds.json").read_text(encoding="utf-8"))["response"][0]
    quotes = [Quote(o.bookmaker, o.market, o.period, o.side, o.line, o.value, True, NOW, None, o.provider_label)
              for o in normalize_odds(item, sport) if o.market == "handicap"]
    by_key = {(q.bookmaker, q.side, q.line): q for q in quotes}
    pairs = 0
    for q in quotes:
        if q.side != "home":
            continue
        other = by_key.get((q.bookmaker, "away", -q.line + 0))
        if other is None:
            continue
        overround = 1 / float(q.value) + 1 / float(other.value)
        assert 1.0 <= overround <= 1.15, (q.bookmaker, q.line, q.value, other.value)
        pairs += 1
    assert pairs > 0
    assert fair_probabilities(quotes)


def test_fair_probabilities_remove_margin() -> None:
    from app.services.odds import Quote

    q = lambda side, v: Quote("bk", "win", "regular_time", side, None, Decimal(v), True, NOW, None, side)  # noqa: E731
    fair = fair_probabilities([q("home", "2.10"), q("draw", "3.40"), q("away", "3.60")])
    assert abs(sum(fair.values()) - 1) < 1e-9
    # неполный рынок (нет ничьей) не оценивается
    assert fair_probabilities([q("home", "2.10"), q("away", "3.60")]) == {}


def test_settle_selection() -> None:
    assert settle_selection("win", "home", None, 2, 1) == "won"
    assert settle_selection("win", "away", None, 1, 1) == "lost"
    assert settle_selection("total", "over", Decimal("2.5"), 2, 1) == "won"
    assert settle_selection("total", "under", Decimal("2.5"), 2, 1) == "lost"
    assert settle_selection("total", "over", Decimal("3"), 2, 1) == "refund"
    assert settle_selection("handicap", "home", Decimal("-1.5"), 3, 1) == "won"
    assert settle_selection("handicap", "away", Decimal("1.5"), 3, 1) == "lost"
    assert settle_selection("individual_total", "away_over", Decimal("0.5"), 3, 1) == "won"
    assert express_result(["won", "refund"]) == "won"
    assert express_result(["won", "pending"]) == "pending"
    assert express_result(["won", "lost", "pending"]) == "lost"
    assert express_result(["refund", "cancelled"]) == "refund"


def test_express_status_keeps_waiting_visible() -> None:
    legs = [{"status": "confirmed", "isChanged": True}, {"status": "awaiting_recheck"}]
    assert express_status(legs) == ("awaiting_recheck", True)


# --- синтетический день ------------------------------------------------------

def odds_item(home_odd: str, away_odd: str, draw_odd: str = "3.80", over: tuple[str, str] = ("1.90", "1.90")) -> dict:
    """Ответ /odds футбола: 1X2 и тотал 2.5 у четырёх букмекеров."""
    bets = [
        {"id": 1, "name": "Match Winner", "values": [{"value": "Home", "odd": home_odd}, {"value": "Draw", "odd": draw_odd}, {"value": "Away", "odd": away_odd}]},
        {"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": over[0]}, {"value": "Under 2.5", "odd": over[1]}]},
    ]
    return {"update": "2026-12-05T01:00:00+00:00", "bookmakers": [{"id": i, "name": b, "bets": bets} for i, b in enumerate(BOOKS)]}


class OddsApi:
    def __init__(self) -> None:
        self.odds: dict[str, dict | None] = {}
        self.lineups: dict[str, bool] = {}
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        h = {"x-ratelimit-requests-remaining": "80"}
        if request.url.path == "/odds":
            item = self.odds.get(request.url.params["fixture"])
            return httpx.Response(200, json={"errors": [], "response": [item] if item else []}, headers=h)
        if request.url.path == "/fixtures/lineups":
            ok = self.lineups.get(request.url.params["fixture"], False)
            team = {"team": {"name": "T"}, "formation": "4-3-3", "startXI": [{"player": {"name": f"P{i}", "pos": "M"}} for i in range(11)]}
            return httpx.Response(200, json={"errors": [], "response": [team, team] if ok else []}, headers=h)
        return httpx.Response(404)


@pytest.fixture()
def day():
    """Шесть футбольных матчей в 12:00–17:00 UTC; коэффициенты подобраны так,
    что кандидатами становятся фавориты с коэффициентом 1.60–1.90."""
    api = OddsApi()
    with SessionLocal() as db:
        _cleanup(db)
        if db.scalar(select(User).where(User.telegram_id == 111)) is None:
            db.add(User(telegram_id=111))
        ids = []
        for i in range(6):
            mid = f"t-fb-{i}"
            start = NOW + timedelta(hours=10 + i)
            payload = {
                "id": mid, "sport": "football", "competitionId": "fb-eng-premier-league", "tournament": "Английская Премьер-лига",
                "participantA": f"Home{i}", "participantB": f"Away{i}", "status": "upcoming", "date": DAY,
                "startTimeIso": start.isoformat().replace("+00:00", "Z"), "provider": {"externalId": f"9{i}"},
                "prediction": {"outcomeText": "Анализ не выполнен", "changeHistory": []}, "reports": {},
            }
            db.add(Match(id=mid, sport="football", competition_id="fb-eng-premier-league", date=DAY, start_time=start,
                         status="upcoming", is_demo=False, payload=payload))
            db.add(ProviderMatchLink(provider="api-sports", sport="football", external_id=f"9{i}", match_id=mid, source_updated_at=NOW))
            home = ["1.60", "1.65", "1.70", "1.75", "1.85", "1.90"][i]
            api.odds[f"9{i}"] = odds_item(home, "5.20")
            ids.append(mid)
        # матч, который начинается слишком скоро (меньше 8 часов) — не берётся
        soon = NOW + timedelta(hours=3)
        db.add(Match(id="t-fb-soon", sport="football", competition_id="fb-eng-premier-league", date=DAY, start_time=soon,
                     status="upcoming", is_demo=False, payload={**payload, "id": "t-fb-soon", "startTimeIso": soon.isoformat()}))
        db.add(ProviderMatchLink(provider="api-sports", sport="football", external_id="9soon", match_id="t-fb-soon", source_updated_at=NOW))
        api.odds["9soon"] = odds_item("1.30", "8.00")
        db.commit()
        client = ApiSportsClient("football", "k", transport=httpx.MockTransport(api), sleep=lambda _s: None)
        for mid in ids + ["t-fb-soon"]:
            fetch_match_odds(db, client, db.get(Match, mid))
    yield api, client, ids
    with SessionLocal() as db:
        _cleanup(db)


def _cleanup(db) -> None:
    reports = [r for r in db.scalars(select(ExpressReport.id).where(ExpressReport.date == DAY))]
    vids = list(db.scalars(select(ExpressReportVersion.id).where(ExpressReportVersion.report_id.in_(reports))))
    db.execute(delete(ExpressItem).where(ExpressItem.version_id.in_(vids)))
    db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.id.in_(vids)))
    db.execute(delete(ExpressReport).where(ExpressReport.id.in_(reports)))
    db.execute(delete(HistoryEvent).where(HistoryEvent.date == DAY))
    db.execute(delete(HistoryExpress).where(HistoryExpress.date == DAY))
    mids = list(db.scalars(select(Match.id).where(Match.id.like("t-fb-%"))))
    db.execute(delete(OddsSnapshot).where(OddsSnapshot.match_id.in_(mids)))
    db.execute(delete(ProviderMatchLink).where(ProviderMatchLink.match_id.in_(mids)))
    db.execute(delete(SyncRun).where(SyncRun.kind == "odds"))
    db.execute(delete(Match).where(Match.id.in_(mids)))
    db.execute(delete(NotificationOutbox))
    db.commit()


def settings_for_test() -> Settings:
    return Settings(**{**get_settings().model_dump(), "allowed_telegram_ids": [111]})


def test_odds_snapshots_store_only_changes(day) -> None:
    api, client, ids = day
    with SessionLocal() as db:
        before = db.query(OddsSnapshot).filter(OddsSnapshot.match_id == ids[0]).count()
        fetch_match_odds(db, client, db.get(Match, ids[0]))  # те же значения
        assert db.query(OddsSnapshot).filter(OddsSnapshot.match_id == ids[0]).count() == before
        api.odds["90"] = odds_item("1.55", "5.20")
        fetch_match_odds(db, client, db.get(Match, ids[0]))
        after = db.query(OddsSnapshot).filter(OddsSnapshot.match_id == ids[0]).count()
        assert after == before + len(BOOKS)  # новая строка только для изменившейся котировки
        home = [q for q in latest_quotes(db, ids[0]) if q.bookmaker == "1xBet" and q.side == "home"]
        assert home[0].value == Decimal("1.55")


def test_build_follows_customer_rules(day) -> None:
    _api, _client, ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        reports = build_expresses(db, s, DAY, NOW)
        assert 1 <= len(reports) <= 2
        used = []
        for r in reports:
            p = r.versions[-1].payload
            assert len(p["legs"]) == 2  # с 07.12.2026 — 2 события
            assert p["totalOdds"] >= s.express_build_min_total_odds >= 2.5  # сборка с запасом
            assert float(total_odds([Decimal(str(leg["odds"])) for leg in p["legs"]])) == p["totalOdds"]
            assert p["calculatedProbabilityPct"] is None and p["isDemo"] is False
            assert all(leg["oddsQuote"]["bookmaker"] == "1xBet" for leg in p["legs"])
            assert all(leg["matchId"] != "t-fb-soon" for leg in p["legs"])  # меньше 8 часов до начала
            assert all(leg["market"]["bookmakers"] >= 3 for leg in p["legs"])
            used += [leg["matchId"] for leg in p["legs"]]
            assert p["status"] == "preliminary"
            match = db.get(Match, p["legs"][0]["matchId"])
            assert match.payload["prediction"]["outcomeText"] == p["legs"][0]["outcomeText"]
            assert match.payload["reports"]["preliminary"]["odds"] == p["legs"][0]["odds"]
        assert len(used) == len(set(used))  # матч не повторяется между экспрессами
        # повторная сборка не создаёт лишних экспрессов
        assert build_expresses(db, s, DAY, NOW) == [] or len(reports) < 2


def test_no_express_when_odds_too_low(day) -> None:
    api, client, ids = day
    s = Settings(**{**settings_for_test().model_dump(), "express_leg_max_odds": 1.5})
    with SessionLocal() as db:
        assert build_expresses(db, s, DAY, NOW) == []  # не подгоняем: подходящих событий нет


def test_recheck_creates_new_version_and_requires_lineup(day) -> None:
    api, client, ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        report = build_expresses(db, s, DAY, NOW)[0]
        legs = report.versions[-1].payload["legs"]
        first, second = legs[0], legs[1]
        ext1 = db.get(Match, first["matchId"]).payload["provider"]["externalId"]
        ext2 = db.get(Match, second["matchId"]).payload["provider"]["externalId"]
        api.lineups[ext1] = True  # у первого состав опубликован
        api.odds[ext2] = {**odds_item("1.20", "9.00"), "bookmakers": [
            {"id": 0, "name": "1xBet", "bets": [{"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": "1.9"}, {"value": "Under 2.5", "odd": "1.9"}]}]}]}

        t1 = datetime.fromisoformat(first["startTimeIso"].replace("Z", "+00:00")) - timedelta(minutes=20)
        # весь экспресс проверяется сразу — за 30 минут до самого раннего матча, и поздний матч тоже
        assert run_rechecks(db, {"football": client}, s, t1) == 2
        db.refresh(report)
        v2 = report.versions[-1]
        assert v2.version == 2 and v2.previous_version_id == report.versions[0].id
        assert report.versions[0].payload["legs"][0]["status"] == "preliminary"  # первая версия не изменилась
        leg1 = v2.payload["legs"][0]
        assert leg1["status"] == "confirmed" and leg1["recheckedAt"]
        assert db.get(Match, first["matchId"]).payload["lineups"]["confirmed"] is True
        leg2 = v2.payload["legs"][1]
        assert leg2["status"] == "cancelled" and "снята" in leg2["changeReason"]
        assert v2.payload["status"] == "cancelled"
        stage = next(x for x in report.versions[0].payload["verificationStages"] if x["id"] == f"st-recheck-{second['matchId']}")
        assert stage["scheduledAt"] == (datetime.fromisoformat(first["startTimeIso"].replace("Z", "+00:00"))
                                        - timedelta(minutes=30)).isoformat().replace("+00:00", "Z")

        # повторный запуск ничего не делает (идемпотентность)
        assert run_rechecks(db, {"football": client}, s, t1 + timedelta(minutes=1)) == 0
        keys = [n.idempotency_key for n in db.scalars(select(NotificationOutbox))]
        assert any(k.startswith("recheck:") for k in keys) and len(keys) == len(set(keys))


def test_settle_writes_history(day) -> None:
    _api, _client, ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        report = build_expresses(db, s, DAY, NOW)[0]
        legs = report.versions[-1].payload["legs"]
        assert settle(db, s) >= 1
        hx = db.get(HistoryExpress, f"hx-{report.id}")
        assert hx.status == "pending"
        for leg in legs:  # хозяева побеждают 2:0
            m = db.get(Match, leg["matchId"])
            m.status = "finished"
            m.payload = {**m.payload, "status": "finished", "score": "2:0",
                         "periodScores": [{"label": "Основное время", "home": 2, "away": 0}]}
        db.commit()
        settle(db, s)
        db.refresh(hx)
        expected = [settle_selection(l["selection"]["market"], l["selection"]["side"],
                                     Decimal(l["selection"]["line"]) if l["selection"]["line"] else None, 2, 0) for l in legs]
        assert hx.status == express_result(expected)
        events = [e for e in db.scalars(select(HistoryEvent).where(HistoryEvent.date == DAY)) if e.id.startswith(f"he-{report.id}-")]
        assert len(events) == len(legs) and all(e.payload["actualScore"] == "2:0" for e in events)
        assert [e.status for e in sorted(events, key=lambda e: e.id)] == [
            s_ for _, s_ in sorted(zip([f"he-{report.id}-{l['matchId']}" for l in legs], expected))
        ]
        # повторный расчёт не переписывает итог
        before = sorted((e.id, e.status) for e in db.scalars(select(HistoryEvent).where(HistoryEvent.date == DAY)))
        settle(db, s)
        assert sorted((e.id, e.status) for e in db.scalars(select(HistoryEvent).where(HistoryEvent.date == DAY))) == before


def test_settle_completes_later_events_of_lost_express(day) -> None:
    """Экспресс решён проигрышем первого события, второй матч заканчивается позже: его итог дописывается в
    карточку «Истории», итог экспресса не меняется (13.12.2026: 39 событий оставались «ожидается»)."""
    _api, _client, ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        report = build_expresses(db, s, DAY, NOW)[0]
        first, second = report.versions[-1].payload["legs"][:2]

        def finish(leg, want):
            sel = leg["selection"]
            line = Decimal(sel["line"]) if sel["line"] else None
            for h, a in itertools.product(range(6), repeat=2):
                if want is None or settle_selection(sel["market"], sel["side"], line, h, a) == want:
                    m = db.get(Match, leg["matchId"])
                    m.status = "finished"
                    m.payload = {**m.payload, "status": "finished", "score": f"{h}:{a}",
                                 "periodScores": [{"label": "Основное время", "home": h, "away": a}]}
                    db.commit()
                    return
            raise AssertionError("нет подходящего счёта")

        finish(first, "lost")
        settle(db, s)
        hx = db.get(HistoryExpress, f"hx-{report.id}")
        assert hx.status == "lost"
        assert {l["matchId"]: l["status"] for l in hx.payload["legs"]}[second["matchId"]] == "pending"
        finish(second, None)
        settle(db, s)
        db.refresh(hx)
        nested = {l["matchId"]: l for l in hx.payload["legs"]}
        he = db.get(HistoryEvent, f"he-{report.id}-{second['matchId']}")
        assert hx.status == "lost" and nested[second["matchId"]]["status"] == he.status != "pending"
        assert nested[second["matchId"]]["actualScore"] == he.payload["actualScore"]
        assert nested[first["matchId"]]["status"] == "lost"


def test_choose_expresses_respects_limits() -> None:
    from types import SimpleNamespace as NS

    from app.services.express import Candidate
    from app.services.odds import MarketView, Quote

    cands = []
    for i, (odd, p) in enumerate([("1.80", .58), ("1.75", .6), ("1.70", .62), ("1.90", .55), ("1.85", .56), ("1.20", .85)]):
        q = Quote("1xBet", "win", "regular_time", "home", None, Decimal(odd), True, NOW, None, "Home")
        cands.append(Candidate(NS(id=f"m{i}", start_time=NOW + timedelta(hours=i)), q, MarketView("win", "regular_time", "home", None, [p, p, p])))
    s = settings_for_test()
    combos = choose_expresses(cands, s)
    assert len(combos) <= 2
    flat = [c.match.id for combo in combos for c in combo]
    assert len(flat) == len(set(flat))
    for combo in combos:
        assert 2 <= len(combo) <= 3 and total_odds(combo) >= Decimal("3.00")
    _ = itertools


def test_worker_build_skips_odds_when_day_is_full(day) -> None:
    from app import worker

    api, client, _ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        built = build_expresses(db, s, DAY, NOW)
    if len(built) < s.express_max_per_day:
        pytest.skip("в синтетическом дне собрался один экспресс")
    calls_before = len(api.calls)
    worker.build_if_due({"football": client}, s, NOW + timedelta(minutes=1))
    assert len(api.calls) == calls_before  # квота не тратится
    with SessionLocal() as db:
        runs = list(db.scalars(select(SyncRun).where(SyncRun.kind == "build", SyncRun.params["date"].as_string() == DAY)))
        assert runs and all(r.status == "skipped" for r in runs)
        db.execute(delete(SyncRun).where(SyncRun.kind == "build"))
        db.commit()


def _experts(db, mid: str, sel: dict, n: int) -> None:
    from app.models import ExpertTip

    m = db.get(Match, mid)
    for i in range(n):
        db.add(ExpertTip(site="stavka", external_id=f"{mid}-{sel['side']}-{i}", sport="football", home="H", away="A",
                         start_time=m.start_time, pick_raw="x", author=f"a{i}", author_stats={}, selection=sel, match_id=mid))
    db.commit()


HOME = {"market": "win", "period": "regular_time", "side": "home", "line": None}
AWAY = {"market": "win", "period": "regular_time", "side": "away", "line": None}
OVER35 = {"market": "total", "period": "regular_time", "side": "over", "line": "3.5"}


def test_express_experts_filter_second_needs_support_and_replace(day) -> None:
    """Эксперты против — событие снимается; второй экспресс — только если все его события поддержаны;
    пересборка дня — новая версия тех же экспрессов, прежняя сохраняется."""
    _api, _client, ids = day
    s = Settings(**{**settings_for_test().model_dump(), "express_experts_enabled": True, "ai_precheck_enabled": False,
                    "express_second_requires_support": True})
    with SessionLocal() as db:
        _experts(db, ids[2], AWAY, 4)  # кандидат — победа хозяев, а эксперты за гостей
        built = build_expresses(db, s, DAY, NOW)
        assert len(built) == 1  # мнений «за» нет — второй экспресс не собирается
        legs = built[0].versions[-1].payload["legs"]
        assert ids[2] not in {l["matchId"] for l in legs}
        assert built[0].versions[-1].payload["rejectedCandidates"][0]["matchId"] == ids[2]
        first_version = built[0].versions[-1].id
        first_legs = {l["matchId"] for l in legs}
        unchanged = build_expresses(db, s, DAY, NOW + timedelta(minutes=10), replace=True)
        assert unchanged == [] and len(db.get(ExpressReport, built[0].id).versions) == 1  # тот же состав — без новой версии
        under = {"market": "total", "period": "regular_time", "side": "under", "line": "2.5"}
        for mid in ids[:2] + ids[3:]:
            # против событий первого экспресса — эксперты; остальные исходы поддержаны
            if mid in first_legs:
                _experts(db, mid, under if mid in ids[:2] else AWAY, 4)
            else:
                _experts(db, mid, OVER35 if mid in ids[:2] else HOME, 3)
        rebuilt = build_expresses(db, s, DAY, NOW + timedelta(minutes=30), replace=True)
        assert [r.id for r in rebuilt][:1] == [built[0].id]
        report = db.get(ExpressReport, built[0].id)
        assert len(report.versions) == 2 and report.versions[0].id == first_version
        p = report.versions[-1].payload
        assert all(l["experts"]["stance"] == "for" for l in p["legs"])
        assert p["changeHistory"][-1]["title"] == "Экспресс пересобран по новым правилам"
        assert any(st["id"] == "st-experts" for st in p["verificationStages"])
        from app.models import ExpertTip

        db.query(ExpertTip).filter(ExpertTip.match_id.like("t-fb-%")).delete(synchronize_session=False)
        db.commit()


def test_expert_relation_uses_lines() -> None:
    from app.services.experts import relation

    def sel(market, side, line=None):
        return {"market": market, "period": "regular_time", "side": side, "line": line}

    assert relation(sel("total", "over", "2.5"), sel("total", "under", "4.5")) == "neutral"  # 3–4 гола — обе проходят
    assert relation(sel("total", "over", "4.5"), sel("total", "under", "4.5")) == "against"
    assert relation(sel("total", "under", "3.5"), sel("total", "under", "4.5")) == "for"
    assert relation(sel("win", "home"), sel("handicap", "away", "3.5")) == "neutral"  # Бавария в 1–3 мяча — обе
    assert relation(sel("handicap", "home", "-4.5"), sel("handicap", "away", "3.5")) == "against"
    assert relation(sel("handicap", "home", "-1.5"), sel("win", "home")) == "for"
    assert relation(sel("win", "away"), sel("win", "home")) == "against"
    assert relation(sel("double", "home_draw"), sel("win", "away")) == "against"
    assert relation(sel("total", "over", "2.5"), sel("win", "home")) is None  # про разное


def test_expert_pick_becomes_extra_candidate(day) -> None:
    """У матча рыночный кандидат — победа хозяев, а эксперты (3 голоса) за тотал больше 2.5: он добавляется
    кандидатом и считается поддержанным; в одной комбинации два исхода одного матча не встречаются."""
    from app.models import ExpertTip
    from app.services.express import best_candidate, ckey, expert_candidates, experts_map
    from app.services.odds import latest_quotes

    _api, _client, ids = day
    s = settings_for_test()
    with SessionLocal() as db:
        _experts(db, ids[2], {"market": "total", "period": "regular_time", "side": "over", "line": "2.5"}, 3)
        m = db.get(Match, ids[2])
        quotes = {m.id: latest_quotes(db, m.id)}
        market = best_candidate(m, quotes[m.id], s)
        extra = expert_candidates(db, [m], quotes, s, {ckey(market)})
        assert market.quote.market == "win" and len(extra) == 1 and extra[0].quote.market == "total"
        smap = experts_map(db, [market, extra[0]], s)
        assert smap[ckey(extra[0])]["stance"] == "for" and ckey(market) not in smap  # о победе мнений нет
        assert all(len({c.match.id for c in combo}) == len(combo)
                   for combo in choose_expresses([market, extra[0]], s, smap=smap))
        db.query(ExpertTip).filter(ExpertTip.match_id.like("t-fb-%")).delete(synchronize_session=False)
        db.commit()


def test_backed_candidates_join_pool_and_full_support_wins() -> None:
    """Поддержанные экспертами исходы участвуют в отборе, даже если по вероятности они за пределами пула;
    при прежнем порядке пара, где поддержаны все события, важнее пары с большей вероятностью рынка."""
    from types import SimpleNamespace as NS

    from app.services.express import Candidate, ckey
    from app.services.odds import MarketView, Quote

    def cand(i, odd, p):
        q = Quote("1xBet", "win", "regular_time", "home", None, Decimal(odd), True, NOW, None, "Home")
        return Candidate(NS(id=f"p{i}", start_time=NOW + timedelta(hours=i)), q, MarketView("win", "regular_time", "home", None, [p, p, p]),
                         (q,))

    likely = [cand(i, "1.75", .6) for i in range(4)]  # самые вероятные, без мнений
    backed = [cand(10 + i, "2.00", .5) for i in range(2)]  # победы по 2.0 — их выбрали эксперты
    s = settings_for_test()
    smap = {ckey(c): {"stance": "for"} for c in backed}
    # прежний порядок (express_probability_first=false): сначала поддержка экспертов
    old = s.model_copy(update={"express_probability_first": False})
    combos = choose_expresses(likely + backed, old, top_k=4, smap=smap, slot_offset=1)
    assert {c.match.id for c in combos[0]} == {"p10", "p11"}
    # с 11.12.2026 (у №2 — с вечера 11.12): сначала вероятность — 0.36 против 0.25, эксперты решают только при разнице до 2 п. п.
    first = choose_expresses(likely + backed, s, top_k=4, smap=smap)
    assert {c.match.id for c in first[0]} <= {"p0", "p1", "p2", "p3"}


def test_two_pass_build_refreshes_top_pairs_and_keeps_shadow(day) -> None:
    """Сборка в два прохода: кэфы матчей лучших пар запрашиваются заново до выбора; теневые варианты отбора
    хранятся в отчёте (payload.shadow)."""
    _api, _client, ids = day
    s = settings_for_test()
    asked: list[str] = []

    def refresh(matches):
        asked.extend(m.id for m in matches)
        return len(matches)

    stats: dict = {}
    with SessionLocal() as db:
        reports = build_expresses(db, s, DAY, NOW, stats=stats, refresh=refresh, prefetch=lambda ms: len(ms))
        assert reports and asked and stats["refreshed"] == len(asked)
        assert stats["prefetched"] == stats["shortOfBooks"] >= 0 and "stillShort" in stats
        legs = {leg["matchId"] for r in reports for leg in r.versions[-1].payload["legs"]}
        assert legs <= set(asked)  # опубликованы только пары, чьи цены перепроверены
        shadow = reports[0].versions[-1].payload["shadow"]
        assert set(shadow) == {"supportFirst", "statsWarnOnly", "both55", "allOutcomes", "vetoNews"} and shadow["supportFirst"][0]["matchId"]
        # журнал попытки: правила, счётчики по шагам, найденные пары и теневые варианты (13.12.2026)
        assert stats["rules"]["method"] == "market-v1" and len(stats["rules"]["hash"]) == 8
        assert stats["candidates"] >= 2 and stats["combos"] and set(stats["shadow"]) == set(shadow)
        assert stats["noValueBook"] == 0  # у каждого кандидата хотя бы одна контора проходит проверку цены
        json.dumps(stats, default=str)


def test_replace_leg_swaps_one_event_and_keeps_the_rest(day, monkeypatch) -> None:
    """«⋯» → «Заменить»: выбранное событие меняется на другой матч дня, остальные остаются, общий кэф не ниже
    порога; заменённый матч больше не предлагается; после начала матча замена запрещена."""
    from app.services import match_refresh
    from app.services.replace_leg import ReplaceError, replace_leg

    monkeypatch.setattr(match_refresh, "refresh_odds", lambda *a, **k: {"refreshed": False})
    s = settings_for_test()
    with SessionLocal() as db:
        report = build_expresses(db, s, DAY, NOW)[0]
        before = report.versions[-1].payload
        old, keep = before["legs"][0]["matchId"], before["legs"][1]["matchId"]
        report = replace_leg(db, s, report.id, old, NOW)
        after = report.versions[-1].payload
        ids = [l["matchId"] for l in after["legs"]]
        assert old not in ids and keep in ids and len(ids) == 2
        assert after["replacedMatchIds"] == [old]
        assert after["totalOdds"] >= float(before.get("buildMinTotal") or s.express_build_min_total_odds) - 0.005
        assert after["changeHistory"][-1]["title"] == "Замена события"
        from app.models import NotificationOutbox
        note = db.scalar(select(NotificationOutbox).where(NotificationOutbox.idempotency_key.like(f"replaced:{report.id}:%")))
        assert note is not None and "событие заменено" in note.text and "Убрали:" in note.text and "🆕" in note.text
        assert len({l["oddsQuote"]["bookmaker"] for l in after["legs"]}) == 1
        assert report.versions[-1].version == len(report.versions)
        new = next(i for i in ids if i != keep)
        try:
            report = replace_leg(db, s, report.id, new, NOW)
            assert old not in [l["matchId"] for l in report.versions[-1].payload["legs"]]
        except ReplaceError:
            pass  # замены больше нет — тоже допустимо, прежний матч не возвращается
        with pytest.raises(ReplaceError):
            replace_leg(db, s, report.id, keep, NOW + timedelta(hours=11))


def test_replace_leg_alternatives_and_chosen_option(day, monkeypatch) -> None:
    """Список вариантов замены: кэф, шанс, общий кэф не ниже порога; замена ставит именно выбранный вариант;
    устаревший вариант — понятная ошибка, экспресс не меняется."""
    from app.services import match_refresh
    from app.services.replace_leg import ReplaceError, alternatives, replace_leg

    monkeypatch.setattr(match_refresh, "refresh_odds", lambda *a, **k: {"refreshed": False})
    s = settings_for_test()
    with SessionLocal() as db:
        report = build_expresses(db, s, DAY, NOW)[0]
        legs = report.versions[-1].payload["legs"]
        old = legs[0]["matchId"]
        alts = alternatives(db, s, report.id, old, NOW)
        opts = alts["options"]
        assert opts and all(o["total"] >= alts["minTotal"] - 0.005 for o in opts)
        assert all(o["matchId"] not in {l["matchId"] for l in legs} for o in opts)
        assert all(o["probabilityPct"] and o["odds"] and o["bookmaker"] and o["outcomeText"] for o in opts)
        pick = opts[-1]
        n = len(report.versions)
        with pytest.raises(ReplaceError):
            replace_leg(db, s, report.id, old, NOW, option=pick["matchId"] + "|win|match|nobody|")
        assert len(db.get(ExpressReport, report.id).versions) == n
        report = replace_leg(db, s, report.id, old, NOW, option=pick["key"])
        new = next(l for l in report.versions[-1].payload["legs"] if l["matchId"] == pick["matchId"])
        assert new["outcomeText"] == pick["outcomeText"]
