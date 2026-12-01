"""Бэктест market-v1 на сохранённых котировках Flashscore и план догрузки коэффициентов."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import update

from app.db import SessionLocal
from app.models.football import FootballMatch, OddsOpenLatest
from app.services import flashscore_network as net
from app.services.backtest import run_backtest
from tests.test_flashscore_odds import MARKET, add_quotes, make_match, settings

DAY = date(2020, 1, 10)


def _finish(db, fm: FootballMatch, home_won: bool) -> None:
    """Итоги Flashscore: хозяева выиграли (фора −0.5 и П1 прошли) или нет; тотал — меньше."""
    fm.status = "finished"
    for r in db.query(OddsOpenLatest).filter(OddsOpenLatest.football_match_id == fm.id):
        if r.market == "OVER_UNDER":
            r.result = "WON" if r.selection == "under" else "LOST"
        else:
            r.result = "WON" if (r.selection == "home") == home_won else "LOST"
    db.flush()


def test_backtest_builds_and_settles_expresses_from_stored_odds() -> None:
    with SessionLocal() as db:
        fms = []
        for i, won in enumerate((True, True, True, False)):
            start = datetime(2020, 1, 10, 14 + i, 0, tzinfo=timezone.utc)  # 20:00+ по Алматы
            fm = make_match(db, f"bt{i}", start, status="finished")
            add_quotes(db, fm, start, MARKET)
            _finish(db, fm, won)
            fms.append(fm)
        db.commit()
        res = run_backtest(db, DAY, date(2020, 1, 11), settings=settings())
        latest = res["variants"]["latest"]
        assert res["summary"]["matches"] == 4
        # «больше 2.5» по 1.70 отсекается (у 1xBet хуже рынка: 1.70 × 0.558 < 0.95) → фора хозяев −0.5 по 1.85
        assert latest["pool"]["n"] == 4 and latest["pool"]["won"] == 3
        assert latest["expresses"]["count"] == 2  # 2 × 1.85 = 3.42 ≥ 3.00, два экспресса из двух событий
        assert [e["totalOdds"] for e in latest["list"]] == [3.42, 3.42]
        assert all(lg["market"] == "handicap" and lg["line"] == -0.5 for e in latest["list"] for lg in e["legs"])
        assert sorted(e["result"] for e in latest["list"]) == ["lost", "won"]
        assert latest["expresses"]["roi"] == 0.71  # (3.42 − 1 − 1) / 2
        assert latest["legs"]["won"] == 3 and latest["legs"]["lost"] == 1
        assert latest["calibration"][0]["n"] == 4
        db.execute(update(FootballMatch).where(FootballMatch.id.in_([f.id for f in fms])).values(status="upcoming"))
        db.commit()


def test_backfill_plan_includes_matches_without_settled_odds() -> None:
    with SessionLocal() as db:
        s = settings()
        start = datetime(2019, 5, 1, 15, 0, tzinfo=timezone.utc)
        no_odds = make_match(db, "bf1", start, status="finished")
        pre_only = make_match(db, "bf2", start, status="finished")
        add_quotes(db, pre_only, start, MARKET)  # коэффициенты до начала, итогов нет
        settled = make_match(db, "bf3", start, status="finished")
        add_quotes(db, settled, start, MARKET)
        _finish(db, settled, True)
        asked = make_match(db, "bf4", start, status="finished")
        asked.details = {"netFetched": {"oddsFinal": start.isoformat()}}
        db.commit()
        plan = {fm.external_id for fm in net.backfill_plan(db, s, datetime(2019, 4, 30, tzinfo=timezone.utc),
                                                           datetime(2019, 5, 2, tzinfo=timezone.utc))}
        assert plan == {"bf1", "bf2"}
