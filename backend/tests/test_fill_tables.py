"""Полный сезон со страниц команд: таблица считается полной после догрузки всех команд лиги."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models.football import FootballMatch, Season, Team
from app.services.flashscore_network import _season_start
from app.services.football_metrics import compute_table


def test_season_start_from_name() -> None:
    assert _season_start(Season(provider="flashscore", external_id="x", name="2026/2027")) == datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert _season_start(Season(provider="flashscore", external_id="y", name="2026")) == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_team_pages_fill_makes_table_complete() -> None:
    with SessionLocal() as db:
        season = Season(provider="flashscore", external_id="FILLTEST", competition_id="fb-esp-la-liga", name="2099/2100")
        db.add(season)
        teams = [Team(sport="football", name=f"Команда {i}") for i in range(4)]
        db.add_all(teams)
        db.flush()
        t0 = datetime(2099, 9, 1, tzinfo=timezone.utc)
        pairs = [(0, 1), (2, 3), (0, 2), (1, 3)]
        for i, (h, a) in enumerate(pairs):
            db.add(FootballMatch(source="flashscore", external_id=f"FT{i}", competition_id="fb-esp-la-liga", season_id=season.id,
                                 start_time=t0 + timedelta(days=7 * i), status="finished", home_team_id=teams[h].id,
                                 away_team_id=teams[a].id, home_score=1, away_score=0, format_version="team-page",
                                 round=None if i < 2 else f"Тур {i}"))  # у догруженных со страниц команд тура нет
        db.flush()
        assert compute_table(db, "fb-esp-la-liga", season.id)["complete"] is False
        season.availability = {"teamPagesFilledAt": t0.isoformat(), "teamPagesTeams": 4}
        db.flush()
        t = compute_table(db, "fb-esp-la-liga", season.id)
        assert t["complete"] is True and t["matches"] == 4 and t["rows"][0]["points"] == 6
        db.rollback()
