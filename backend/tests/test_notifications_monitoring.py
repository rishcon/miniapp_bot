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
        assert len(alerts) == 1 and "Flashscore" in alerts[0] and "5 ч назад" in alerts[0]
        assert db.scalar(select(NotificationOutbox.telegram_id).where(NotificationOutbox.idempotency_key.like("source-down%"))) == 111
        db.add_all([SyncRun(provider="flashscore", sport="all", kind="flashscore_net_prematch", status="ok",
                            started_at=NOW + timedelta(minutes=20), finished_at=NOW + timedelta(minutes=20)),
                    SyncRun(provider="sportiq", sport="all", kind="weather_cycle", status="ok",
                            started_at=NOW + timedelta(minutes=20))])
        db.commit()
        assert monitoring.check_sources(db, s, NOW + timedelta(minutes=21)) == []
        alerts = _alerts(db)
        assert len(alerts) == 2 and "снова работает" in alerts[1]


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
