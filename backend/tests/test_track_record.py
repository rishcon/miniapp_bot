"""«Учёт»: прошло и ожидалось, замены (что выбрал бот и что стояло в итоге), запасные варианты — только админам."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import delete

from app.config import get_settings
from app.db import SessionLocal
from app.models import ExpressReport, ExpressReportVersion, HistoryExpress, Match
from app.services import track_record as tr

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
MATCHES = {"tr-a": (90, 80), "tr-b": (70, 80), "tr-c": (100, 95)}  # победы хозяев: a, c


def leg(mid: str, odds: float, pct: float) -> dict:
    return {"matchId": mid, "participantA": mid, "participantB": "гость", "outcomeText": "Победа хозяев", "odds": odds,
            "status": "awaiting", "market": {"probabilityPct": pct},
            "selection": {"market": "win", "period": "match", "side": "home", "line": None, "bookmaker": "1xBet.kz"}}


def shadow_leg(mid: str, odds: float, p: float) -> dict:
    return {"matchId": mid, "market": "win", "period": "match", "side": "home", "line": None, "odds": odds,
            "bookmaker": "1xBet.kz", "marketProbability": p}


@pytest.fixture
def report(monkeypatch):
    # счёт матча проверяют другие тесты; здесь — по таблице
    monkeypatch.setattr(tr, "leg_result", lambda m, l, db=None: ("won" if MATCHES[m.id][0] > MATCHES[m.id][1] else "lost", "—"))
    rid = "exp-2026-12-25-1"
    bot, final = [leg("tr-a", 1.5, 65), leg("tr-b", 1.8, 50)], [leg("tr-a", 1.5, 65), leg("tr-c", 1.7, 55)]
    shadow = {"both55": [shadow_leg("tr-a", 1.5, 0.65), shadow_leg("tr-c", 1.7, 0.55)]}
    with SessionLocal() as db:
        for mid in MATCHES:
            db.add(Match(id=mid, sport="basketball", competition_id="bk-nba", date="2026-12-25", start_time=NOW,
                         status="finished", payload={}))
        db.add(ExpressReport(id=rid, date="2026-12-25", title="Экспресс №1", is_demo=False))
        for n, (reason, legs, total) in enumerate([(None, bot, 2.7), ("Обновление коэффициентов", bot, 2.65),
                                                   ("Замена события", final, 2.55)], start=1):
            db.add(ExpressReportVersion(report_id=rid, version=n, generated_at=NOW, status="preliminary", total_odds=total,
                                        change_reason=reason, payload={"legs": legs, "totalOdds": total, "shadow": shadow}))
        db.add(HistoryExpress(id=f"hx-{rid}", date="2026-12-25", status="won", is_demo=False, payload={
            "legs": [{"matchId": "tr-a", "status": "won"}, {"matchId": "tr-c", "status": "won"}]}))
        db.commit()
    yield rid
    with SessionLocal() as db:
        db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id == rid))
        db.execute(delete(HistoryExpress).where(HistoryExpress.id == f"hx-{rid}"))
        db.execute(delete(ExpressReport).where(ExpressReport.id == rid))
        db.execute(delete(Match).where(Match.id.in_(MATCHES)))
        db.commit()


def _one(admin: bool) -> dict:
    s = get_settings().model_copy(update={"express_rules_since": "2026-12-25"})
    with SessionLocal() as db:
        return tr.track_record(db, s, admin)["periods"][0]


def test_bot_version_index() -> None:
    assert tr.bot_version_index([None, "Обновление коэффициентов"]) == (1, False)
    assert tr.bot_version_index([None, "Обновление коэффициентов", "Замена события", "Замена события"]) == (1, True)
    # пересборка — новый выбор бота: замены до неё не считаются
    assert tr.bot_version_index([None, "Замена события", "Пересборка по новым правилам"]) == (2, False)


def test_summary_verdict() -> None:
    assert tr._summary([("won", 0.4, 1.5), ("pending", 0.4, 0.0)]) == {
        "decided": 1, "won": 1, "expected": 0.4, "profit": 1.5, "verdict": "few", "pending": 1}
    lost = [("lost", 0.4, -1.0)] * 30
    assert tr._summary(lost)["verdict"] == "worse"
    assert tr._summary(lost[:18] + [("won", 0.4, 1.5)] * 12)["verdict"] == "normal"


def test_refunded_leg_is_not_counted() -> None:
    e = tr._entry([leg("tr-a", 1.5, 65), leg("tr-b", 1.8, 50)], ["won", "refund"], 2.7)
    assert e["status"] == "won" and e["odds"] == 1.5 and e["expected"] == pytest.approx(0.65)


def test_replacement_and_variants(report: str) -> None:
    p = _one(admin=True)
    assert p["expresses"]["won"] == 1 and p["expresses"]["profit"] == 1.55
    assert p["expresses"]["expected"] == 0.4 and p["events"]["decided"] == 2
    r = p["replacements"]
    assert (r["bot"]["won"], r["bot"]["profit"], r["final"]["won"], r["final"]["profit"]) == (0, -1.0, 1, 1.55)
    item = r["items"][0]
    assert [x["participantA"] for x in item["removed"]] == ["tr-b"] and [x["participantA"] for x in item["added"]] == ["tr-c"]
    assert (item["botOdds"], item["finalOdds"]) == (2.65, 2.55)  # кэф бота — прямо перед заменой
    v = p["variants"][0]  # вариант сравнивается с выбором бота, а не с заменой
    assert v["id"] == "both55" and v["different"] == 1 and v["variant"]["won"] == 1 and v["bot"]["won"] == 0


def test_variants_hidden_from_non_admin(report: str) -> None:
    assert _one(admin=False)["variants"] is None


def test_endpoint(client, auth_headers) -> None:
    assert client.get("/api/v1/history/track-record").status_code == 401
    body = client.get("/api/v1/history/track-record", headers=auth_headers).json()
    assert [p["id"] for p in body["periods"]] == ["current", "before", "all"]
