"""Кнопка «Обновить» в карточке матча: Flashscore для футбола, защита от частых нажатий, режим при открытии."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import get_settings
from app.db import SessionLocal
from app.models import SyncRun
from app.services import flashscore_network as net
from tests.test_flashscore_odds import make_match, settings


def test_refresh_endpoint_football(client, auth_headers, monkeypatch) -> None:
    calls = []

    def fake_fetch(db, s, fm, parts, *, kind, **kw):
        calls.append((fm.external_id, parts, kind))
        run = SyncRun(provider="flashscore", sport="football", kind=f"flashscore_net_{kind}", status="ok",
                      params={"matchId": fm.match_id}, requests_made=len(parts), finished_at=datetime.now(timezone.utc))
        db.add(run)
        db.commit()
        return run

    monkeypatch.setattr(net, "fetch_match_parts", fake_fetch)
    s = settings()
    from app.main import app

    app.dependency_overrides[get_settings] = lambda: s
    try:
        with SessionLocal() as db:
            fm = make_match(db, "REF1", datetime.now(timezone.utc) + timedelta(hours=5))
            match_id = fm.match_id
            db.commit()
        res = client.post(f"/api/v1/matches/{match_id}/refresh", headers=auth_headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["refresh"]["refreshed"] is True and body["match"]["id"] == match_id
        assert calls and "odds" in calls[0][1] and "lineups" in calls[0][1] and calls[0][2] == "manual"

        again = client.post(f"/api/v1/matches/{match_id}/refresh", headers=auth_headers).json()["refresh"]
        assert again["refreshed"] is False and again["retryAfterSec"] > 0  # не чаще раза в минуту
        assert len(calls) == 1

        with SessionLocal() as db:  # при открытии: данные свежие — без запросов
            from app.models.football import FootballMatch

            f = db.query(FootballMatch).filter_by(external_id="REF1").one()
            f.details = {"netFetched": {"odds": datetime.now(timezone.utc).isoformat()}}
            db.query(SyncRun).filter_by(kind="flashscore_net_manual").delete()
            db.commit()
        auto = client.post(f"/api/v1/matches/{match_id}/refresh?auto=true", headers=auth_headers).json()["refresh"]
        assert auto["refreshed"] is False and len(calls) == 1

        assert client.post("/api/v1/matches/nope/refresh", headers=auth_headers).status_code == 404
        assert client.post(f"/api/v1/matches/{match_id}/refresh").status_code == 401
    finally:
        app.dependency_overrides.pop(get_settings, None)
