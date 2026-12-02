"""Учёт ИИ-проверки кандидатов (pick_checks): помогает ли поиск новостей или только повторяет рынок.

По каждой проверке: категория (снято / факты «против» / факты «за» / без фактов), итог исхода,
вероятность рынка на момент проверки и сдвиг коэффициента 1xBet от проверки до начала матча.
Если ИИ находит новость раньше рынка, коэффициент после находки «за» должен падать, после «против» — расти.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Match, OddsSnapshot, PickCheck
from app.services.lifecycle import leg_result
from app.services.odds import Quote, canonical_bookmaker, consensus

CATEGORIES = {
    "veto": "Снято ИИ",
    "against": "Есть факты «против», не снято",
    "for": "Только факты «за»",
    "none": "Без значимых фактов",
}
PREFERRED = "1xBet"
SAME_BUILD = timedelta(minutes=15)  # снимок коэффициентов той же сборки пишется чуть позже проверки


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_key(key: str) -> dict[str, Any]:
    market, period, side, line = (key.split(":") + ["", "", "", ""])[:4]
    return {"market": market, "period": period, "side": side, "line": Decimal(line) if line else None}


def category(check: PickCheck) -> str:
    if check.verdict == "veto":
        return "veto"
    fresh = [f for f in check.findings or [] if not f.get("stale")]
    if any(f.get("impact") == "against" for f in fresh):
        return "against"
    if any(f.get("impact") == "for" for f in fresh):
        return "for"
    return "none"


def _quotes(db: Session, match_id: str, until: datetime | None) -> list[Quote]:
    """Последняя котировка каждого букмекера/рынка, известная к моменту `until`."""
    q = select(OddsSnapshot).where(OddsSnapshot.match_id == match_id)
    latest: dict[tuple, OddsSnapshot] = {}
    for s in db.scalars(q.order_by(OddsSnapshot.fetched_at, OddsSnapshot.id)):
        if until is not None and _utc(s.fetched_at) > until:
            break
        latest[(canonical_bookmaker(s.bookmaker), s.market, s.period, s.side, s.line)] = s
    return [Quote(bookmaker=k[0], market=s.market, period=s.period, side=s.side,
                  line=Decimal(s.line) if s.line is not None else None, value=Decimal(s.value), selectable=True,
                  fetched_at=_utc(s.fetched_at), source_updated_at=None, provider_label=s.provider_label,
                  provider=s.provider)
            for k, s in latest.items()]


def _pick(quotes: list[Quote], sel: dict[str, Any]) -> tuple[float | None, float | None]:
    """(коэффициент 1xBet, вероятность рынка без маржи) для исхода."""
    odds = next((float(q.value) for q in quotes if q.bookmaker.lower().startswith(PREFERRED.lower())
                 and (q.market, q.period, q.side, q.line) == (sel["market"], sel["period"], sel["side"], sel["line"])),
                None)
    view = consensus(quotes).get((sel["market"], sel["period"], sel["side"], sel["line"]))
    return odds, (view.median if view else None)


def audit_rows(db: Session) -> list[dict[str, Any]]:
    rows = []
    checks = db.scalars(select(PickCheck).where(PickCheck.status.in_(("ok", "partial"))).order_by(PickCheck.created_at))
    seen: set[tuple[str, str]] = set()
    for c in checks:
        if (c.match_id, c.selection_key) in seen:
            continue  # повторная проверка того же исхода (кеш истёк) — учитывается первая
        seen.add((c.match_id, c.selection_key))
        match = db.get(Match, c.match_id)
        if match is None:
            continue
        sel = parse_key(c.selection_key)
        start = _utc(match.start_time)
        odds_at, prob_at = _pick(_quotes(db, match.id, _utc(c.created_at) + SAME_BUILD), sel)
        odds_close, _ = _pick(_quotes(db, match.id, start), sel)
        status, score = leg_result(match, {"status": "ok", "selection": {**sel, "bookmaker": "1xBet.kz",
                                   "line": None if sel["line"] is None else str(sel["line"])}}, db)
        fresh = [f for f in c.findings or [] if not f.get("stale")]
        rows.append({
            "checkId": c.id, "matchId": match.id, "sport": match.sport, "start": start.isoformat() if start else None,
            "teams": f"{match.payload.get('participantA')} — {match.payload.get('participantB')}",
            "selection": c.selection_key, "category": category(c), "verdict": c.verdict,
            "reasons": c.reasons or [], "for": sum(f.get("impact") == "for" for f in fresh),
            "against": sum(f.get("impact") == "against" for f in fresh),
            "oddsAtCheck": odds_at, "oddsClose": odds_close, "probAtCheck": prob_at,
            "move": round(odds_close / odds_at - 1, 4) if odds_at and odds_close else None,
            "result": status, "score": score, "checkedAt": _utc(c.created_at).isoformat(),
        })
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for key, label in CATEGORIES.items():
        g = [r for r in rows if r["category"] == key]
        settled = [r for r in g if r["result"] in ("won", "lost")]
        won = sum(r["result"] == "won" for r in settled)
        probs = [r["probAtCheck"] for r in settled if r["probAtCheck"] is not None]
        moves = [r["move"] for r in g if r["move"] is not None]
        out[key] = {
            "label": label, "checks": len(g), "settled": len(settled), "won": won,
            "rate": round(won / len(settled), 4) if settled else None,
            "expected": round(sum(probs) / len(probs), 4) if probs else None,
            "avgMove": round(sum(moves) / len(moves), 4) if moves else None,
            "shortened": sum(m < 0 for m in moves), "drifted": sum(m > 0 for m in moves),
        }
    return out


def run_audit(db: Session) -> dict[str, Any]:
    rows = audit_rows(db)
    return {"generatedAt": datetime.now(timezone.utc).isoformat(), "total": len(rows),
            "summary": summarize(rows), "rows": rows}
