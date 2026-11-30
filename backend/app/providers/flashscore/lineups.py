"""Составы Flashscore (GraphQL `findEventById` с lineup — хеш запроса dlie2; отсутствующие — dmpe2).

Проверено по HAR (30.11.2026, Арсенал — Манчестер Сити):
- groups[].groupType: STARTERS (11) / SUBSTITUTES; coaches — тренеры;
- formation.name «4-2-3-1», formation.lines[].rows[].playerIds — линии расстановки (row.sortKey 0 — вратарь);
- playerRoles[].title — «Вратарь», «Капитан»;
- teamName у игрока — сборная/гражданство (у отсутствующих Сака — «Англия», Субименди — «Испания»), а не клуб;
- usedSubstitutions — замены (playerId — вышел, playerOutId — ушёл);
- missingPlayers[].reason — причина отсутствия; unsureMissingPlayers — под вопросом.
Явного признака «предполагаемый состав» в ответе нет. Состав завершённого матча помечается как
подтверждённый поставщиком, но время публикации до матча им не доказывается.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.models import LineupPlayer, TeamLineup
from app.providers.flashscore.text_parser import to_float, to_int


def _event(data: dict[str, Any]) -> dict[str, Any]:
    return (data.get("data") or {}).get("findEventById") or {}


def parse_lineups(data: dict[str, Any], finished: bool | None = None) -> list[TeamLineup]:
    ev = _event(data)
    out: list[TeamLineup] = []
    for p in ev.get("eventParticipants") or []:
        side = ((p.get("type") or {}).get("side") or "").lower()
        lu = p.get("lineup") or {}
        if not lu:
            continue
        by_id = {pl["id"]: pl for pl in lu.get("players") or [] if pl.get("id")}
        group_of: dict[str, str] = {}
        for g in lu.get("groups") or []:
            kind = {"STARTERS": "starter", "SUBSTITUTES": "substitute"}.get(g.get("groupType") or "", (g.get("groupType") or "").lower())
            for pid in g.get("playerIds") or []:
                group_of[pid] = kind
        position: dict[str, tuple[int, int]] = {}
        for line in (lu.get("formation") or {}).get("lines") or []:
            for row in line.get("rows") or []:
                for i, pid in enumerate(row.get("playerIds") or []):
                    position[pid] = (to_int(str(row.get("sortKey"))) or 0, i)
        subs_in: dict[str, str] = {}
        subs_out: dict[str, str] = {}
        used = []
        for s in lu.get("usedSubstitutions") or []:
            used.append({"in": s.get("playerId"), "out": s.get("playerOutId"), "minute": s.get("minute")})
            if s.get("playerId"):
                subs_in[s["playerId"]] = s.get("minute")
            if s.get("playerOutId"):
                subs_out[s["playerOutId"]] = s.get("minute")
        players: list[LineupPlayer] = []
        for pid, pl in by_id.items():
            titles = [r.get("title") for r in pl.get("playerRoles") or [] if r.get("title")]
            fl = position.get(pid)
            players.append(LineupPlayer(
                id=pid, name=pl.get("fieldName"), list_name=pl.get("listName"), number=to_int(pl.get("number")),
                group=group_of.get(pid, "unknown"), role_titles=titles, is_captain="Капитан" in titles,
                is_goalkeeper="Вратарь" in titles, formation_line=fl[0] if fl else None,
                formation_order=fl[1] if fl else None,
                rating=to_float((pl.get("rating") or {}).get("value")) if pl.get("rating") else None,
                average_rating=pl.get("averageRating"), age=pl.get("age"), height=pl.get("height"),
                market_value=pl.get("marketValue"), nationality=pl.get("teamName"),
                slug=(pl.get("participant") or {}).get("url"), sub_in_minute=subs_in.get(pid), sub_out_minute=subs_out.get(pid)))
        for c in (lu.get("coaches") or {}).get("players") or []:
            players.append(LineupPlayer(id=c.get("id"), name=c.get("name"), list_name=c.get("listName"), number=None,
                                        group="coach", nationality=c.get("teamName"),
                                        slug=(c.get("participant") or {}).get("url")))
        agg = lu.get("aggregatedStats") or {}
        has_starters = any(p.group == "starter" for p in players)
        out.append(TeamLineup(
            side=side, event_participant_id=p.get("id"), team_name=p.get("name"),
            formation=(lu.get("formation") or {}).get("name"), players=players, used_substitutions=used,
            aggregated={k: agg.get(k) for k in ("avgRating", "avgHeight", "sumMarketValue", "avgAge")},
            average_rating=to_float(p.get("averageRating")),
            status="confirmed" if has_starters else "unknown"))
    return out


def parse_missing_players(data: dict[str, Any]) -> dict[str, list[LineupPlayer]]:
    """dmpe2: отсутствующие (missingPlayers) и под вопросом (unsureMissingPlayers) с причиной."""
    out: dict[str, list[LineupPlayer]] = {}
    for p in _event(data).get("eventParticipants") or []:
        side = ((p.get("type") or {}).get("side") or "").lower()
        lu = p.get("lineup") or {}
        items = []
        for key, group in (("missingPlayers", "missing"), ("unsureMissingPlayers", "unsure")):
            for m in lu.get(key) or []:
                pl = m.get("player") or {}
                items.append(LineupPlayer(id=pl.get("participantId"), name=pl.get("name"), list_name=pl.get("listName"),
                                          number=None, group=group, reason=m.get("reason"), nationality=pl.get("teamName"),
                                          slug=(pl.get("participant") or {}).get("url")))
        out[side] = items
    return out


def lineup_incidents(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Инциденты игроков из состава (минуты, причины карточек) — для сверки с df_sui."""
    out: dict[str, list[dict[str, Any]]] = {}
    for p in _event(data).get("eventParticipants") or []:
        for pl in (p.get("lineup") or {}).get("players") or []:
            for inc in pl.get("incidents") or []:
                i = inc.get("incident") or {}
                out.setdefault(pl.get("id"), []).append({"id": i.get("id"), "minute": i.get("minute"),
                                                         "reasons": i.get("reasons") or [], "hidden": i.get("isHidden")})
    return out
