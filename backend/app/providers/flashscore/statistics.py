"""Командная статистика матча (`df_st_1_<матч>`, GraphQL `findEventById` со stats).

Формат (HAR 30.11.2026): SE — период («Матч», «1-й тайм», «2-й тайм»), SF — группа,
SD — ID показателя поставщика, SG — подпись, SH/SI — значения хозяев/гостей как текст
(«56%», «85% (395/467)», «1.95»). Ключи нормализации назначены по ID поставщика (SD); если
смысл ID не очевиден из подписи, ключ — `sd_<ID>` (например, SD 465 «Голы» в группе «Удары»
со значениями 1:0 при счёте 2:2 — назначение не подтверждено).
"""

from __future__ import annotations

import re
from typing import Any

from app.providers.flashscore.models import StatLine
from app.providers.flashscore.text_parser import parse_feed, to_float

PERIODS = {"Матч": "match", "1-й тайм": "1st_half", "2-й тайм": "2nd_half", "Match": "match",
           "1st Half": "1st_half", "2nd Half": "2nd_half"}

STAT_KEYS: dict[str, str] = {
    "432": "expected_goals", "499": "expected_goals_on_target", "501": "xgot_faced", "503": "expected_assists",
    "12": "ball_possession", "34": "shots_total", "13": "shots_on_target", "14": "shots_off_target",
    "158": "shots_blocked", "461": "shots_inside_box", "463": "shots_outside_box", "457": "hit_woodwork",
    "459": "big_chances", "16": "corners", "471": "touches_in_opposition_box", "521": "accurate_through_passes",
    "17": "offsides", "15": "free_kicks", "342": "passes", "517": "long_passes", "467": "passes_final_third",
    "433": "crosses", "18": "throw_ins", "21": "fouls", "475": "tackles", "513": "duels_won", "479": "clearances",
    "434": "interceptions", "507": "errors_leading_to_shot", "509": "errors_leading_to_goal", "19": "goalkeeper_saves",
    "511": "goals_prevented", "20": "goal_kicks", "23": "yellow_cards",
}  # только ID, встреченные в HAR; новые ID получают ключ sd_<ID>
XG_KEYS = {"expected_goals", "expected_goals_on_target", "xgot_faced", "expected_assists", "goals_prevented"}
_RATIO = re.compile(r"^\s*(-?[\d.,]+)\s*%?\s*\((\d+)\s*/\s*(\d+)\)\s*$")


def parse_value(text: str | None) -> tuple[float | None, int | None, int | None, str]:
    """→ значение, успешные, попытки, единица. Пустая строка/«-» → None (не 0)."""
    if text is None or text.strip() in ("", "-"):
        return None, None, None, "count"
    m = _RATIO.match(text)
    if m:
        return to_float(m.group(1)), int(m.group(2)), int(m.group(3)), "percent"
    t = text.strip()
    if t.endswith("%"):
        return to_float(t[:-1]), None, None, "percent"
    return to_float(t), None, None, "count"


def parse_team_stats(text: str) -> list[StatLine]:
    out: list[StatLine] = []
    period_label = "Матч"
    group: str | None = None
    for rec in parse_feed(text):
        if rec.head == "SE":
            period_label = rec.get("SE") or period_label
            group = None
        elif rec.head == "SF":
            group = rec.get("SF")
        elif rec.head == "SD":
            d = rec.first_dict()
            sd = d.get("SD")
            key = STAT_KEYS.get(sd or "", f"sd_{sd}")
            hv, hs, ha, unit = parse_value(d.get("SH"))
            av, as_, aa, unit2 = parse_value(d.get("SI"))
            if key in XG_KEYS:
                unit = "xg"
            out.append(StatLine(period=PERIODS.get(period_label, period_label), period_label=period_label, group=group,
                                provider_id=sd, key=key, label=d.get("SG") or key, home_text=d.get("SH"),
                                away_text=d.get("SI"), home_value=hv, away_value=av, unit=unit if unit != "count" else unit2,
                                home_success=hs, home_attempts=ha, away_success=as_, away_attempts=aa))
    return out


def unique_stats(lines: list[StatLine]) -> list[StatLine]:
    """Одна строка на (период, показатель): «Главное» дублирует показатели из тематических групп."""
    seen: set[tuple[str, str]] = set()
    out = []
    for line in lines:
        k = (line.period, line.key)
        if k in seen:
            continue
        seen.add(k)
        out.append(line)
    return out


def parse_graphql_summary_stats(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """findEventById.eventParticipants[].stats[].values[] → {side: {type: value}} (краткая сводка)."""
    out: dict[str, dict[str, Any]] = {}
    ev = (data.get("data") or {}).get("findEventById") or {}
    for p in ev.get("eventParticipants") or []:
        side = ((p.get("type") or {}).get("side") or "").lower()
        vals = {}
        for s in p.get("stats") or []:
            for v in s.get("values") or []:
                vals[v.get("type")] = {"label": v.get("name"), "text": v.get("label"), "value": to_float(v.get("value"))}
        if side:
            out[side] = vals
    return out
