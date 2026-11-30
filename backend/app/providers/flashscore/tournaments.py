"""Турниры и сезоны Flashscore (GraphQL `getTournamentSeasons` — хеш lph).

Проверено по HAR (30.11.2026, АПЛ): requested — текущий сезон 2026/2027 (tournamentId SY30SsKF,
шаблон dYlOSQOD, стадия CfoA8Dmm «Главный турнир», stageStartEstimated/stageEndEstimated — unix),
other — 114 прошлых сезонов с победителями. Наличие сезона в архиве не означает, что его матчи
доступны: для прошлых сезонов в HAR есть только ID, годы, стадии и победитель.
"""

from __future__ import annotations

from typing import Any


def _stages(block: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    if not block:
        return out
    items = []
    if block.get("requested"):
        items.append(block["requested"])
    items += block.get("other") or []
    for st in items:
        if not isinstance(st, dict):
            continue
        ts = st.get("tournamentStage") or {}
        names = st.get("leagueNames") or {}
        out.append({"id": st.get("id"), "typeId": st.get("tournamentStageTypeId"), "name": names.get("stage"),
                    "group": names.get("stageGroup"), "start": ts.get("stageStartEstimated"),
                    "end": ts.get("stageEndEstimated"), "isFinal": ts.get("isFinal"),
                    "tabs": ts.get("tournamentStageTabIds") or []})
    return out


def _season(s: dict[str, Any], current: bool) -> dict[str, Any]:
    stages = _stages(s.get("tournamentStages"))
    starts = [x["start"] for x in stages if x.get("start")]
    ends = [x["end"] for x in stages if x.get("end")]
    start, end = s.get("start"), s.get("end")
    return {
        "tournamentId": s.get("tournamentId"), "templateId": s.get("tournamentTemplateId"),
        "topLeagueKey": s.get("topLeagueKey"),
        "name": f"{start}/{end}" if end and end != start else (start or None),
        "startYear": start, "endYear": end, "isCurrent": bool(s.get("isCurrent")) or current,
        "winners": [{"id": w.get("id"), "name": w.get("name"), "slug": w.get("url")} for w in s.get("winners") or [] if isinstance(w, dict)],
        "stages": stages, "startTs": min(starts) if starts else None, "endTs": max(ends) if ends else None,
    }


def parse_seasons(data: dict[str, Any]) -> dict[str, Any]:
    root = (data.get("data") or {}).get("getTournamentSeasons") or {}
    req = root.get("requested") or {}
    names = ((req.get("tournamentStages") or {}).get("requested") or {}).get("leagueNames") or {}
    current = _season(req, True) if req else None
    return {
        "templateId": req.get("tournamentTemplateId"), "country": names.get("country"), "name": names.get("tournament"),
        "current": current, "seasons": ([current] if current else []) + [_season(s, False) for s in root.get("other") or [] if isinstance(s, dict)],
    }


def parse_list_header(header: dict[str, str] | None) -> dict[str, Any] | None:
    """Заголовок турнира из фидов results/fixtures (ZA/ZEE/ZB/ZY/ZE/ZC/ZL)."""
    if not header:
        return None
    _, _, name = (header.get("ZA") or "").partition(": ")
    return {"templateId": header.get("ZEE"), "tournamentId": header.get("ZE"), "stageId": header.get("ZC"),
            "countryId": header.get("ZB"), "country": header.get("ZY"), "name": name or None, "path": header.get("ZL")}
