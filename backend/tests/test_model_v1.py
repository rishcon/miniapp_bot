"""model-v1: вероятности согласованы, прогноз строится до учёта результата матча."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.db import SessionLocal
from app.models.football import FootballMatch, Team
from app.services import model_v1 as mv

COMP = "fb-eng-premier-league"


def test_poisson_probabilities_are_consistent() -> None:
    p = mv.Prediction("football", "poisson", {"lh": 1.6, "la": 1.0}, (10, 10))
    win = [p.prob("win", "regular_time", s, None) for s in ("home", "draw", "away")]
    assert abs(sum(win) - 1) < 1e-6 and win[0] > win[2]
    over, under = p.prob("total", "regular_time", "over", Decimal("2.5")), p.prob("total", "regular_time", "under", Decimal("2.5"))
    assert abs(over + under - 1) < 1e-9
    # фора хозяев −0.5 = победа хозяев; фора гостей +0.5 = не проигрыш гостей
    assert abs(p.prob("handicap", "regular_time", "home", Decimal("-0.5")) - win[0]) < 1e-9
    assert abs(p.prob("handicap", "regular_time", "away", Decimal("0.5")) - (win[1] + win[2])) < 1e-5  # сетка до 10 голов
    assert p.prob("total", "match", "over", Decimal("2.5")) is None  # другого периода у модели нет


def test_gauss_and_elo() -> None:
    g = mv.Prediction("basketball", "gauss", {"margin": 5.0, "total": 160.0, "sd_margin": 12.0, "sd_total": 17.0}, (9, 9))
    assert g.prob("win", "match", "home", None) > 0.6
    assert abs(g.prob("handicap", "match", "home", Decimal("-5.5")) + g.prob("handicap", "match", "away", Decimal("5.5")) - 1) < 1e-9
    e = mv.Prediction("volleyball", "elo", {"p_home": 0.7}, (9, 9))
    assert abs(e.prob("win", "match", "away", None) - 0.3) < 1e-9


def test_prediction_uses_only_earlier_matches() -> None:
    with SessionLocal() as db:
        a, b = Team(sport="football", name="Сильные"), Team(sport="football", name="Слабые")
        db.add_all([a, b])
        db.flush()
        t0 = datetime(2018, 1, 1, tzinfo=timezone.utc)
        ids = []
        for i in range(14):
            h, w = (a, b) if i % 2 == 0 else (b, a)
            fm = FootballMatch(source="flashscore", external_id=f"MV{i}", competition_id=COMP, start_time=t0 + timedelta(days=7 * i),
                               status="finished", home_team_id=h.id, away_team_id=w.id, format_version="t",
                               home_score=4 if h is a else 0, away_score=0 if h is a else 4)
            db.add(fm)
            db.flush()
            ids.append(fm.id)
        preds = mv.build_predictions(db, "football", set(ids))
        late = preds[ids[-2]]  # «Сильные» дома после серии разгромов
        assert late.prob("win", "regular_time", "home", None) > 0.6
        assert ids[0] not in preds  # без истории (меньше MIN_GAMES матчей) прогноза нет
        db.rollback()


def test_blend_fit_recovers_market_when_model_is_noise() -> None:
    import random

    rnd = random.Random(1)
    rows = []
    for _ in range(1500):
        pm = rnd.uniform(0.3, 0.7)
        rows.append({"pm": pm, "pmod": rnd.uniform(0.2, 0.8), "y": 1 if rnd.random() < pm else 0})
    a, b, c = mv.fit_blend(rows)
    assert abs(b - 1) < 0.35 and abs(c) < 0.25


def test_card_prediction_and_leg_check_observe_mode() -> None:
    from app.models import Match

    with SessionLocal() as db:
        a, b = Team(sport="football", name="Альфа"), Team(sport="football", name="Бета")
        db.add_all([a, b])
        db.flush()
        now = datetime.now(timezone.utc).replace(microsecond=0)
        for i in range(12):
            h, w = (a, b) if i % 2 == 0 else (b, a)
            db.add(FootballMatch(source="flashscore", external_id=f"MC{i}", competition_id=COMP,
                                 start_time=now - timedelta(days=60 - 4 * i), status="finished", home_team_id=h.id,
                                 away_team_id=w.id, format_version="t", home_score=3 if h is a else 0, away_score=0 if h is a else 3))
        mid = "fs-football-MCUP"
        db.add(Match(id=mid, sport="football", competition_id=COMP, date=now.date().isoformat(),
                     start_time=now + timedelta(hours=20), status="upcoming", is_demo=False,
                     payload={"id": mid, "participantA": "Альфа", "participantB": "Бета"}))
        db.add(FootballMatch(source="flashscore", external_id="MCUP", match_id=mid, competition_id=COMP,
                             start_time=now + timedelta(hours=20), status="upcoming", home_team_id=a.id, away_team_id=b.id,
                             format_version="t"))
        db.flush()
        assert mv.refresh_card_predictions(db) >= 1
        card = db.get(Match, mid).payload["modelV1"]
        assert card["method"] == "model-v1" and card["win"]["home"] > card["win"]["away"]
        pred = mv.predictions_for(db, [db.get(Match, mid)])[mid]
        chk = mv.leg_check(pred, "win", "regular_time", "home", None, 0.5)
        assert chk["mode"] == "observe" and chk["agrees"] is True and chk["marketPct"] == 50.0
        db.rollback()
