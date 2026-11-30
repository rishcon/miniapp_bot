"""Предматчевые данные Flashscore (GraphQL, HAR предстоящего матча 30.11.2026).

- dplie — вероятные составы: predictedLineup с группой PREDICTED_STARTERS («Вероятные составы»);
- dsof — место команд в таблице (table.rows[].values[].label «16.») и последние 5 матчей. В stats
  eventStageId 74 = итоговый счёт, 12 = первый тайм, 13 = второй тайм (сверено с 10 матчами архива);
  242 совпадает с 74 во всех примерах — не расшифрован, не используется;
- dtsce — средняя результативность (AVG_GOALS, HOME_AWAY_GOALS) за сезон и последние матчи,
  по 5 лучших бомбардиров каждой команды.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.lineups import parse_lineups
from app.providers.flashscore.models import TeamLineup
from app.providers.flashscore.text_parser import to_float, to_int


def _event(data: dict[str, Any]) -> dict[str, Any]:
    return (data.get("data") or {}).get("findEventById") or {}


def parse_predicted_lineups(data: dict[str, Any]) -> list[TeamLineup]:
    """predictedLineup приводится к формату lineup и разбирается общим нормализатором; статус — predicted."""
    ev = _event(data)
    parts = []
    for p in ev.get("eventParticipants") or []:
        pl = dict(p.get("predictedLineup") or {})
        if not pl:
            continue
        pl["groups"] = [{**g, "groupType": "STARTERS" if g.get("groupType") == "PREDICTED_STARTERS" else g.get("groupType")}
                        for g in pl.get("groups") or []]
        parts.append({**p, "lineup": pl})
    out = parse_lineups({"data": {"findEventById": {**ev, "eventParticipants": parts}}})
    for lu in out:
        lu.status = "predicted"
    return out


def _stage_scores(ep: dict[str, Any]) -> dict[int, int | None]:
    out: dict[int, int | None] = {}
    for s in ep.get("stats") or []:
        vals = s.get("values") or []
        out[int(s.get("eventStageId") or 0)] = to_int(vals[0].get("value")) if vals else None
    return out


def parse_form_positions(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """→ {side: {position, stageId, last: [...]}}; place — официальное место команды у поставщика."""
    out: dict[str, dict[str, Any]] = {}
    for p in _event(data).get("eventParticipants") or []:
        side = ((p.get("type") or {}).get("side") or "").lower()
        table = p.get("table") or {}
        rows = table.get("rows") or []
        label = ((rows[0].get("values") or [{}])[0].get("label") if rows else None) or ""
        team = ((p.get("participants") or [{}])[0].get("participant")) or {}
        last = []
        for ev in team.get("lastEvents") or []:
            eps = {((e.get("type") or {}).get("side") or "").lower(): e for e in ev.get("eventParticipants") or []}
            h, a = eps.get("home") or {}, eps.get("away") or {}
            hs, as_ = _stage_scores(h), _stage_scores(a)
            last.append({"eventId": ev.get("id"), "startTs": ev.get("startTime"),
                         "result": (ev.get("parentParticipantWinner") or {}).get("winner"),
                         "home": h.get("name"), "away": a.get("name"),
                         "homeId": ((h.get("participants") or [{}])[0].get("participant") or {}).get("id"),
                         "awayId": ((a.get("participants") or [{}])[0].get("participant") or {}).get("id"),
                         "score": [hs.get(74), as_.get(74)], "firstHalf": [hs.get(12), as_.get(12)],
                         "secondHalf": [hs.get(13), as_.get(13)]})
        out[side] = {"teamId": team.get("id"), "position": to_int(label.rstrip(".")) if label else None,
                     "stageId": (table.get("tournamentStage") or {}).get("id"), "last": last}
    return out


def parse_top_scorers(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    root = (data.get("data") or {}).get("findEventTopScorersById") or {}
    labels = {t.get("id"): t.get("label") for t in root.get("aggregatedStatsTypes") or []}
    out: dict[str, dict[str, Any]] = {}
    for t in root.get("teams") or []:
        side = (((t.get("eventParticipant") or {}).get("type") or {}).get("side") or "").lower()
        season = {e.get("typeId"): {"label": labels.get(e.get("typeId")), "value": to_float(e.get("rawValue")),
                                    "text": e.get("value")} for e in t.get("aggregatedStatsEntries") or []}
        recent = {e.get("typeId"): {"label": labels.get(e.get("typeId")), "value": to_float(e.get("rawValue")),
                                    "text": e.get("value")} for e in t.get("pastMatchAggregatedStatsEntries") or []}
        scorers = [{"playerId": s.get("playerId"), "name": s.get("listName"), "goals": s.get("goals"), "slug": s.get("url")}
                   for s in t.get("topScorers") or []]
        out[side] = {"teamId": t.get("id"), "season": season, "recent": recent, "topScorers": scorers,
                     "recentMatches": len(t.get("pastMatches") or [])}
    return out
