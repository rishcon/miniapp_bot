"""Коэффициенты API-Sports: разбор рынков в нормализованные котировки.

ID рынков сверены с ответами /odds от 29.11.2026 (бесплатный тариф).
На бесплатном тарифе запросы odds по лиге/сезону для текущего сезона закрыты
(«Free plans do not have access to this season»), работают только запросы
по конкретному матчу: /odds?fixture= (футбол) и /odds?game= (остальные).

selectable=False — рынок сохраняется, но в экспрессы не берётся, пока не
подтверждены правила расчёта (например, учитывается ли овертайм).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.providers.api_sports import _parse_time

# kind: как разбирать подписи значений
#   1x2 / moneyline: Home | Draw | Away
#   total: "Over 2.5" | "Under 2.5"
#   handicap: "Home -1.5" | "Away +1.5"
#   team_total_home / team_total_away: "Over 1.5" | "Under 1.5"


@dataclass(frozen=True)
class MarketDef:
    market: str  # win | handicap | total | individual_total
    period: str  # regular_time | match
    kind: str
    selectable: bool = True


MARKETS: dict[str, dict[str, MarketDef]] = {
    "football": {
        "1": MarketDef("win", "regular_time", "1x2"),
        "4": MarketDef("handicap", "regular_time", "handicap"),
        "5": MarketDef("total", "regular_time", "total"),
        "16": MarketDef("individual_total", "regular_time", "team_total_home"),
        "17": MarketDef("individual_total", "regular_time", "team_total_away"),
    },
    "hockey": {
        "1": MarketDef("win", "regular_time", "1x2"),
        "2": MarketDef("win", "match", "moneyline"),
        "52": MarketDef("total", "regular_time", "total"),
        "53": MarketDef("handicap", "regular_time", "handicap"),
        # Учитывается ли овертайм в индивидуальных тоталах — не подтверждено
        "10": MarketDef("individual_total", "match", "team_total_home", selectable=False),
        "11": MarketDef("individual_total", "match", "team_total_away", selectable=False),
    },
    "basketball": {
        "2": MarketDef("win", "match", "moneyline"),
        "3": MarketDef("handicap", "match", "handicap"),
        "4": MarketDef("total", "match", "total"),
    },
    "volleyball": {
        "1": MarketDef("win", "match", "moneyline"),
        "13": MarketDef("handicap", "match_sets", "handicap"),
        "8": MarketDef("total", "match_points", "total"),
        "5": MarketDef("individual_total", "match_points", "team_total_home"),
        "6": MarketDef("individual_total", "match_points", "team_total_away"),
    },
}

PERIOD_LABELS = {
    "regular_time": "Основное время",
    "match": "Матч (включая овертайм)",
    "match_sets": "Матч (по партиям)",
    "match_points": "Матч (по очкам)",
    "first_half": "1-й тайм",
    "second_half": "2-й тайм",
    "first_period": "1-й период",
    "match_games": "Матч (по геймам)",
    "first_quarter": "1-я четверть",
}

_NUM = re.compile(r"([+-]?\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class NormalizedOdd:
    bookmaker: str
    provider_bet_id: str
    provider_label: str
    market: str
    period: str
    side: str
    line: Decimal | None
    value: Decimal
    selectable: bool
    source_updated_at: datetime | None


def _line(label: str) -> Decimal | None:
    match = _NUM.search(label)
    if not match:
        return None
    try:
        return Decimal(match.group(1))
    except InvalidOperation:
        return None


def parse_value(kind: str, label: str) -> tuple[str, Decimal | None] | None:
    """Подпись значения → (сторона, линия). None — подпись не распознана."""
    text = label.strip()
    low = text.lower()
    if kind in ("1x2", "moneyline"):
        side = {"home": "home", "draw": "draw", "away": "away"}.get(low)
        if side is None or (kind == "moneyline" and side == "draw"):
            return None
        return side, None
    if kind in ("total", "team_total_home", "team_total_away"):
        if low.startswith("over"):
            direction = "over"
        elif low.startswith("under"):
            direction = "under"
        else:
            return None
        line = _line(text)
        if line is None:
            return None
        prefix = {"total": "", "team_total_home": "home_", "team_total_away": "away_"}[kind]
        return f"{prefix}{direction}", line
    if kind == "handicap":
        # У API-Sports линия в подписи всегда указана с позиции хозяев:
        # «Home -1.25» и «Away -1.25» — пара одного рынка, и «Away -1.25» означает
        # фору гостей +1.25 (проверено по суммам 1/коэф. у всех букмекеров).
        # Возвращаем фактическую фору выбранной стороны.
        if low.startswith("home"):
            side, sign = "home", 1
        elif low.startswith("away"):
            side, sign = "away", -1
        else:
            return None
        line = _line(text[4:])
        if line is None:
            return None
        return side, (line * sign) + 0  # + 0 убирает «-0»
    return None


def normalize_odds(item: dict[str, Any], sport: str) -> list[NormalizedOdd]:
    """Один элемент response /odds → котировки известных рынков всех букмекеров."""
    defs = MARKETS.get(sport, {})
    updated_raw = item.get("update")
    updated = _parse_time(updated_raw, None) if updated_raw else None
    result: list[NormalizedOdd] = []
    for bookmaker in item.get("bookmakers") or []:
        name = (bookmaker.get("name") or "").strip()
        if not name:
            continue
        for bet in bookmaker.get("bets") or []:
            definition = defs.get(str(bet.get("id")))
            if definition is None:
                continue
            for raw in bet.get("values") or []:
                label = str(raw.get("value", ""))
                parsed = parse_value(definition.kind, label)
                if parsed is None:
                    continue
                try:
                    value = Decimal(str(raw.get("odd")))
                except InvalidOperation:
                    continue
                if value <= 1:
                    continue
                side, line = parsed
                result.append(
                    NormalizedOdd(
                        bookmaker=name, provider_bet_id=str(bet["id"]), provider_label=label,
                        market=definition.market, period=definition.period, side=side, line=line,
                        value=value, selectable=definition.selectable, source_updated_at=updated,
                    )
                )
    return result


def canonical_bookmaker(name: str) -> str:
    """Одинаковые букмекеры называются по-разному в разных API: «Marathon Bet», «Marathonbet», «Marathon»."""
    low = re.sub(r"[^a-z0-9]", "", name.lower())
    aliases = {"marathonbet": "Marathonbet", "marathon": "Marathonbet", "pncl": "Pinnacle", "pinnacle": "Pinnacle",
               "sbo": "SBO", "1xbet": "1xBet", "williamhill": "William Hill", "bet365": "Bet365", "betano": "Betano",
               "betfair": "Betfair", "betvictor": "BetVictor", "fonbet": "Fonbet"}
    return aliases.get(low, name.strip())
