"""Лаборатория моделей: признаки на момент матча без утечки, логистическая регрессия, бутстреп."""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models.football import FootballMatch, Team
from app.services import model_lab as ml

COMP = "fb-eng-premier-league"


def _matches(db, n: int = 10):
    a, b = Team(sport="football", name="Альфа"), Team(sport="football", name="Бета")
    db.add_all([a, b])
    db.flush()
    t0 = datetime(2017, 1, 1, tzinfo=timezone.utc)
    out = []
    for i in range(n):
        h, w = (a, b) if i % 2 == 0 else (b, a)
        fm = FootballMatch(source="flashscore", external_id=f"ML{i}", competition_id=COMP, start_time=t0 + timedelta(days=4 * i),
                           status="finished", home_team_id=h.id, away_team_id=w.id, format_version="t",
                           home_score=2 if i % 3 else 0, away_score=1)
        db.add(fm)
        out.append(fm)
    db.flush()
    return out


def test_features_ignore_own_and_future_results() -> None:
    with SessionLocal() as db:
        ms = _matches(db)
        k = 7
        before = ml.point_in_time_features(db, "football", {ms[k].id})[ms[k].id]
        for fm in ms[k:]:  # результат самого матча и всех следующих меняется — признаки матча k не должны
            fm.home_score, fm.away_score = 9, 0
        db.flush()
        after = ml.point_in_time_features(db, "football", {ms[k].id})[ms[k].id]
        assert before == after
        assert before["home"]["rest"] == 4.0 and before["home"]["form"] is not None
        db.rollback()


def test_logistic_recovers_slope_and_bootstrap_is_paired() -> None:
    rnd = random.Random(3)
    xs, ys = [], []
    for _ in range(4000):
        L = rnd.uniform(-2, 2)
        p = 1 / (1 + math.exp(-1.3 * L))
        xs.append([1.0, 0.0, L])
        ys.append(1 if rnd.random() < p else 0)
    w = ml.fit_logistic(xs, ys, 0.3, [0.0, 0.0, 1.0], [True, True, True])
    assert abs(w[2] - 1.3) < 0.15
    rows = [{"match": i // 2, "y": ys[i], "a": 0.6, "b": 0.6} for i in range(200)]
    assert ml.paired_bootstrap(rows, "a", "b", reps=50)["delta"] == 0.0


def test_design_requires_model_for_blend() -> None:
    r = {"p_open": 0.6, "pmod": None, "market": "win", "x": {"form": 0.5}}
    assert ml.design(r, "blend") is None
    assert ml.design(r, "recal") == [1.0, 0.0, math.log(0.6 / 0.4)]
    assert len(ml.design(r, "stats")) == 3 + len(ml.WIN_FEATS) + len(ml.TOT_FEATS)
