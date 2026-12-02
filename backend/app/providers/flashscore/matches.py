"""Матчи Flashscore: списки (results/fixtures), сводка матча (df_sui), заголовок (dc).

Коды, проверенные по HAR (30.11.2026):
- список событий: AA — ID, AD — начало (unix), AB — общий статус, AC — детальная стадия, ER — тур,
  AE/AF — хозяева/гости, PX/PY — ID команд, JA/JB — ID участников события, WU/WV — slug,
  AG/AH — счёт, BC/BD — счёт ВТОРОГО тайма (исправлено 30.11.2026: сверено с dsof, где таймы указаны
  явно — у 10 из 10 матчей BC/BD = голы второго тайма; у Арсенал — Манчестер Сити оба тайма 1:1, поэтому
  ранее совпадение было принято за первый тайм). Первый тайм = AG−BC только для матчей без доп. времени;
- заголовок турнира в списке: ZA — «СТРАНА: Турнир», ZEE — шаблон турнира, ZB/ZY — страна,
  ZE — турнир (сезон), ZC — стадия;
- стадии AC — из `eventStageTranslations` страницы матча.
Неизвестные поля (AK, AJ, AS, AZ, ...) сохраняются в extra без интерпретации.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.models import Incident, MatchInfo, Score, TeamRef
from app.providers.flashscore.text_parser import Record, parse_feed, to_int, to_ts

# window.environment.eventStageTranslations (страница матча, HAR 30.11.2026)
STAGE_TEXT = {
    "1": "Не начался", "45": "Будет доигран позже", "42": "Ждем...", "2": "Live", "12": "1-й тайм",
    "13": "2-й тайм", "6": "Дополнительное время", "7": "Серия пенальти", "38": "Перерыв", "46": "Перерыв",
    "3": "Завершен", "10": "После дополнительного времени", "11": "После серии пенальти", "9": "Неявка",
    "43": "Задержка", "36": "Прерван", "4": "Перенесен", "5": "Отменен", "37": "Прерван", "54": "Тех. поражение",
}
PART_KEYS = ("BA", "BB", "BC", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "AT", "AU")
# Хоккей (window.environment.eventStageTranslations страницы матча, HAR 01.12.2026)
HOCKEY_STAGE_TEXT = {"14": "1-й период", "15": "2-й период", "16": "3-й период", "6": "Овертайм", "7": "Буллиты",
                     "10": "После овертайма", "11": "После буллитов"}
_LIVE = {"14", "15", "16", "2", "12", "13", "6", "7", "38", "46", "43", "42"}
_FINISHED = {"3", "10", "11", "9", "54"}
_POSTPONED = {"4", "45", "36", "37"}


def status_from_codes(ab: str | None, ac: str | None) -> str:
    code = ac or ab
    if code in _FINISHED:
        return "finished"
    if code == "5":
        return "cancelled"
    if code in _POSTPONED:
        return "postponed"
    if code in _LIVE:
        return "live"
    if ab == "3":
        return "finished"
    if ab == "2":
        return "live"
    return "upcoming"


_KNOWN_EVENT_KEYS = {"AA", "AD", "ADE", "AB", "CR", "AC", "CX", "ER", "AE", "AF", "PX", "PY", "JA", "JB", "WU", "WV",
                     "AG", "AH", "OA", "OB", "WM", "WN", "FH", "FK", *PART_KEYS}


def _score(d: dict[str, str], ac: str | None) -> Score:
    home, away = to_int(d.get("AG")), to_int(d.get("AH"))
    parts = {k: v for k in PART_KEYS if (v := to_int(d.get(k))) is not None}
    sh_home, sh_away = to_int(d.get("BC")), to_int(d.get("BD"))
    ht_home = ht_away = None
    if ac == "3" and None not in (home, away, sh_home, sh_away) and home >= sh_home and away >= sh_away:
        ht_home, ht_away = home - sh_home, away - sh_away  # только основное время (AC=3), без доп. времени
    return Score(home=home, away=away, ht_home=ht_home, ht_away=ht_away, sh_home=sh_home, sh_away=sh_away, parts=parts)


def event_from_record(rec: Record, header: dict[str, str] | None, category: str) -> MatchInfo:
    d = rec.first_dict()
    h = header or {}
    country, _, tour = (h.get("ZA") or "").partition(": ")
    ab, ac = d.get("AB"), d.get("AC")
    return MatchInfo(
        id=d["AA"], start_ts=to_ts(d.get("AD")), status=status_from_codes(ab, ac), status_code=ab, stage_code=ac,
        stage_text=STAGE_TEXT.get(ac or ""),
        home=TeamRef(d.get("PX"), _clean_name(d.get("AE") or d.get("FH")), d.get("WU"), d.get("OA"), d.get("WM"), d.get("JA")),
        away=TeamRef(d.get("PY"), _clean_name(d.get("AF") or d.get("FK")), d.get("WV"), d.get("OB"), d.get("WN"), d.get("JB")),
        score=_score(d, ac),
        round=d.get("ER"), tournament_name=tour or None, country_name=h.get("ZY") or (country.title() if country else None),
        country_id=h.get("ZB"), template_id=h.get("ZEE"), tournament_id=h.get("ZE"), stage_id=h.get("ZC"),
        category=category,
        extra={k: v for k, v in d.items() if k not in _KNOWN_EVENT_KEYS and v not in ("", None)},
    )


def _clean_name(name: str | None) -> str | None:
    """Flashscore помечает некоторые команды звёздочкой («*Реал Мадрид») — это служебная метка."""
    return name.lstrip("*").strip() if name else name


def parse_event_list(text: str, category: str) -> tuple[dict[str, str] | None, list[MatchInfo]]:
    """Фиды results/fixtures/summary-*: заголовок турнира (ZA...) + записи AA."""
    header: dict[str, str] | None = None
    events: list[MatchInfo] = []
    for rec in parse_feed(text):
        if rec.head == "ZA":
            header = rec.first_dict()
        elif rec.head == "AA":
            events.append(event_from_record(rec, header, category))
    return header, events


# --- сводка матча: df_sui -------------------------------------------------------------------

# Код участника инцидента (IE) → вид. Проверено по IK, комментариям и составу:
# 6 — игрок уходит с поля (подпись поставщика «Замена (выходит)»), 7 — выходит на замену
# (подпись «Замена (уходит)»): у Калафьори IE=6, у Хинкапи IE=7, а состав (usedSubstitutions)
# даёт playerOutId=Калафьори, playerId=Хинкапи.
IE_ROLES = {"1": "yellow_card", "3": "goal", "6": "sub_out", "7": "sub_in", "8": "assist", "47": "not_on_pitch"}
# Подписи IK, по которым определяется вид для кодов, которых не было в HAR.
IK_KINDS = {
    "Гол": "goal", "Голевой пас": "assist", "Желтая карточка": "yellow_card", "Красная карточка": "red_card",
    "Вторая желтая карточка": "second_yellow", "Автогол": "own_goal", "Пенальти": "penalty_goal",
    "Незабитый пенальти": "penalty_missed", "VAR": "var",
}
MATCH_INFO_KEYS = {"REF": "referee", "VEN": "venue", "TWN": "city", "ATT": "attendance", "CAP": "capacity",
                   "RCC": "referee_country"}


def _minute(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    t = text.replace("'", "").strip()
    base, _, add = t.partition("+")
    return to_int(base), to_int(add) if add else None


def parse_summary(text: str) -> tuple[list[Incident], dict[str, Any], list[dict[str, Any]]]:
    """→ инциденты, сведения о матче (судья, стадион, город, зрители), счёт по периодам."""
    incidents: list[Incident] = []
    info: dict[str, Any] = {}
    periods: list[dict[str, Any]] = []
    period: str | None = None
    for rec in parse_feed(text):
        if rec.head == "AC":
            d = rec.first_dict()
            period = d.get("AC")
            periods.append({"label": period, "home": to_int(d.get("IG")), "away": to_int(d.get("IH"))})
        elif rec.head == "III":
            d = rec.first_dict()
            minute, added = _minute(d.get("IB"))
            parts = []
            for g in rec.groups("IE"):
                code = g.get("IE")
                role = IE_ROLES.get(code or "") or IK_KINDS.get(g.get("IK") or "") or f"code_{code}"
                parts.append({"role": role, "code": code, "label": g.get("IK"), "playerId": g.get("IM"),
                              "name": g.get("IF"), "url": g.get("IU"), "comment": g.get("ICT") or None})
            roles = [p["role"] for p in parts]
            if "goal" in roles or "own_goal" in roles or "penalty_goal" in roles:
                kind = next(r for r in roles if r in ("own_goal", "penalty_goal", "goal"))
            elif "sub_in" in roles or "sub_out" in roles:
                kind = "substitution"
            elif roles:
                kind = roles[0]
            else:
                kind = "unknown"
            incidents.append(Incident(
                id=d.get("III"), side={"1": "home", "2": "away"}.get(d.get("IA") or ""), period=period,
                minute_text=d.get("IB"), minute=minute, added_time=to_int(d.get("ID")) if d.get("ID") else added,
                kind=kind, participants=parts, score_home=to_int(d.get("INX")), score_away=to_int(d.get("IOX")),
                reason=d.get("IL"), comment=next((p["comment"] for p in parts if p["comment"]), None),
                raw_codes=[p["code"] or "" for p in parts]))
        elif rec.head == "MIT":
            for k, v in zip(rec.all("MIT"), rec.all("MIV"), strict=False):
                key = MATCH_INFO_KEYS.get(k, f"info_{k}")
                info[key] = to_int(v.replace(" ", "").replace(" ", "")) if key in ("attendance", "capacity") else v
    return incidents, info, periods


def parse_detail_header(text: str) -> dict[str, Any]:
    """dc_1_<id>: DC — начало матча (совпадает с AD), DX — доступные вкладки (ST, LI, HH, OD, ...)."""
    recs = parse_feed(text)
    d = recs[0].first_dict() if recs else {}
    return {"startTs": to_ts(d.get("DC")), "tabs": [x for x in (d.get("DX") or "").split(",") if x],
            "raw": {k: v for k, v in d.items() if k not in ("DX",)}}


def parse_commentary(text: str) -> list[dict[str, Any]]:
    """df_lc: текстовая онлайн-трансляция. MC — иконка (soccer-ball, y-card, substitution, var, corner...)."""
    out = []
    for rec in parse_feed(text):
        if rec.head != "MB":
            continue
        d = rec.first_dict()
        out.append({"minute": d.get("MB"), "clock": d.get("MK"), "kind": d.get("MC") or None, "text": d.get("MD"),
                    "important": d.get("ME") == "1", "scoreHome": to_int(d.get("ML")), "scoreAway": to_int(d.get("MM"))})
    return out
