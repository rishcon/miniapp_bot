"""Коэффициенты Flashscore (GraphQL `findOddsByEventId` — хеш oce; `findPrematchOddsForBookmaker` — ope2).

Проверено по HAR (30.11.2026, Арсенал — Манчестер Сити 2:2, 1-й тайм 1:1):
- букмекеры: 1xBet.kz (471), Fonbet.kz (547), Oinabet (1291); Winline.ru (454) — только регион RU, заморожен;
- `opening` — начальный коэффициент, `value` — последний на момент сохранения. Это две точки,
  а не история движения;
- HOME_DRAW_AWAY / DOUBLE_CHANCE: eventParticipantId хозяев/гостей, без участника — ничья (1X2)
  или «12» (двойной шанс: при 2:2 «12» LOST, «1X» и «X2» WON);
- ASIAN_HANDICAP: линия с позиции участника, на которого ставка — все 66 котировок согласуются с
  итогом 2:2 (в отличие от API-Sports, где линия указана с позиции хозяев);
- OVER_UNDER: selection OVER/UNDER, линия — handicap.value; HALF_FULL_TIME: winner «1/X»;
  BOTH_TEAMS_TO_SCORE: bothTeamsToScore; ODD_OR_EVEN: selection ODD/EVEN.
Денежных объёмов ставок в ответах нет.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.models import OddsQuote
from app.providers.flashscore.text_parser import to_float

KNOWN_BOOKMAKERS = {471: "1xBet.kz", 547: "Fonbet.kz", 1291: "Oinabet", 454: "Winline.ru"}


def _selection(market: str, item: dict[str, Any], sides: dict[str, str]) -> str:
    part = sides.get(item.get("eventParticipantId") or "")
    if market == "HOME_DRAW_AWAY":
        return part or "draw"
    if market == "DOUBLE_CHANCE":
        return {"home": "home_or_draw", "away": "draw_or_away"}.get(part or "", "home_or_away")
    if market == "ASIAN_HANDICAP" or market == "EUROPEAN_HANDICAP" or market == "DRAW_NO_BET":
        return part or "unknown"
    if item.get("selection"):
        return str(item["selection"]).lower()
    if item.get("winner"):
        return "htft_" + str(item["winner"])
    if item.get("bothTeamsToScore") is not None:
        return "yes" if item["bothTeamsToScore"] else "no"
    if item.get("score"):
        return "score_" + str(item["score"])
    return part or "unknown"


def participant_sides(event_data: dict[str, Any] | None) -> dict[str, str]:
    """eventParticipants[].id → home/away (из любого ответа findEventById)."""
    ev = ((event_data or {}).get("data") or {}).get("findEventById") or {}
    return {p["id"]: (p.get("type") or {}).get("side", "").lower() for p in ev.get("eventParticipants") or [] if p.get("id")}


def parse_odds(data: dict[str, Any], sides: dict[str, str]) -> list[OddsQuote]:
    root = (data.get("data") or {}).get("findOddsByEventId") or {}
    names = {b["bookmaker"]["id"]: b["bookmaker"].get("name") for b in (root.get("settings") or {}).get("bookmakers") or []
             if b.get("bookmaker")}
    out: list[OddsQuote] = []
    for group in root.get("odds") or []:
        bid = group.get("bookmakerId")
        market, scope = group.get("bettingType") or "UNKNOWN", group.get("bettingScope") or "UNKNOWN"
        for item in group.get("odds") or []:
            hc = item.get("handicap") or {}
            out.append(OddsQuote(
                bookmaker_id=bid, bookmaker=names.get(bid) or KNOWN_BOOKMAKERS.get(bid), market=market, scope=scope,
                selection=_selection(market, item, sides), line=to_float(hc.get("value")),
                opening=to_float(item.get("opening")), latest=to_float(item.get("value")), active=item.get("active"),
                result=item.get("result"),
                extra={k: item[k] for k in ("position", "score") if item.get(k) is not None}))
    return out


def parse_bookmaker_prematch(data: dict[str, Any], sides: dict[str, str]) -> list[OddsQuote]:
    """ope2: 1X2 одного букмекера с направлением последнего изменения (change.type/previous)."""
    root = (data.get("data") or {}).get("findPrematchOddsForBookmaker") or {}
    out = []
    for sel in ("home", "draw", "away"):
        item = root.get(sel)
        if not item:
            continue
        ch = item.get("change") or {}
        out.append(OddsQuote(
            bookmaker_id=root.get("bookmakerId"), bookmaker=KNOWN_BOOKMAKERS.get(root.get("bookmakerId")),
            market=root.get("type") or "HOME_DRAW_AWAY", scope="FULL_TIME", selection=sel, line=None,
            opening=to_float(item.get("opening")), latest=to_float(item.get("value")), active=item.get("active"),
            result=item.get("result"), change=ch.get("type"), previous=to_float(ch.get("previous"))))
    return out
