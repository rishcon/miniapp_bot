"""Уведомление «вышел состав», оповещение о недоступности источника, фильтр по полу (ТЗ, разделы 8, 11, 12)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import NotificationOutbox, SyncRun
from app.services import lifecycle, monitoring

NOW = datetime(2038, 5, 1, 12, 0, tzinfo=timezone.utc)


def _settings(**kw) -> Settings:
    base = get_settings().model_dump()
    base.update({"flashscore_network_enabled": True, "flashscore_usage_permission": "тест", "allowed_telegram_ids": [111],
                 "alert_telegram_ids": [], "tennis_api_key": ""})
    base.update(kw)
    return Settings(**base)


def _alerts(db) -> list[str]:
    return [o.text for o in db.scalars(select(NotificationOutbox).where(NotificationOutbox.idempotency_key.like("source-%")))]


def test_source_down_alert_once_and_recovery() -> None:
    s = _settings()
    with SessionLocal() as db:
        db.query(NotificationOutbox).filter(NotificationOutbox.idempotency_key.like("source-%")).delete()
        db.add_all([
            SyncRun(provider="sportiq", sport="all", kind="weather_cycle", status="ok", started_at=NOW - timedelta(minutes=1)),
            SyncRun(provider="flashscore", sport="all", kind="flashscore_net_cycle", status="ok",
                    started_at=NOW - timedelta(hours=5), finished_at=NOW - timedelta(hours=5)),
            SyncRun(provider="rss", sport="all", kind="rss", status="ok", started_at=NOW - timedelta(minutes=30),
                    finished_at=NOW - timedelta(minutes=30)),
        ])
        db.commit()
        assert monitoring.check_sources(db, s, NOW) == ["flashscore"]
        assert monitoring.check_sources(db, s, NOW + timedelta(minutes=10)) == ["flashscore"]
        alerts = _alerts(db)
        assert len(alerts) == 1 and "матчи, составы и коэффициенты" in alerts[0] and "5 ч назад" in alerts[0]
        assert db.scalar(select(NotificationOutbox.telegram_id).where(NotificationOutbox.idempotency_key.like("source-down%"))) == 111
        db.add_all([SyncRun(provider="flashscore", sport="all", kind="flashscore_net_prematch", status="ok",
                            started_at=NOW + timedelta(minutes=20), finished_at=NOW + timedelta(minutes=20)),
                    SyncRun(provider="sportiq", sport="all", kind="weather_cycle", status="ok",
                            started_at=NOW + timedelta(minutes=20))])
        db.commit()
        assert monitoring.check_sources(db, s, NOW + timedelta(minutes=21)) == []
        alerts = _alerts(db)
        assert len(alerts) == 2 and "снова обновляются" in alerts[1]


def test_no_alerts_when_worker_is_stopped() -> None:
    with SessionLocal() as db:
        assert monitoring.check_sources(db, _settings(), NOW + timedelta(days=30)) == []


def test_lineup_notification_once_per_event(monkeypatch) -> None:  # noqa: ANN001
    from app.services import flashscore_network, flashscore_sync

    start = NOW + timedelta(hours=1)
    leg = {"matchId": "m-lineup", "sport": "football", "status": "preliminary", "participantA": "Альфа",
           "participantB": "Бета", "outcomeText": "Победа Альфа", "odds": 1.8,
           "startTimeIso": start.isoformat().replace("+00:00", "Z")}

    class V:
        payload = {"legs": [leg, {**leg, "matchId": "m-other", "sport": "volleyball"}]}

    class R:
        id, title, versions = "exp-l", "Экспресс №1", [V()]

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(lifecycle, "_active_reports", lambda db: [R()])
    monkeypatch.setattr(lifecycle, "_notify", lambda db, s, key, flag, text: sent.append((key, flag, text)))

    class FM:
        details = {"missing": {"home": [{"name": "Травмов", "group": "missing"}]}}

    monkeypatch.setattr(flashscore_sync, "linked_fm", lambda db, m: FM())
    monkeypatch.setattr(flashscore_network, "official_lineups", lambda db, fm: True)
    with SessionLocal() as db:
        monkeypatch.setattr(db, "get", lambda model, key: object())
        lifecycle.notify_lineups(db, _settings(), NOW)
    assert len(sent) == 1  # волейбол без составов — не уведомляется
    key, flag, text = sent[0]
    assert key == "lineup:exp-l:m-lineup" and flag == "lineupsConfirmed"
    assert "Альфа — Бета" in text and "Травмов" in text


def test_matches_gender_filter(client, auth_headers) -> None:  # noqa: ANN001
    women = client.get("/api/v1/matches", params={"gender": "women"}, headers=auth_headers).json()["items"]
    assert women and all(m["gender"] == "women" for m in women)
    assert client.get("/api/v1/matches", params={"gender": "x"}, headers=auth_headers).status_code == 422


def test_worker_watchdog_alerts_once_and_recovers() -> None:
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import delete

    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import NotificationOutbox, SyncRun
    from app.services.monitoring import check_worker

    from sqlalchemy import func, select

    s = get_settings()
    with SessionLocal() as db:
        db.execute(delete(SyncRun).where(SyncRun.provider == "monitor", SyncRun.params["source"].as_string() == "worker"))
        last = db.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.provider == "sportiq"))
        base = max(last.replace(tzinfo=timezone.utc) if last else datetime(2030, 1, 1, tzinfo=timezone.utc),
                   datetime(2030, 1, 1, tzinfo=timezone.utc))
        db.add(SyncRun(provider="sportiq", sport="all", kind="tick_test", status="ok", started_at=base))
        db.commit()
        now = base + timedelta(minutes=40)
        before = db.query(NotificationOutbox).count()
        assert check_worker(db, s, now) is False
        assert check_worker(db, s, now + timedelta(minutes=5)) is False  # повторно не пишет
        sent = db.query(NotificationOutbox).count() - before
        assert sent == len(s.alert_telegram_ids or s.allowed_telegram_ids[:1])
        db.add(SyncRun(provider="sportiq", sport="all", kind="tick_test", status="ok", started_at=now + timedelta(minutes=9)))
        db.commit()
        assert check_worker(db, s, now + timedelta(minutes=10)) is True
        assert db.query(NotificationOutbox).count() - before == 2 * sent  # «снова работает»


def test_stuck_result_alert_once_per_match() -> None:
    """Событие экспресса без итога через 3 ч после ожидаемого окончания — одно оповещение администратору."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import delete, func, select

    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import HistoryEvent, Match, NotificationOutbox
    from app.services.monitoring import check_results

    now = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)
    with SessionLocal() as db:
        db.add(Match(id="stuck-m1", sport="volleyball", competition_id="vb-rus-superleague-men", date="2027-01-10",
                     start_time=now - timedelta(hours=6), status="live", is_demo=False,
                     payload={"participantA": "A", "participantB": "B"}))
        db.add(Match(id="stuck-m2", sport="football", competition_id="fb-eng-premier-league", date="2027-01-10",
                     start_time=now - timedelta(hours=2), status="live", is_demo=False, payload={}))
        for mid in ("stuck-m1", "stuck-m2"):
            db.add(HistoryEvent(id=f"he-x-{mid}", date="2027-01-10", sport="volleyball", status="pending", is_demo=False,
                                payload={"matchId": mid, "participantA": "A", "participantB": "B", "outcomeText": "Фора"}))
        db.commit()
        assert check_results(db, get_settings(), now) == ["stuck-m1"]  # второй матч ещё в пределах срока
        check_results(db, get_settings(), now)
        sent = db.scalar(select(func.count()).select_from(NotificationOutbox)
                         .where(NotificationOutbox.idempotency_key.like("result-stuck:stuck-m1:%")))
        assert sent == len(get_settings().alert_telegram_ids or get_settings().allowed_telegram_ids[:1])
        db.execute(delete(HistoryEvent).where(HistoryEvent.id.like("he-x-stuck-%")))
        db.execute(delete(NotificationOutbox).where(NotificationOutbox.idempotency_key.like("result-stuck:%")))
        db.execute(delete(Match).where(Match.id.like("stuck-m%")))
        db.commit()


