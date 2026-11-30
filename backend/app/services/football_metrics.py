"""Воспроизводимые показатели команды и игроков на момент времени `as_of`.

Используются только матчи, начавшиеся строго раньше `as_of`, и только данные, полученные (fetched_at)
не позже `as_of`, если задан `strict_knowledge=True` (для исследований без заглядывания в будущее).
Весов и «оценок» факторов здесь нет — только счётные величины и средние по фактическим данным.
Отсутствующие показатели не превращаются в 0: среднее считается по матчам, где значение есть,
и рядом указывается число таких матчей.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import mean
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import StandingsSnapshot
from app.models.football import FootballMatch, MatchLineup, MatchPlayerStat, MatchTeamStat


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def history(db: Session, team_id: int, as_of: datetime, exclude_external: str | None = None,
            strict_knowledge: bool = False) -> list[FootballMatch]:
    stmt = (select(FootballMatch)
            .where(or_(FootballMatch.home_team_id == team_id, FootballMatch.away_team_id == team_id),
                   FootballMatch.status == "finished", FootballMatch.start_time < as_of,
                   FootballMatch.home_score.is_not(None))
            .order_by(FootballMatch.start_time.desc()))
    rows = [r for r in db.scalars(stmt) if r.external_id != exclude_external]
    if strict_knowledge:
        rows = [r for r in rows if _utc(r.first_seen_at) <= as_of or _utc(r.start_time) + timedelta(hours=3) <= as_of]
    return rows


def _points(fm: FootballMatch, team_id: int) -> tuple[int, int, int]:
    home = fm.home_team_id == team_id
    gf, ga = (fm.home_score, fm.away_score) if home else (fm.away_score, fm.home_score)
    pts = 3 if gf > ga else 1 if gf == ga else 0
    return pts, gf, ga


def _form(rows: list[FootballMatch], team_id: int, n: int) -> dict[str, Any] | None:
    sel = rows[:n]
    if not sel:
        return None
    res = []
    pts = gf = ga = 0
    for r in sel:
        p, f, a = _points(r, team_id)
        pts, gf, ga = pts + p, gf + f, ga + a
        res.append("W" if p == 3 else "D" if p == 1 else "L")
    return {"matches": len(sel), "results": "".join(res), "points": pts, "goalsFor": gf, "goalsAgainst": ga,
            "avgGoalsFor": round(gf / len(sel), 2), "avgGoalsAgainst": round(ga / len(sel), 2)}


def _stat_avg(db: Session, rows: list[FootballMatch], team_id: int, key: str, against: bool = False) -> dict[str, Any] | None:
    vals = []
    for r in rows:
        st = db.scalar(select(MatchTeamStat).where(MatchTeamStat.football_match_id == r.id, MatchTeamStat.period == "match",
                                                   MatchTeamStat.stat_key == key))
        if st is None:
            continue
        home = r.home_team_id == team_id
        mine = home != against
        v = st.home_value if mine else st.away_value
        if v is not None:
            vals.append(float(v))
    if not vals:
        return None
    return {"avg": round(mean(vals), 2), "matches": len(vals)}


def _load(rows: list[FootballMatch], as_of: datetime) -> dict[str, int]:
    out = {}
    for days in (7, 14, 30):
        out[f"last{days}d"] = sum(1 for r in rows if _utc(r.start_time) >= as_of - timedelta(days=days))
    return out


def _lineup_stability(db: Session, rows: list[FootballMatch], team_id: int, n: int = 5) -> dict[str, Any] | None:
    starters = []
    for r in rows[:n]:
        side = "home" if r.home_team_id == team_id else "away"
        lu = db.scalar(select(MatchLineup).where(MatchLineup.football_match_id == r.id, MatchLineup.side == side)
                       .order_by(MatchLineup.fetched_at.desc()).limit(1))
        if lu is None:
            continue
        starters.append({p.get("playerId") for p in lu.players if p.get("group") == "starter" and p.get("playerId")})
    if len(starters) < 2:
        return {"matchesWithLineups": len(starters), "changes": None,
                "note": "Недостаточно сохранённых составов для расчёта стабильности"} if starters else None
    changes = [len(prev - cur) for cur, prev in zip(starters, starters[1:], strict=False)]
    return {"matchesWithLineups": len(starters), "changes": changes, "avgChanges": round(mean(changes), 2)}


def _vs_level(db: Session, rows: list[FootballMatch], team_id: int, as_of: datetime) -> dict[str, Any] | None:
    """Результаты против верхней/нижней половины таблицы — по последнему снимку, известному на as_of."""
    comp_ids = {r.competition_id for r in rows if r.competition_id}
    if not comp_ids:
        return None
    out: dict[str, Any] = {"top": [0, 0, 0], "bottom": [0, 0, 0]}
    from app.services.entity_matching import team_external_id

    used = 0
    for comp in comp_ids:
        snap = db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.competition_id == comp,
                                                         StandingsSnapshot.source == "flashscore",
                                                         StandingsSnapshot.fetched_at <= as_of)
                         .order_by(StandingsSnapshot.fetched_at.desc()).limit(1))
        if snap is None:
            continue
        table = snap.groups[0]["rows"]
        half = len(table) / 2
        pos = {r["teamId"]: r["position"] for r in table if r.get("teamId")}
        for r in rows:
            if r.competition_id != comp:
                continue
            opp = r.away_team_id if r.home_team_id == team_id else r.home_team_id
            ext = team_external_id(db, opp, "flashscore") if opp else None
            if ext not in pos:
                continue
            p, _, _ = _points(r, team_id)
            bucket = out["top" if pos[ext] <= half else "bottom"]
            bucket[0 if p == 3 else 1 if p == 1 else 2] += 1
            used += 1
    if not used:
        return None
    return {k: {"wins": v[0], "draws": v[1], "losses": v[2]} for k, v in out.items()} | {
        "note": "Уровень соперника — по таблице, известной на момент расчёта"}


def team_metrics(db: Session, team_id: int, as_of: datetime, exclude_external: str | None = None,
                 strict_knowledge: bool = False) -> dict[str, Any]:
    as_of = _utc(as_of)
    rows = history(db, team_id, as_of, exclude_external, strict_knowledge)
    home_rows = [r for r in rows if r.home_team_id == team_id]
    away_rows = [r for r in rows if r.away_team_id == team_id]
    last = rows[0] if rows else None
    return {
        "asOf": as_of.isoformat(), "matchesAvailable": len(rows),
        "form": {f"last{n}": _form(rows, team_id, n) for n in (3, 5, 10)},
        "home": _form(home_rows, team_id, 10), "away": _form(away_rows, team_id, 10),
        "xg": _stat_avg(db, rows[:10], team_id, "expected_goals"),
        "xga": _stat_avg(db, rows[:10], team_id, "expected_goals", against=True),
        "shots": _stat_avg(db, rows[:10], team_id, "shots_total"),
        "shotsOnTarget": _stat_avg(db, rows[:10], team_id, "shots_on_target"),
        "possession": _stat_avg(db, rows[:10], team_id, "ball_possession"),
        "restDays": round((as_of - _utc(last.start_time)).total_seconds() / 86400, 1) if last else None,
        "matchesPlayed": _load(rows, as_of),
        "lineupStability": _lineup_stability(db, rows, team_id),
        "vsLevel": _vs_level(db, rows, team_id, as_of),
        "travelDistanceKm": None,
        "notes": ["Расстояние между стадионами не рассчитано: координат стадионов в данных нет."],
    }


def player_load(db: Session, player_id: int, as_of: datetime) -> dict[str, Any]:
    """Минуты игрока за 7/14/30 дней до as_of (по сохранённой индивидуальной статистике)."""
    as_of = _utc(as_of)
    rows = db.execute(select(MatchPlayerStat.value, FootballMatch.start_time)
                      .join(FootballMatch, FootballMatch.id == MatchPlayerStat.football_match_id)
                      .where(MatchPlayerStat.player_id == player_id, MatchPlayerStat.stat_key == "MATCH_MINUTES_PLAYED",
                             FootballMatch.start_time < as_of)).all()
    out: dict[str, Any] = {"matchesWithData": len(rows)}
    for days in (7, 14, 30):
        out[f"minutes{days}d"] = sum(float(v or 0) for v, t in rows if _utc(t) >= as_of - timedelta(days=days))
    return out


def player_aggregates(db: Session, player_id: int, as_of: datetime, last_n: int | None = None) -> dict[str, Any]:
    """Сумма и среднее по показателям за матчи, где игрок выходил на поле (played=True)."""
    as_of = _utc(as_of)
    rows = db.execute(select(MatchPlayerStat.stat_key, MatchPlayerStat.value, MatchPlayerStat.football_match_id,
                             FootballMatch.start_time)
                      .join(FootballMatch, FootballMatch.id == MatchPlayerStat.football_match_id)
                      .where(MatchPlayerStat.player_id == player_id, MatchPlayerStat.played.is_(True),
                             FootballMatch.start_time < as_of)
                      .order_by(FootballMatch.start_time.desc())).all()
    match_ids: list[int] = []
    for _, _, mid, _ in rows:
        if mid not in match_ids:
            match_ids.append(mid)
    keep = set(match_ids[:last_n]) if last_n else set(match_ids)
    acc: dict[str, list[float]] = {}
    for key, val, mid, _ in rows:
        if mid in keep and val is not None:
            acc.setdefault(key, []).append(float(val))
    return {"matches": len(keep), "stats": {k: {"sum": round(sum(v), 3), "avg": round(mean(v), 3), "n": len(v)}
                                           for k, v in acc.items()}}
