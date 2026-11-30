"""Лестница обновлений Flashscore: что и когда запрашивается у предстоящего матча."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models.football import MatchLineup
from app.services.flashscore_network import detail_plan, upcoming_parts
from tests.test_flashscore_odds import make_match, settings


def _at(fm, **fetched_ago) -> None:
    now = datetime.now(timezone.utc)
    fm.details = {"netFetched": {k: (now - v).isoformat() for k, v in fetched_ago.items()}}


def test_ladder_by_time_to_kickoff() -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        far = make_match(db, "LAD1", now + timedelta(days=5))
        assert set(upcoming_parts(db, far, now)) == {"form", "scorers", "odds"}
        _at(far, form=timedelta(hours=2), scorers=timedelta(hours=2), odds=timedelta(hours=2))
        assert upcoming_parts(db, far, now) == ()  # раз в сутки — повторно не запрашиваем

        dayof = make_match(db, "LAD2", now + timedelta(hours=6))
        assert set(upcoming_parts(db, dayof, now)) == {"odds", "predicted", "missing"}

        close = make_match(db, "LAD3", now + timedelta(minutes=50))
        assert set(upcoming_parts(db, close, now)) == {"lineups", "odds", "missing"}
        _at(close, lineups=timedelta(minutes=4), odds=timedelta(minutes=5), missing=timedelta(minutes=5))
        assert upcoming_parts(db, close, now) == ()  # состав — не чаще раза в 10 минут
        _at(close, lineups=timedelta(minutes=11), odds=timedelta(minutes=5), missing=timedelta(minutes=5))
        assert upcoming_parts(db, close, now) == ("lineups",)
        db.rollback()


def test_official_lineup_stops_polling_and_near_plan() -> None:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        fm = make_match(db, "LAD4", now + timedelta(minutes=40))
        _at(fm, odds=timedelta(minutes=1), missing=timedelta(minutes=1))
        assert "lineups" in upcoming_parts(db, fm, now)
        assert any(x.id == fm.id for x, _ in detail_plan(db, now, settings(), near_only=True))
        for side, team in (("home", fm.home_team_id), ("away", fm.away_team_id)):
            db.add(MatchLineup(football_match_id=fm.id, source="flashscore", side=side, team_id=team, status="confirmed",
                               known_before_kickoff=True, formation="4-4-2", players=[], used_substitutions=[],
                               aggregated={}, missing=[], content_hash=f"lad-{side}", fetched_at=now))
        db.flush()
        assert upcoming_parts(db, fm, now) == ()
        far = make_match(db, "LAD5", now + timedelta(days=3))
        assert not any(x.id == far.id for x, _ in detail_plan(db, now, settings(), near_only=True))
        db.rollback()
