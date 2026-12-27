"""Коэффициенты Flashscore в market-v1: перевод рынков, снимки, сборка, повторная проверка, расчёт."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import ExpressReport, Match, OddsSnapshot, SyncRun
from app.models.football import FootballMatch, MatchLineup, OddsOpenLatest, Team
from app.providers.flashscore.har_importer import Document
from app.services import flashscore_network as net
from app.services import flashscore_sync as fs
from app.services.express import best_candidate
from app.services.flashscore_odds import mirror_to_snapshots, normalize_row, presence_key
from app.services.lifecycle import leg_result, run_rechecks
from app.services.odds import latest_quotes

COMP = "fb-eng-premier-league"
BOOKS = {471: "1xBet.kz", 547: "Fonbet.kz", 1291: "Oinabet"}


def settings(**kw) -> Settings:
    base = get_settings().model_dump()
    base.update({"flashscore_network_enabled": True, "flashscore_usage_permission": "тест",
                 "flashscore_request_interval_sec": 0, "odds_bookmakers": ["1xBet"]})
    base.update(kw)
    return Settings(**base)


def make_match(db, ext: str, start: datetime, status: str = "upcoming") -> FootballMatch:
    home = Team(sport="football", name=f"Хозяева {ext}")
    away = Team(sport="football", name=f"Гости {ext}")
    db.add_all([home, away])
    db.flush()
    mid = f"fs-football-{ext}"
    db.add(Match(id=mid, sport="football", competition_id=COMP, date=start.date().isoformat(), start_time=start,
                 status=status, is_demo=False,
                 payload={"id": mid, "participantA": home.name, "participantB": away.name, "periodScores": [],
                          "provider": {"name": "flashscore", "externalId": ext}}))
    fm = FootballMatch(source="flashscore", external_id=ext, match_id=mid, competition_id=COMP, start_time=start,
                       status=status, home_team_id=home.id, away_team_id=away.id, format_version="t")
    db.add(fm)
    db.flush()
    return fm


def add_quotes(db, fm: FootballMatch, fetched: datetime, quotes: dict[tuple[str, str, float | None], tuple[float, float, float]],
               scope: str = "FULL_TIME") -> None:
    """quotes: (рынок, выбор, линия) → коэффициенты трёх букмекеров."""
    keys = []
    for (market, sel, line), values in quotes.items():
        for (bid, name), value in zip(BOOKS.items(), values):
            db.add(OddsOpenLatest(football_match_id=fm.id, source="flashscore", bookmaker_id=bid, bookmaker=name,
                                  market=market, scope=scope, selection=sel, line=line, opening=value, latest=value,
                                  active=True, result=None, fetched_at=fetched))
            keys.append(presence_key(bid, market, scope, sel, line))
    fm.details = {**(fm.details or {}), "oddsLast": {"fetchedAt": fetched.isoformat(), "keys": keys}}
    db.flush()


# Фора −0.5 хозяев (с позиции хозяев) ↔ +0.5 гостей (с позиции гостей) — как в ответах Flashscore
MARKET = {
    ("HOME_DRAW_AWAY", "home", None): (1.85, 1.80, 1.82),
    ("HOME_DRAW_AWAY", "draw", None): (3.60, 3.70, 3.65),
    ("HOME_DRAW_AWAY", "away", None): (4.20, 4.30, 4.25),
    ("ASIAN_HANDICAP", "home", -0.5): (1.85, 1.80, 1.82),
    ("ASIAN_HANDICAP", "away", 0.5): (1.95, 2.00, 1.98),
    ("OVER_UNDER", "over", 2.5): (1.70, 1.72, 1.71),
    ("OVER_UNDER", "under", 2.5): (2.15, 2.10, 2.12),
}


def _cleanup(db) -> None:
    db.execute(delete(OddsSnapshot).where(OddsSnapshot.provider == "flashscore"))
    db.execute(delete(SyncRun).where(SyncRun.provider == "flashscore", SyncRun.kind.in_(("odds", "flashscore_net_recheck"))))
    from app.models import ExpressItem, ExpressReportVersion

    versions = select(ExpressReportVersion.id).where(ExpressReportVersion.report_id.like("exp-fs-%"))
    db.execute(delete(ExpressItem).where(ExpressItem.version_id.in_(versions)))
    db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id.like("exp-fs-%")))
    db.execute(delete(ExpressReport).where(ExpressReport.id.like("exp-fs-%")))
    db.commit()


def test_normalize_keeps_participant_handicap_and_halves_not_selectable() -> None:
    row = OddsOpenLatest(bookmaker_id=471, bookmaker="1xBet.kz", market="ASIAN_HANDICAP", scope="FULL_TIME",
                         selection="away", line=0.5, opening=1.9, latest=1.95, active=True)
    o = normalize_row(row)
    assert (o.market, o.side, o.line, o.selectable) == ("handicap", "away", Decimal("0.5"), True)
    half = normalize_row(OddsOpenLatest(bookmaker_id=471, bookmaker="1xBet.kz", market="OVER_UNDER", scope="FIRST_HALF",
                                        selection="over", line=1.5, opening=2.0, latest=2.0, active=True))
    assert half.period == "first_half" and half.selectable is False
    # рынки без перевода (двойной шанс, обе забьют) не переносятся
    assert normalize_row(OddsOpenLatest(bookmaker_id=471, bookmaker="1xBet.kz", market="DOUBLE_CHANCE",
                                        scope="FULL_TIME", selection="home_or_draw", line=None, latest=1.2)) is None


def test_mirror_builds_candidate_with_regional_bookmaker() -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        _cleanup(db)
        fm = make_match(db, "FSODD1", now + timedelta(hours=12))
        add_quotes(db, fm, now, MARKET)
        assert mirror_to_snapshots(db, fm) > 0
        assert mirror_to_snapshots(db, fm) == 0  # без нового ответа — без изменений
        quotes = latest_quotes(db, fm.match_id)
        assert {q.provider for q in quotes} == {"flashscore"} and len(quotes) == 21
        cand = best_candidate(db.get(Match, fm.match_id), quotes, settings())
        assert cand is not None and cand.quote.bookmaker == "1xBet.kz" and cand.view.bookmakers == 3
        assert cand.quote.line is None or abs(cand.quote.line) % 1 == Decimal("0.5")
        db.rollback()


def test_odds_without_sides_are_not_stored() -> None:
    now = datetime.now(timezone.utc)
    data = {"data": {"findOddsByEventId": {"settings": {"bookmakers": []}, "odds": [{
        "bookmakerId": 471, "bettingType": "HOME_DRAW_AWAY", "bettingScope": "FULL_TIME",
        "odds": [{"eventParticipantId": "pA", "value": "1.8", "opening": "1.9", "active": True},
                 {"eventParticipantId": None, "value": "3.5", "opening": "3.4", "active": True},
                 {"eventParticipantId": "pB", "value": "4.0", "opening": "4.1", "active": True}]}]}}}
    doc = Document("graphql", "odds", "https://example/odds", {"_hash": "oce", "eventId": "NOSIDE1"}, now, 200,
                   json.dumps(data), data=data, ref="NOSIDE1")
    with SessionLocal() as db:
        report = fs.import_documents(db, [doc], source_file=None, kind="test_import", refresh=False)
        assert report["counts"].get("odds_no_sides") == 1
        fm = fs.fm_by_external(db, "NOSIDE1")
        assert db.scalar(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id == fm.id)) is None


def test_recheck_confirms_with_official_lineup_and_settles(monkeypatch) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(minutes=20)
    s = settings()
    with SessionLocal() as db:
        _cleanup(db)
        fm = make_match(db, "FSODD2", start)
        add_quotes(db, fm, now - timedelta(hours=9), MARKET)
        mirror_to_snapshots(db, fm)
        match = db.get(Match, fm.match_id)
        cand = best_candidate(match, latest_quotes(db, match.id), s)
        from app.services.express import express_payload, initial_stages, leg_payload, save_version

        comp = db.get(__import__("app.models", fromlist=["Competition"]).Competition, COMP)
        legs = [leg_payload(cand, comp, "preliminary")]
        report = ExpressReport(id="exp-fs-1", date=match.date, title="Экспресс тест", is_demo=False)
        db.add(report)
        save_version(db, report, express_payload(report.id, report.title, match.date, legs, now,
                                                 initial_stages(legs, now, 30), []), now, None)
        db.commit()
        assert legs[0]["oddsQuote"]["source"] == "Flashscore"

        def fake_fetch(db_, settings_, fm_, parts, **kw):  # источник вернул те же котировки и официальный состав
            add_quotes(db_, fm_, now, MARKET)
            for side, team in (("home", fm_.home_team_id), ("away", fm_.away_team_id)):
                db_.add(MatchLineup(football_match_id=fm_.id, source="flashscore", side=side, team_id=team,
                                    status="confirmed", known_before_kickoff=True, formation="4-3-3", players=[],
                                    used_substitutions=[], aggregated={}, missing=[], content_hash=f"h-{side}",
                                    fetched_at=now))
            mirror_to_snapshots(db_, fm_)
            run = SyncRun(provider="flashscore", sport="football", kind="flashscore_net_recheck", status="ok",
                          requests_made=2, finished_at=now)
            db_.add(run)
            db_.commit()
            return run

        monkeypatch.setattr(net, "fetch_match_parts", fake_fetch)
        assert run_rechecks(db, {}, s, now) >= 1  # в общей тестовой базе бывают экспрессы других тестов
        leg = db.get(ExpressReport, "exp-fs-1").versions[-1].payload["legs"][0]
        assert leg["status"] == "confirmed" and not leg.get("isChanged")

        # итог: 2:0 в основное время — счёт для расчёта берётся из «Основного времени» карточки
        fm.status, fm.stage_code, fm.home_score, fm.away_score = "finished", "3", 2, 0
        payload = net.card_payload(db, fm, comp, match.id)
        match.payload = {**match.payload, "periodScores": payload["periodScores"]}
        match.status = "finished"
        status, score = leg_result(match, leg)
        assert score == "2:0" and status in ("won", "lost")
        db.rollback()


def test_recheck_cancels_when_source_drops_quote(monkeypatch) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    s = settings()
    with SessionLocal() as db:
        _cleanup(db)
        fm = make_match(db, "FSODD3", now + timedelta(minutes=20))
        add_quotes(db, fm, now - timedelta(hours=9), MARKET)
        mirror_to_snapshots(db, fm)
        match = db.get(Match, fm.match_id)
        cand = best_candidate(match, latest_quotes(db, match.id), s)
        from app.models import Competition
        from app.services.express import express_payload, initial_stages, leg_payload, save_version

        legs = [leg_payload(cand, db.get(Competition, COMP), "preliminary")]
        report = ExpressReport(id="exp-fs-2", date=match.date, title="Экспресс тест 2", is_demo=False)
        db.add(report)
        save_version(db, report, express_payload(report.id, report.title, match.date, legs, now,
                                                 initial_stages(legs, now, 30), []), now, None)
        db.commit()

        def fake_fetch(db_, settings_, fm_, parts, **kw):  # ответ без коэффициентов — старые не подтверждены
            run = SyncRun(provider="flashscore", sport="football", kind="flashscore_net_recheck", status="ok", finished_at=now)
            db_.add(run)
            db_.commit()
            return run

        monkeypatch.setattr(net, "fetch_match_parts", fake_fetch)
        run_rechecks(db, {}, s, now)
        leg = db.get(ExpressReport, "exp-fs-2").versions[-1].payload["legs"][0]
        assert leg["status"] == "cancelled" and leg["isChanged"] is True
        db.rollback()


def test_recheck_runs_fresh_news_and_warns_without_cancelling(monkeypatch) -> None:
    """Перед первым матчем экспресса — свежий поиск новостей ИИ: новое «против» попадает в пояснение, событие остаётся."""
    from app.ai import precheck as ai_precheck

    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(minutes=20)
    s = settings(openai_api_key="sk-test")
    with SessionLocal() as db:
        _cleanup(db)
        fm = make_match(db, "FSODD9", start)
        add_quotes(db, fm, now - timedelta(hours=9), MARKET)
        mirror_to_snapshots(db, fm)
        match = db.get(Match, fm.match_id)
        cand = best_candidate(match, latest_quotes(db, match.id), s)
        from app.services.express import express_payload, initial_stages, leg_payload, save_version

        comp = db.get(__import__("app.models", fromlist=["Competition"]).Competition, COMP)
        legs = [leg_payload(cand, comp, "preliminary")]
        report = ExpressReport(id="exp-fs-news", date=match.date, title="Экспресс новости", is_demo=False)
        db.add(report)
        save_version(db, report, express_payload(report.id, report.title, match.date, legs, now,
                                                 initial_stages(legs, now, 30), []), now, None)
        db.commit()

        def fake_fetch(db_, settings_, fm_, parts, **kw):
            add_quotes(db_, fm_, now, MARKET)
            mirror_to_snapshots(db_, fm_)
            run = SyncRun(provider="flashscore", sport="football", kind="flashscore_net_recheck", status="ok",
                          requests_made=2, finished_at=now)
            db_.add(run)
            db_.commit()
            return run

        calls = []

        def fake_research(settings_, info, client=None):  # noqa: ANN001, ANN202
            calls.append(info)
            return {"status": "ok", "findings": [{
                "team": "home", "kind": "injury", "player": "Иванов", "player_role": "основной вратарь", "status": "out",
                "statement": "Иванов травмировался на разминке.", "impact": "against", "impact_reason": "x",
                "severity": "high", "certainty": "confirmed", "source_url": "https://x/1", "source_name": "Клуб",
                "published": now.date().isoformat(), "first_reported": now.date().isoformat()}],
                "dropped": [], "sources": [{"url": "https://x/1"}], "summary": "Травма вратаря.", "model": "m",
                "inputTokens": 1, "outputTokens": 1, "problems": []}

        monkeypatch.setattr(net, "fetch_match_parts", fake_fetch)
        monkeypatch.setattr(ai_precheck, "research", fake_research)
        run_rechecks(db, {}, s, now)
        v = db.get(ExpressReport, "exp-fs-news").versions[-1]
        leg = v.payload["legs"][0]
        assert len(calls) == 1 and leg["status"] != "cancelled"  # не снимается — только предупреждение
        assert leg["precheck"]["findings"][0]["playerRole"] == "основной вратарь"
        assert "Против ставки: Хозяева FSODD9 (команда ставки): Иванов (основной вратарь) — не сыграет (травма)." in v.payload["changeHistory"][-1]["reason"]
        assert "серьёзные новости против ставки" in v.payload["changeHistory"][-1]["reason"]
        # Предматчевый анализ в самом экспрессе: минусы текстом, с командой и ролью в ставке
        pm = leg["prematch"]
        assert pm["newsChecked"] is True and pm["checkedAt"] == v.payload["legs"][0]["recheckedAt"]
        cons = [c["text"] for c in pm["cons"]]
        assert cons[0].startswith("ИИ нашёл серьёзные новости против")
        assert "Хозяева FSODD9 (команда ставки): Иванов (основной вратарь) — не сыграет (травма)." in cons
        assert pm["cons"][1]["url"] == "https://x/1"
        # серьёзные сомнения: предложена замена, а «убрать событие» записано только в теневой учёт
        assert pm["doubt"] is True and v.payload["prematchShadow"]["base"][0]["matchId"] == leg["matchId"]
        assert all(x["matchId"] != leg["matchId"] for x in v.payload["prematchShadow"]["variant"])
        db.rollback()


def test_mirror_all_commits_after_each_match(monkeypatch) -> None:
    """Проход по архиву не держит базу: перед следующим матчем прошлая запись уже зафиксирована."""
    from app.db import engine
    from app.services import flashscore_odds as fo

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        _cleanup(db)
        for ext in ("FSODDA", "FSODDB"):
            add_quotes(db, make_match(db, ext, now + timedelta(hours=12)), now, MARKET)
        db.commit()
        real, free = fo.current_quotes, []

        def spy(session, fm):  # noqa: ANN001, ANN202
            other = engine.raw_connection()
            try:
                other.driver_connection.execute("PRAGMA busy_timeout=100")
                other.driver_connection.execute("BEGIN IMMEDIATE")  # «database is locked», если запись не зафиксирована
                other.driver_connection.rollback()
                free.append(fm.external_id)
            finally:
                other.driver_connection.execute("PRAGMA busy_timeout=30000")
                other.close()
            return real(session, fm)

        monkeypatch.setattr(fo, "current_quotes", spy)
        assert fo.mirror_all(db) > 0
        assert {"FSODDA", "FSODDB"} <= set(free)
        assert fo.mirror_all(db) == 0  # журнал прочитан одним запросом — повторного переноса нет
        _cleanup(db)
