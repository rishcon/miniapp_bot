"""GraphQL-ответы Flashscore (`*.ds.lsapp.eu/pq_graphql`, `global.ds.lsapp.eu/odds/pq_graphql`).

Запросы — сохранённые («persisted») по параметру `_hash`; категории определяются по хешу и,
для устойчивости к его смене, по корневому полю `data`.
"""

from __future__ import annotations

import json
from typing import Any

# _hash → категория (по HAR 30.11.2026)
HASH_CATEGORIES = {
    "lph": "seasons", "dsos2": "event_stats_summary", "dco": "detail_config", "dmpe2": "missing_players",
    "dlie2": "lineups", "epmsse": "player_stats_meta", "epmsd": "player_stats_values", "mmte": "momentum_meta",
    "mmts": "momentum", "oce": "odds", "pobtm": "odds_menu", "ope2": "odds_bookmaker", "dlt": "translations",
    "lwto": "league_winner_odds", "lwo": "league_winner_odds", "nl": "news_layout",
    "dplie": "predicted_lineups", "dsof": "form_positions", "dtsce": "top_scorers",
}
ROOT_CATEGORIES = {
    "getTournamentSeasons": "seasons", "findOddsByEventId": "odds", "findPrematchOddsForBookmaker": "odds_bookmaker",
    "findStaticMatchMomentumByMatchId": "momentum_meta", "findMatchMomentumStatsByMatchId": "momentum",
    "getPrematchOddsBettingTypeMenu": "odds_menu", "getDetailConfig": "detail_config",
    "findEventTopScorersById": "top_scorers",
}


def load_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def categorize(hash_value: str | None, data: dict[str, Any]) -> str:
    if hash_value in HASH_CATEGORIES:
        return HASH_CATEGORIES[hash_value]
    root = data.get("data") or {}
    for key, cat in ROOT_CATEGORIES.items():
        if key in root:
            return cat
    if "findEventPMSById" in root:
        pms = root["findEventPMSById"] or {}
        return "player_stats_values" if (pms.get("stats") or {}).get("entries") else "player_stats_meta"
    if "findEventById" in root:
        ev = root["findEventById"] or {}
        parts = ev.get("eventParticipants") or [{}]
        lu = (parts[0] or {}).get("lineup") or {}
        if (parts[0] or {}).get("predictedLineup") is not None:
            return "predicted_lineups"
        if (parts[0] or {}).get("table") is not None:
            return "form_positions"
        if lu.get("players") is not None:
            return "lineups"
        if "missingPlayers" in lu:
            return "missing_players"
        if (parts[0] or {}).get("stats") is not None:
            return "event_stats_summary"
    return "unknown"


def has_errors(data: dict[str, Any]) -> bool:
    return bool(data.get("errors"))


def parse_momentum(data: dict[str, Any]) -> dict[str, Any]:
    """findMatchMomentumStatsByMatchId: momentumValue по минутам (знак — преимущество хозяев/гостей,
    по данным поставщика; шкала не документирована) и голевые события."""
    root = (data.get("data") or {}).get("findMatchMomentumStatsByMatchId") or {}
    entries = []
    for e in (root.get("momentum") or {}).get("entries") or []:
        tf = e.get("timeFrame") or {}
        entries.append({"stage": tf.get("eventStage"), "minute": tf.get("elapsedMinute"), "second": tf.get("elapsedSecond"),
                        "display": tf.get("displayTime"), "added": tf.get("addedTime"), "value": e.get("momentumValue")})
    events = []
    for e in (root.get("matchEvents") or {}).get("entries") or []:
        tf = e.get("timeFrame") or {}
        events.append({"id": e.get("id"), "type": (e.get("type") or {}).get("type"), "playerId": e.get("playerId"),
                       "teamId": e.get("teamId"), "minute": tf.get("elapsedMinute"), "display": tf.get("displayTime")})
    return {"entries": entries, "events": events}
