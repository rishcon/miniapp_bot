"""Досрочный итог события: исход решён, хотя матч ещё идёт (25.12.2026)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.models import (ExpressReport, ExpressReportVersion, HistoryEvent, HistoryExpress, Match, NotificationOutbox, User)
from app.services import lifecycle
from app.services.early_result import decided, early_result
from tests.test_express_format import cfg

T = datetime(2036, 5, 1, 18, tzinfo=timezone.utc)


def live(*seen: tuple[int, str, list[list[int]]]) -> dict:
    hist = [{"score": s, "periods": p, "updatedAt": (T + timedelta(minutes=m)).isoformat()} for m, s, p in seen]
    return {**hist[-1], "history": hist}


def match(sport: str, lv: dict, status: str = "live") -> SimpleNamespace:
    return SimpleNamespace(sport=sport, status=status, payload={"live": lv})


def sel(market: str, side: str, line: str | None = None, period: str = "regular_time") -> dict:
    return {"market": market, "side": side, "line": line, "period": period}


OT = [[1, 0], [1, 2], [1, 1], [0, 0]]


def test_regular_time_over_when_overtime_goes_on() -> None:
    """Шанхайские Драконы — Динамо 24.12.2026: 3:3 после трёх периодов, идёт овертайм — фора +1.5 прошла."""
    m = match("hockey", live((0, "3:3", OT), (3, "3:4", [*OT[:3], [0, 1]])))
    now = T + timedelta(minutes=4)
    assert early_result(m, sel("handicap", "home", "1.5"), now) == ("won", "3:3")  # гол в овертайме не считается
    assert early_result(m, sel("win", "away"), now) == ("lost", "3:3")
    # третий период ещё идёт — победа и фора не решаются, даже при крупном счёте
    third = match("hockey", live((0, "5:0", [[3, 0], [2, 0], [0, 0]]), (3, "5:0", [[3, 0], [2, 0], [0, 0]])))
    assert early_result(third, sel("handicap", "home", "1.5"), now) is None
    # вся игра с овертаймом решается только официальным итогом
    assert early_result(m, sel("win", "home", None, "match"), now) is None


@pytest.mark.parametrize(("market", "side", "line", "score", "want"), [
    ("total", "over", "2.5", (2, 1), "won"), ("total", "under", "2.5", (2, 1), "lost"),
    ("total", "over", "2.5", (1, 1), None), ("total", "under", "2.5", (0, 0), None),
    ("total", "over", "3", (2, 1), None),  # ровно линия: возврат ещё может стать выигрышем
    ("btts", "yes", None, (1, 1), "won"), ("btts", "no", None, (1, 1), "lost"), ("btts", "yes", None, (4, 0), None),
    ("individual_total", "away_over", "0.5", (0, 1), "won"), ("individual_total", "home_under", "1.5", (2, 0), "lost"),
    ("individual_total", "home_over", "0.5", (0, 3), None),
    ("win", "home", None, (5, 0), None), ("handicap", "away", "-1.5", (0, 5), None),
])
def test_only_growing_score_decides(market, side, line, score, want) -> None:
    assert decided(market, side, Decimal(line) if line else None, *score, closed=False) == want


def test_needs_confirmation_and_fresh_score() -> None:
    over = sel("total", "over", "2.5")
    one = (0, "2:1", [[1, 1], [1, 0]])
    now = T + timedelta(minutes=7)
    assert early_result(match("football", live(one)), over, T) is None  # одно показание
    assert early_result(match("football", live(one, (3, *one[1:]))), over, now) is None  # гол ещё могут отменить
    held = live(one, (3, *one[1:]), (6, *one[1:]))
    assert early_result(match("football", held), over, now) == ("won", "2:1")
    assert early_result(match("football", live(one, (3, "1:1", [[1, 1], [0, 0]]), (6, *one[1:]))), over, now) is None
    assert early_result(match("football", held), over, T + timedelta(minutes=30)) is None  # счёт устарел
    assert early_result(match("football", held, "finished"), over, now) is None  # дальше — официальный итог
    broken = live((0, "2:1", [[1, 1]]), (6, "2:1", [[1, 1]]))  # периоды не сходятся со счётом
    assert early_result(match("football", broken), over, now) is None


def seed(db, live_payload: dict) -> None:
    def leg(mid: str, market: str, side: str, line: str | None) -> dict:
        return {"matchId": mid, "sport": "football", "competitionId": "fb-eng-premier-league", "tournament": "АПЛ",
                "participantA": f"A{mid}", "participantB": f"B{mid}", "outcomeText": "исход", "odds": 1.6,
                "outcomeType": market, "gamePeriod": "regular_time", "status": "preliminary",
                "startTimeIso": T.isoformat(), "selection": sel(market, side, line)}
    for mid, st, extra in (("er1", "live", {"live": live_payload}),
                           ("er2", "finished", {"score": "1:0", "periodScores": [{"label": "Основное время", "home": 1, "away": 0}]})):
        db.add(Match(id=mid, sport="football", competition_id="fb-eng-premier-league", date="2036-05-01", start_time=T,
                     status=st, is_demo=False, payload={"participantA": "A", "participantB": "B", **extra}))
    db.add(ExpressReport(id="exp-early", date="2036-05-01", title="Экспресс №1", is_demo=False))
    db.flush()
    payload = {"id": "exp-early", "title": "Экспресс №1", "date": "2036-05-01", "totalOdds": 2.56, "bookmaker": "1xBet",
               "legs": [leg("er1", "total", "over", "2.5"), leg("er2", "win", "home", None)]}
    db.add(ExpressReportVersion(report_id="exp-early", version=1, generated_at=T, status="preliminary",
                                is_changed=False, total_odds=2.56, analysis_version="t", payload=payload))
    db.add(User(id=880088, telegram_id=880088))
    db.commit()


def finish(db, home: int, away: int) -> None:
    m = db.get(Match, "er1")
    m.status = "finished"
    m.payload = {**m.payload, "score": f"{home}:{away}",
                 "periodScores": [{"label": "Основное время", "home": home, "away": away}]}
    db.commit()


@pytest.mark.parametrize(("final", "status", "corrected"), [((3, 1), "won", 0), ((1, 1), "lost", 1)])
def test_express_closed_early_then_checked_against_official(monkeypatch, final, status, corrected) -> None:
    """Экспресс закрывается сразу; после матча итог сверяется с официальным, отменённый гол — исправление."""
    monkeypatch.setattr("app.services.access.allowed_ids", lambda db, s: {880088})
    s, one, now = cfg(), (0, "2:1", [[1, 1], [1, 0]]), T + timedelta(minutes=7)
    with SessionLocal() as db:
        monkeypatch.setattr(lifecycle, "_active_reports", lambda d: [d.get(ExpressReport, "exp-early")])
        try:
            seed(db, live(one, (6, *one[1:])))
            lifecycle.settle(db, s, now)
            he, hx = db.get(HistoryEvent, "he-exp-early-er1"), db.get(HistoryExpress, "hx-exp-early")
            assert (he.status, he.payload["actualScore"], he.payload["early"]) == ("won", "2:1", True)
            assert hx.status == hx.payload["status"] == "won"
            lifecycle.notify_match_events(db, s, now)
            # живой счёт устарел — решённое событие не возвращается в «ожидается»
            lifecycle.settle(db, s, now + timedelta(minutes=40))
            assert db.get(HistoryEvent, "he-exp-early-er1").status == "won"
            finish(db, *final)
            lifecycle.settle(db, s, now + timedelta(hours=1))
            lifecycle.notify_match_events(db, s, now + timedelta(hours=1))
            db.expire_all()
            he, hx = db.get(HistoryEvent, "he-exp-early-er1"), db.get(HistoryExpress, "hx-exp-early")
            assert (he.status, he.payload["actualScore"]) == (status, f"{final[0]}:{final[1]}") and "early" not in he.payload
            assert hx.status == hx.payload["status"] == status
            assert hx.payload["legs"][0]["actualScore"] == f"{final[0]}:{final[1]}" and "early" not in hx.payload["legs"][0]
            box = {n.idempotency_key: n.text for n in db.scalars(select(NotificationOutbox).where(NotificationOutbox.telegram_id == 880088))}
            assert "Матч ещё идёт" in box["leg-result:exp-early:er1:880088"]
            assert sum(k.startswith("leg-corrected:") for k in box) == corrected
            assert sum(k.startswith("express-result:") for k in box) == 1 + corrected
        finally:
            db.rollback()
            db.execute(delete(NotificationOutbox).where(NotificationOutbox.telegram_id == 880088))
            db.execute(delete(HistoryEvent).where(HistoryEvent.id.like("he-exp-early-%")))
            db.execute(delete(HistoryExpress).where(HistoryExpress.id == "hx-exp-early"))
            db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id == "exp-early"))
            db.execute(delete(ExpressReport).where(ExpressReport.id == "exp-early"))
            db.execute(delete(Match).where(Match.id.in_(("er1", "er2"))))
            db.execute(delete(User).where(User.id == 880088))
            db.commit()
