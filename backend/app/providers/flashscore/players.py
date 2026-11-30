"""Игроки и индивидуальная статистика (GraphQL `findEventPMSById`: хеши epmsse — справочник, epmsd — значения).

Проверено по HAR (30.11.2026): 40 игроков × 104 показателя = 4160 записей; 92 показателя описаны
в справочнике (label/группа/формат), 13 встречаются только в значениях — для них подпись None.
Поставщик отдаёт 0 и для показателей, неприменимых к игроку (сэйвы у полевого игрока), и для
не вышедших на поле запасных; такие игроки помечаются `played=False` (MATCH_MINUTES_PLAYED = 0)
и не участвуют в агрегатах.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.models import PlayerProfile, PlayerStat
from app.providers.flashscore.text_parser import to_float, to_int

_FORMAT_UNIT = {"PERCENTAGE": "percent", "COUNT_TWO_DECIMAL_PLACES": "decimal", "COUNT": "count"}


def _pms(data: dict[str, Any]) -> dict[str, Any]:
    return (data.get("data") or {}).get("findEventPMSById") or {}


def stat_catalog(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Справочник показателей: id → подпись, описание, формат, группа."""
    stats = _pms(data).get("stats") or {}
    groups: dict[str, str] = {}
    for g in stats.get("typeGroups") or []:
        for t in g.get("types") or []:
            groups.setdefault(t.get("id"), g.get("label"))
    out = {}
    for t in stats.get("types") or []:
        out[t["id"]] = {"label": t.get("label") or None, "description": t.get("description") or None,
                        "unit": _FORMAT_UNIT.get(t.get("displayValueFormat") or "", "count"),
                        "group": groups.get(t["id"]), "sentiment": t.get("sentiment")}
    return out


def parse_player_profiles(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[PlayerProfile]]:
    pms = _pms(data)
    teams = [{"id": t.get("id"), "name": t.get("name"), "side": (t.get("side") or "").lower(),
              "short": (t.get("participant") or {}).get("threeCharName")} for t in pms.get("teams") or []]
    players = []
    for p in pms.get("players") or []:
        part = p.get("participant") or {}
        pos = p.get("position") or {}
        players.append(PlayerProfile(
            id=part.get("id"), name=part.get("name"), short_name=part.get("shortDisplayName"), slug=part.get("url"),
            team_id=p.get("teamId"), country_id=(part.get("country") or {}).get("id"), position=pos.get("name"),
            is_goalkeeper=pos.get("isGoalkeeper"), in_base_lineup=p.get("inBaseLineup")))
    return teams, players


def parse_player_stats(values: dict[str, Any], catalog: dict[str, dict[str, Any]]) -> list[PlayerStat]:
    out = []
    for e in ((_pms(values).get("stats") or {}).get("entries")) or []:
        meta = catalog.get(e.get("typeId")) or {}
        raw = e.get("rawValue")
        unit = meta.get("unit") or ("percent" if (e.get("value") or "").endswith("%") else "count")
        val = to_float(raw)
        if val is not None and unit == "percent" and val <= 1.0 and (e.get("value") or "").endswith("%"):
            val = round(val * 100, 2)  # rawValue доли (0.8125) → проценты, как в подписи «81.25%»
        out.append(PlayerStat(player_id=e.get("playerId"), type_id=e.get("typeId"), label=meta.get("label"),
                              group=meta.get("group"), value_text=e.get("value"), value=val, unit=unit))
    return out


def parse_ratings(values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["participantId"]: {"rating": to_float(r.get("value")), "best": bool(r.get("isBestRating"))}
            for r in _pms(values).get("ratings") or [] if r.get("participantId")}


def minutes_played(stats: list[PlayerStat]) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for s in stats:
        if s.type_id == "MATCH_MINUTES_PLAYED":
            out[s.player_id] = to_int(s.value_text)
    return out
