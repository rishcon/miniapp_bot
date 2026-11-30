"""Суточный обход коэффициентов API-Sports: все матчи сегодня/завтра, с запасом квоты на сборку."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import worker
from app.config import get_settings
from app.db import SessionLocal
from app.models import Match, SyncRun
from app.services.gameday import game_day


class FakeClient:
    reserve = 10

    def __init__(self, remaining: int) -> None:
        self.remaining_today = remaining


def test_daily_odds_respects_quota_and_runs_once(monkeypatch) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = game_day(now).isoformat()
    calls = []

    def fake_fetch(db, client, match):
        calls.append(match.id)
        run = SyncRun(provider="api-sports", sport=match.sport, kind="odds", params={"matchId": match.id},
                      status="ok", requests_made=1, finished_at=now)
        db.add(run)
        db.commit()
        return run

    monkeypatch.setattr(worker, "fetch_match_odds", fake_fetch)
    with SessionLocal() as db:
        db.query(SyncRun).filter_by(kind="daily_odds_cycle").delete()
        for i in range(8):
            db.add(Match(id=f"do-hk-{i}", sport="hockey", competition_id="hk-khl", date=today,
                         start_time=now + timedelta(hours=3 + i), status="upcoming", is_demo=False,
                         payload={"id": f"do-hk-{i}", "participantA": "A", "participantB": "B"}))
        db.commit()
    # осталось 40, резерв 10, запас 25 → не больше 5 запросов
    assert worker.daily_odds_step({"hockey": FakeClient(40)}, get_settings(), now) == 5
    assert worker.daily_odds_step({"hockey": FakeClient(40)}, get_settings(), now) == 0  # раз в сутки
    with SessionLocal() as db:
        db.query(SyncRun).filter_by(kind="daily_odds_cycle").delete()
        db.commit()
    # повторный обход берёт только матчи без свежих коэффициентов
    assert worker.daily_odds_step({"hockey": FakeClient(100)}, get_settings(), now) == 3
    assert len(set(calls)) == 8
