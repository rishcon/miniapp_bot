"""«Собрать свой экспресс»: параметры, сохранение, удаление; уведомления о матчах."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.db import SessionLocal
from app.models import ExpressReport, HistoryEvent, NotificationOutbox
from app.services import custom_express as ce
from app.services.flashscore_odds import mirror_to_snapshots
from app.services.lifecycle import notify_match_events
from tests.test_flashscore_odds import MARKET, add_quotes, make_match, settings


def _matches(db, n: int, start: datetime, prefix: str) -> list:
    out = []
    for i in range(n):
        fm = make_match(db, f"{prefix}{i}", start + timedelta(hours=i))
        add_quotes(db, fm, start - timedelta(hours=1), MARKET)
        mirror_to_snapshots(db, fm)
        out.append(fm)
    db.commit()
    return out


def test_build_custom_express_with_params_and_delete() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=5)
    day = start.date().isoformat()
    s = settings()
    with SessionLocal() as db:
        fms = _matches(db, 4, start, "CE")
        for fm in fms:
            db.get(type(fm), fm.id)
        from app.models import Match

        for fm in fms:  # дата карточки — день начала
            m = db.get(Match, fm.match_id)
            m.date = day
        db.commit()
        p = ce.CustomParams(date=day, sports=["football"], legs=2, min_total=3.0, markets=("handicap", "win"), risk="balance")
        report = ce.build_custom(db, s, p, owner_telegram_id=111, now=now)
        payload = report.versions[-1].payload
        assert report.id.startswith("my-") and report.title.startswith("Мой экспресс")
        assert len(payload["legs"]) == 2 and payload["totalOdds"] >= 3.0
        assert {leg["outcomeType"] for leg in payload["legs"]} <= {"handicap", "win"}
        assert payload["custom"]["params"]["risk"] == "balance"
        # «Собрать заново» без этих матчей
        used = [leg["matchId"] for leg in payload["legs"]]
        again = ce.build_custom(db, s, ce.CustomParams(date=day, sports=["football"], legs=2, min_total=3.0,
                                                       exclude=tuple(used)), owner_telegram_id=111, now=now)
        assert not set(used) & {leg["matchId"] for leg in again.versions[-1].payload["legs"]}
        with pytest.raises(ce.CustomExpressError):  # третий раз — матчей не осталось
            ce.build_custom(db, s, ce.CustomParams(date=day, sports=["football"], legs=2, min_total=3.0,
                                                   exclude=tuple(used + [lg["matchId"] for lg in again.versions[-1].payload["legs"]])),
                            owner_telegram_id=111, now=now)
        ce.delete_custom(db, report.id, now=now)
        assert db.get(ExpressReport, report.id) is None


def test_custom_express_api_and_validation(client, auth_headers) -> None:
    r = client.post("/api/v1/expresses/custom", json={"date": "2019-01-01", "sports": ["football"], "legs": 3},
                    headers=auth_headers)
    assert r.status_code == 422 and r.json()["code"] == "no_express"
    r = client.post("/api/v1/expresses/custom", json={"date": "2019-01-01", "sports": []}, headers=auth_headers)
    assert r.status_code == 422


def test_match_started_and_finished_notifications() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now - timedelta(minutes=10)
    s = settings()
    with SessionLocal() as db:
        db.execute(delete(NotificationOutbox))
        from app.models import User

        if db.scalar(select(User).where(User.telegram_id == 111)) is None:
            db.add(User(telegram_id=111))
        db.commit()
        fms = _matches(db, 2, start, "NM")
        from app.models import Match

        for fm in fms:
            db.get(Match, fm.match_id).date = start.date().isoformat()
        db.commit()
        others = tuple(m.id for m in db.scalars(select(Match).where(Match.date == start.date().isoformat()))
                       if not m.id.startswith("fs-football-NM"))  # матчи других тестов того же дня
        rep = ce.build_custom(db, s, ce.CustomParams(date=start.date().isoformat(), sports=["football"], legs=2,
                                                     min_total=3.0, exclude=others),
                              owner_telegram_id=111, now=start - timedelta(hours=2))
        sent = notify_match_events(db, s, now)
        assert sent >= 1
        texts = [n.text for n in db.scalars(select(NotificationOutbox))]
        assert any(t.startswith("▶️ <b>Начался матч") for t in texts)
        assert notify_match_events(db, s, now) == 0  # повторно не шлёт
        leg = rep.versions[-1].payload["legs"][0]
        db.add(HistoryEvent(id=f"he-{rep.id}-{leg['matchId']}", date=rep.date, sport="football", status="won", is_demo=False,
                            payload={"actualScore": "2:0"}))
        db.commit()
        assert notify_match_events(db, s, now + timedelta(hours=2)) >= 1
        assert any("✅ <b>Прошло</b>" in n.text for n in db.scalars(select(NotificationOutbox)))