def test_ai_down_alert_once_and_recovery() -> None:
    from app.models import AiExplanation, ExpressReport, ExpressReportVersion
    from decimal import Decimal

    s = _settings(openai_api_key="sk-test")
    with SessionLocal() as db:
        db.query(NotificationOutbox).filter(NotificationOutbox.idempotency_key.like("source-%")).delete()
        rep = db.get(ExpressReport, "exp-mon-ai") or ExpressReport(id="exp-mon-ai", date="2038-05-01", title="x", is_demo=False)
        db.add(rep)
        v = ExpressReportVersion(report=rep, version=1, generated_at=NOW, status="preliminary", is_changed=False,
                                 total_odds=Decimal("2.6"), analysis_version="market-v1", payload={})
        db.add(v)
        db.flush()

        def expl(status: str, problems: list[str], at: datetime) -> None:
            db.add(AiExplanation(report_version_id=v.id, input_hash="h", provider="openai", model="m", prompt_version="p",
                                 status=status, facts={}, problems=problems, created_at=at,
                                 input_tokens=None if status == "error" else 100))
            db.commit()

        expl("error", ["Лимит OpenAI: Error code: 429 - You have no credits remaining."], NOW + timedelta(seconds=1))
        assert monitoring.check_ai(db, s, NOW + timedelta(minutes=1)) is True
        assert monitoring.check_ai(db, s, NOW + timedelta(minutes=11)) is True
        alerts = _alerts(db)
        assert len(alerts) == 1 and "пополните" in alerts[0]
        expl("ok", [], NOW + timedelta(hours=1))
        assert monitoring.check_ai(db, s, NOW + timedelta(hours=1, minutes=1)) is False
        alerts = _alerts(db)
        assert len(alerts) == 2 and "снова работает" in alerts[1]
        # OpenRouter: исчерпан лимит расходов ключа (403) — подсказка про лимит ключа, а не «проверьте ключ»
        expl("error", ["Нет доступа к модели: Error code: 403 - Key limit exceeded (total limit)."], NOW + timedelta(hours=2))
        assert monitoring.check_ai(db, s, NOW + timedelta(hours=2, minutes=1)) is True
        alerts = _alerts(db)
        assert len(alerts) == 3 and "лимит расходов ключа" in alerts[2]
        db.query(AiExplanation).filter(AiExplanation.report_version_id == v.id).delete()
        db.delete(v)
        db.delete(rep)
        db.commit()
