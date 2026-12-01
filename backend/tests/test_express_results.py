"""Итоги событий и экспресса для вкладки «Сегодня» (жёлтый — ждёт/идёт, зелёный — прошло, красный — нет)."""

from __future__ import annotations

from datetime import datetime, timezone

from app.api.v1 import _with_results
from app.db import SessionLocal
from app.models import HistoryEvent, HistoryExpress, Match


def test_leg_and_express_results() -> None:
    with SessionLocal() as db:
        db.add_all([
            HistoryEvent(id="he-exp-r-m1", date="2037-01-01", sport="football", status="won", is_demo=False,
                         payload={"actualScore": "2:0"}),
            HistoryEvent(id="he-exp-r-m2", date="2037-01-01", sport="hockey", status="pending", is_demo=False,
                         payload={"actualScore": "—"}),
            HistoryExpress(id="hx-exp-r", date="2037-01-01", status="pending", is_demo=False, payload={}),
            Match(id="m2-live", sport="hockey", competition_id="hk-khl", date="2037-01-01",
                  start_time=datetime(2037, 1, 1, 12, tzinfo=timezone.utc), status="live", is_demo=False,
                  payload={"score": "1:1"}),
        ])
        db.commit()
        out = _with_results(db, "exp-r", {"legs": [{"matchId": "m1"}, {"matchId": "m2-live"}, {"matchId": "m3"}]})
    res = [leg["result"] for leg in out["legs"]]
    assert res[0] == {"status": "won", "actualScore": "2:0"}
    assert res[1] == {"status": "live", "actualScore": "1:1"}  # истории ещё нет — матч идёт
    assert res[2] == {"status": "pending", "actualScore": None}
    assert out["result"] == {"status": "live"}


def test_started_match_without_result_shows_live() -> None:
    from datetime import timedelta

    from app.models import utcnow

    with SessionLocal() as db:
        db.add(Match(id="m-started", sport="hockey", competition_id="hk-khl", date="2037-01-02",
                     start_time=utcnow() - timedelta(minutes=40), status="upcoming", is_demo=False, payload={}))
        db.commit()
        out = _with_results(db, "exp-s", {"legs": [{"matchId": "m-started"}]})
    assert out["legs"][0]["result"] == {"status": "live", "actualScore": None}
