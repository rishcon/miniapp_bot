"""Проверка кандидата экспресса перед сборкой: ИИ-поиск в интернете + правила по нашим данным.

Порядок: рынок (market-v1) предлагает кандидата → проверка может его СНЯТЬ, но не может добавить свой
исход. Решение:
  • снять, если есть свежий (≤ 72 ч) фактор «против» исхода с важностью high (травма, дисквалификация,
    состав, ротация, тренер; не слух) — давно известное рынок уже учёл и только показывается;
  • снять, если факторов «против» с весом medium два и больше (факт без даты — не выше medium);
  • сильный ветер (≥ 12 м/с) при «тотал больше» на открытом воздухе — high;
  • иначе оставить. Найденное «за» и нейтральное только показывается.
Без ключа OpenAI или при исчерпанном суточном лимите работают только правила (status=partial).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, PickCheck, utcnow

logger = logging.getLogger("sportiq.pick_check")

WIND_HIGH_MS = 12.0
RAIN_PROB_MEDIUM = 80
REST_SHORT_DAYS = 3.0
REST_FRESH_DAYS = 4.0
TEAM_RU = {"home": "хозяева", "away": "гости", "both": "обе команды"}
KIND_RU = {"injury": "травма", "suspension": "дисквалификация", "lineup": "состав", "rotation": "ротация",
           "coach": "тренер", "conflict": "конфликт", "travel": "дорога", "context": "контекст", "other": "другое"}


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def selection_key(market: str, period: str, side: str, line: Any) -> str:
    return f"{market}:{period}:{side}:{'' if line is None else line}"


def _picked_team(market: str, side: str) -> str | None:
    if market in ("win", "handicap") and side in ("home", "away"):
        return side
    if market == "individual_total":
        return side.split("_")[0]
    return None


_GOALIE = re.compile(r"вратар|голкипер", re.I)
_ATTACK = re.compile(r"напад|форвард|вингер|бомбардир|атак|снайпер|центрфорвард|лучш\w* игрок|лидер|звезд", re.I)
_DEFENCE = re.compile(r"(?<!полу)защитн|центрбек|либеро", re.I)


def player_status(f: dict[str, Any]) -> str | None:
    status = f.get("status")
    if status in (None, "n/a") and f.get("kind") in ("injury", "suspension"):
        status = "out"
    return status if status in ("out", "doubtful", "available") else None


def scoring_effect(f: dict[str, Any], sport: str | None) -> tuple[str, str] | None:
    """Что факт об игроке значит для счёта: (команда, «scores_less» | «concedes_more» | «scores_more» |
    «concedes_less»). Нападающий (в баскетболе — любой игрок) выбыл — его команда забьёт меньше; вратарь или
    защитник выбыл — пропустит больше; вернулся — наоборот. Роль не ясна — None (ставки на тотал это не касается)."""
    status, team = player_status(f), f.get("team")
    if not status or team not in ("home", "away") or not f.get("player"):
        return None
    raw = f.get("player_role") or f.get("playerRole")
    role = raw if isinstance(raw, str) else ""
    out = status != "available"
    if sport == "basketball":  # в баскетболе «защитник» — тоже набирающий очки игрок
        return team, "scores_less" if out else "scores_more"
    if _GOALIE.search(role) or _DEFENCE.search(role):
        return team, "concedes_more" if out else "concedes_less"
    if _ATTACK.search(role):
        return team, "scores_less" if out else "scores_more"
    return None


def _goals_up(effect: str) -> bool:
    return effect in ("concedes_more", "scores_more")


def orient(findings: list[dict[str, Any]], market: str, side: str, sport: str | None = None) -> int:
    """«За/против» у фактов об игроках — по правилу, а не по ИИ (ИИ путал стороны: потеря соперника шла «против»,
    возвращение игрока своей команды — тоже «против»).
    • победа/фора: не сыграет / под вопросом — минус его команде, вернулся — плюс;
    • тотал, «обе забьют», индивидуальный тотал: по роли игрока (scoring_effect) — больше или меньше голов;
      если роль не ясна, факт не считается ни «за», ни «против» (neutral).
    Исходная оценка ИИ — в impact_ai. Возвращает число исправлений."""
    fixed = 0
    for f in findings:
        if f.get("kind") == "context":
            continue
        impact = None
        if market in ("win", "handicap") and side in ("home", "away"):
            status = player_status(f)
            if f.get("team") not in ("home", "away") or not f.get("player") or not status:
                continue
            impact = "for" if (f["team"] == side) == (status == "available") else "against"
        elif market in ("total", "btts", "individual_total") and sport in ("football", "hockey", "basketball"):
            if not f.get("player") or not player_status(f) or f.get("team") not in ("home", "away"):
                continue
            eff = scoring_effect(f, sport)
            if eff is None:
                impact = "neutral"
            else:
                team, effect = eff
                if market == "total" and side in ("over", "under"):
                    impact = "for" if _goals_up(effect) == (side == "over") else "against"
                elif market == "btts" and side in ("yes", "no"):
                    # «обе забьют»: меньше голов у кого-то одного — против «да»; больше — за «да»
                    impact = "for" if _goals_up(effect) == (side == "yes") else "against"
                elif market == "individual_total" and "_" in side:
                    picked, direction = side.split("_", 1)
                    # голы выбранной команды: её атака (scores_*) или оборона соперника (concedes_*)
                    if effect.startswith("scores") and team != picked or effect.startswith("concedes") and team == picked:
                        impact = "neutral"
                    else:
                        impact = "for" if _goals_up(effect) == (direction == "over") else "against"
        if impact and f.get("impact") != impact:
            f.setdefault("impact_ai", f.get("impact"))
            f["impact"] = impact
            fixed += 1
    return fixed


STATUS_TEXT = {"out": "не сыграет", "doubtful": "под вопросом", "available": "вернулся, может сыграть"}
REASON_TEXT = {"injury": "травма", "suspension": "дисквалификация"}
UNIT_TEXT = {"football": "голов", "hockey": "шайб", "basketball": "очков"}


def player_line(f: dict[str, Any], names: dict[str, str | None], market: str | None, side: str | None,
                sport: str | None) -> str | None:
    """Строка об игроке из полей факта, а не пересказ ИИ: видно команду, её роль в ставке и что это значит.
    «Каролина (команда ставки): Андрей Свечников (нападающий) — под вопросом (травма)»,
    «Монреаль: Иван Демидов (нападающий) — под вопросом (травма) → меньше шайб». Без игрока/статуса — None."""
    status, team = player_status(f), f.get("team")
    if not f.get("player") or not status:
        return None
    role = _role(f.get("player_role") or f.get("playerRole"))
    reason = REASON_TEXT.get(f.get("kind") or "") if status != "available" else None
    who = names.get(team) if team in ("home", "away") else None
    head = ""
    if who:
        tag = ""
        if market in ("win", "handicap") and side in ("home", "away"):
            tag = " (команда ставки)" if team == side else " (соперник)"
        elif market == "individual_total" and side and "_" in side:
            tag = " (команда ставки)" if team == side.split("_")[0] else " (соперник)"
        head = f"{who}{tag}: "
    text = f"{head}{f['player']}{f' ({role})' if role else ''} — {STATUS_TEXT[status]}{f' ({reason})' if reason else ''}"
    if market in ("total", "btts", "individual_total"):
        eff = scoring_effect(f, sport)
        if eff:
            text += f" → {'больше' if _goals_up(eff[1]) else 'меньше'} {UNIT_TEXT.get(sport or '', 'голов')}"
    return text


# --- правила по нашим данным ------------------------------------------------------------------


def rule_flags(db: Session, match: Match, market: str, side: str) -> list[dict[str, Any]]:
    p = match.payload or {}
    flags: list[dict[str, Any]] = []
    weather = p.get("weather") or {}
    if weather.get("applicable") and market == "total":
        wind = weather.get("windSpeedMs")
        rain = weather.get("precipitationPct")
        if wind is not None and wind >= WIND_HIGH_MS:
            flags.append({"code": "wind", "impact": "against" if side == "over" else "for", "severity": "high",
                          "text": f"Сильный ветер на время матча: {wind:g} м/с — обычно меньше голов.",
                          "source": weather.get("source") or "Open-Meteo"})
        if rain is not None and rain >= RAIN_PROB_MEDIUM:
            flags.append({"code": "rain", "impact": "against" if side == "over" else "for", "severity": "medium",
                          "text": f"Вероятность осадков на время матча {rain}% — тяжёлое поле.",
                          "source": weather.get("source") or "Open-Meteo"})
    team = _picked_team(market, side)
    if match.sport == "football" and team:
        rest = _rest_days(db, match)
        mine, other = rest.get(team), rest.get("away" if team == "home" else "home")
        if mine is not None and other is not None and mine < REST_SHORT_DAYS and other >= REST_FRESH_DAYS:
            flags.append({"code": "rest", "impact": "against", "severity": "medium",
                          "text": f"Выбранная команда отдыхала {mine:g} дн., соперник — {other:g} дн.",
                          "source": "Расчёт SPORTIQ по матчам Flashscore (все турниры)"})
    return flags


def _rest_days(db: Session, match: Match) -> dict[str, float | None]:
    from app.services import flashscore_sync as fs
    from app.services.football_metrics import team_metrics

    home, away = fs.match_teams(db, match)
    fm = fs.linked_fm(db, match)
    out: dict[str, float | None] = {}
    for side, team in (("home", home), ("away", away)):
        if team is None:
            out[side] = None
            continue
        m = team_metrics(db, team.id, _utc(match.start_time), exclude_external=fm.external_id if fm else None)
        out[side] = m.get("restDays")
    return out


def known_facts(match: Match) -> list[str]:
    """Что уже известно из нашего источника (отсутствующие у Flashscore) — подсказка для поиска."""
    p = match.payload or {}
    inj = p.get("injuries") or {}
    out = []
    for key, team in (("sideA", p.get("participantA")), ("sideB", p.get("participantB"))):
        names = [x.get("name") for x in inj.get(key) or [] if x.get("name")]
        if names:
            out.append(f"{team}: отсутствуют/под вопросом — {', '.join(names[:8])}")
    lineups = p.get("lineups") or {}
    if lineups.get("confirmed"):
        out.append("Официальные составы уже опубликованы.")
    return out


def _norm(word: str) -> str:
    w = word.lower().replace("ё", "е").replace("й", "и").replace("щ", "ш").replace("ч", "ш")
    return "".join(ch for ch in w if ch.isalpha() and ch not in "ьъ")


def _surnames(name: str) -> set[str]:
    """Слова имени от 3 букв (без инициалов): «Ренч Д.» → {ренш}, «Девин Ренш» → {девин, ренш}."""
    return {n for part in name.replace(",", " ").split() if len(n := _norm(part)) >= 3}


def mark_known(findings: list[dict[str, Any]], match: Match) -> int:
    """Потери, которые уже есть в списке отсутствующих (Flashscore), известны рынку заранее — ИИ часто ставит им
    дату свежей статьи, и они выглядели свежими. Такие факты помечаются known (показываются, решение не меняют).
    Игрок, найденный только в списке соперника, переносится к сопернику (ИИ путал команды).
    Факт о нескольких игроках известен, если известна хотя бы половина. Возвращает число помеченных."""
    p = match.payload or {}
    inj = p.get("injuries") or {}
    sides = {"home": [_surnames(x.get("name") or "") for x in inj.get("sideA") or []],
             "away": [_surnames(x.get("name") or "") for x in inj.get("sideB") or []]}
    if not any(sides.values()):
        return 0
    marked = 0
    for f in findings:
        status = f.get("status")
        if not f.get("player") or status == "available" or f.get("kind") not in ("injury", "suspension", "lineup", "rotation"):
            continue
        players = [n for n in (f["player"] or "").replace(" и ", ",").split(",") if n.strip()]
        hits = {"home": 0, "away": 0}
        for name in players:
            last = _norm(name.split()[-1]) if name.split() else ""  # фамилия — последнее слово у ИИ
            words = {last} if len(last) >= 3 else set()
            for side, lst in sides.items():
                if words and any(words & known for known in lst):
                    hits[side] += 1
        team = f.get("team")
        if team in hits and not hits[team] and hits["away" if team == "home" else "home"]:
            f.setdefault("team_ai", team)
            f["team"] = team = "away" if team == "home" else "home"
        found = hits.get(team, 0) if team in hits else max(hits.values())
        if players and found * 2 >= len(players) and not f.get("known"):
            f["known"] = True
            f["stale"] = True
            marked += 1
    return marked


# --- решение ----------------------------------------------------------------------------------


FRESH_HOURS = 72  # новость старше — скорее всего уже учтена в коэффициентах
STRONG_KINDS = {"injury", "suspension", "lineup", "rotation", "coach"}


def weight(f: dict[str, Any], now: datetime) -> str | None:
    """Сколько весит факт ИИ «против» для решения: high | medium | None (не учитывается).
    Давно известное (старше 72 ч) рынок уже учёл — только показывается. Слухи не учитываются.
    «Другое» не бывает важным; факт без даты публикации — не выше medium (свежесть не доказана)."""
    if f["impact"] not in ("against", "for") or f["certainty"] == "speculation" or f["severity"] == "low":
        return None
    if f.get("known"):  # уже в списке отсутствующих до статьи — рынок учёл
        return None
    published = f.get("first_reported") or f.get("published")  # свежесть — по первому сообщению, не по дате сводки
    if published:
        try:
            day = datetime.fromisoformat(published[:10]).replace(tzinfo=timezone.utc)
        except ValueError:
            day = None
        if day is not None and now - day > timedelta(hours=FRESH_HOURS + 24):  # дата без времени — +1 сутки запаса
            return None
        if day is None:
            return "medium"
    else:
        return "medium"
    if f["kind"] not in STRONG_KINDS:
        return None  # «другое» (прошлые счета, статистика, общие слова) — рынок уже учёл; только показывается
    if f.get("status") == "doubtful":  # «под вопросом» — не «не сыграет»
        return "medium"
    return f["severity"]


def is_stale(f: dict[str, Any], now: datetime) -> bool:
    """Давно известно (по первому сообщению) — показывается как старое. Контекст и «другое» на решение не влияют,
    но устаревшими из-за вида не считаются."""
    if f.get("known"):
        return True
    published = f.get("first_reported") or f.get("published")
    if f["impact"] not in ("against", "for") or f["certainty"] == "speculation" or f["severity"] == "low" or not published:
        return False
    try:
        day = datetime.fromisoformat(published[:10]).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return now - day > timedelta(hours=FRESH_HOURS + 24)


def decide(findings: list[dict[str, Any]], flags: list[dict[str, Any]], now: datetime | None = None) -> tuple[str, list[str]]:
    now = now or utcnow()
    weighted = [(f, weight(f, now)) for f in findings if f["impact"] == "against"]
    weighted += [(f, f["severity"]) for f in flags if f["impact"] == "against" and f["severity"] != "low"]
    # Свежие потери соперника того же веса уравновешивают фактор «против»: снимаем только явный перекос
    balance = {"high": 0, "medium": 0}
    for f in findings:
        w = weight(f, now) if f["impact"] == "for" else None
        if w in balance:
            balance[w] += 1
    high = [f for f, w in weighted if w == "high"]
    medium = [f for f, w in weighted if w == "medium"]
    while high and balance["high"]:
        medium.append(high.pop())
        balance["high"] -= 1
    del medium[:balance["medium"]]

    def text(f: dict[str, Any]) -> str:
        if "statement" in f:
            role = f", {_role(f.get('player_role'))}" if _role(f.get("player_role")) else ""
            who = f" ({f['player']}{role})" if f.get("player") else ""
            return f"{TEAM_RU.get(f['team'], '')}: {KIND_RU.get(f['kind'], f['kind'])}{who} — {f['statement']}"
        return f["text"]

    if high:
        return "veto", [text(f) for f in high]
    # Два средних фактора снимают событие, только если среди них есть не «под вопросом» (игрок точно не сыграет,
    # правило по погоде или отдыху) — одни сомнения в составе событие не снимают
    if len(medium) >= 2 and any(f.get("status") != "doubtful" for f in medium):
        return "veto", [text(f) for f in medium]
    return "keep", [text(f) for f in medium]


# --- проверка кандидата -----------------------------------------------------------------------


def check_candidate(db: Session, settings: Settings, match: Match, quote: Any, outcome: str, *,
                    use_ai: bool = True, client: Any = None, now: datetime | None = None, fresh: bool = False) -> PickCheck:
    """Проверка с кешем: тот же исход того же матча за последние ai_precheck_ttl_hours не перепроверяется
    (fresh=True — повторная проверка перед матчем: всегда новый поиск)."""
    from app.ai.explainer import calls_today

    now = now or utcnow()
    key = selection_key(quote.market, quote.period, quote.side, quote.line)
    cached = db.scalar(select(PickCheck).where(PickCheck.match_id == match.id, PickCheck.selection_key == key,
                                               PickCheck.created_at >= now - timedelta(hours=settings.ai_precheck_ttl_hours),
                                               PickCheck.status == "ok")
                       .order_by(PickCheck.id.desc()).limit(1))
    if cached is not None and not fresh:
        # Факты те же, но правила решения могли измениться — пересчитываем без нового запроса к ИИ
        for f in cached.findings:
            f["stale"] = is_stale(f, now)
        fixed = mark_known(cached.findings, match)
        fixed += orient(cached.findings, quote.market, quote.side, match.sport)
        verdict, reasons = decide(cached.findings, cached.flags, now)
        if fixed or (verdict, reasons) != (cached.verdict, cached.reasons):
            cached.verdict, cached.reasons = verdict, reasons
            cached.findings = [dict(f) for f in cached.findings]
            db.commit()
        return cached
    flags = rule_flags(db, match, quote.market, quote.side)
    ai: dict[str, Any] | None = None
    problems: list[str] = []
    if not use_ai:
        problems.append("ИИ-проверка не выполнялась: исчерпан лимит проверок на сборку")
    elif not (settings.ai_key or client):
        problems.append("ИИ-проверка не выполнялась: нет ключа OpenAI")
    elif calls_today(db) >= settings.ai_daily_call_limit:
        problems.append(f"ИИ-проверка не выполнялась: суточный лимит {settings.ai_daily_call_limit} вызовов исчерпан")
    else:
        from app.ai.precheck import research

        p = match.payload
        ai = research(settings, {"home": p["participantA"], "away": p["participantB"], "sport": match.sport,
                                 "tournament": p.get("tournament"), "startTimeIso": _iso(match.start_time),
                                 "outcome": outcome, "known": known_facts(match)}, client=client)
        problems += ai["problems"]
    findings = ai["findings"] if ai and ai["status"] == "ok" else []
    for f in findings:
        f["stale"] = is_stale(f, now)  # давно известно — показывается, на решение не влияет
    mark_known(findings, match)
    orient(findings, quote.market, quote.side, match.sport)
    verdict, reasons = decide(findings, flags, now)
    row = PickCheck(match_id=match.id, selection_key=key, status="ok" if ai and ai["status"] == "ok" else "partial",
                    verdict=verdict, reasons=reasons, findings=findings, dropped=(ai or {}).get("dropped") or [],
                    flags=flags, sources=((ai or {}).get("sources") or [])[:40], model=(ai or {}).get("model"),
                    problems=problems + ([f"Итог ИИ: {ai['summary']}"] if ai and ai.get("summary") else []),
                    input_tokens=(ai or {}).get("inputTokens"), output_tokens=(ai or {}).get("outputTokens"),
                    created_at=now)
    db.add(row)
    db.commit()
    logger.info("Проверка %s %s: %s (%s фактов ИИ, %s правил) %s", match.id, key, verdict, len(findings), len(flags),
                "; ".join(problems)[:200])
    return row


def _role(value: Any) -> str | None:
    v = (value or "").strip() if isinstance(value, str) else ""
    return v if v and v.lower() not in ("null", "none", "n/a", "нет", "неизвестно") else None


def leg_precheck(row: PickCheck) -> dict[str, Any]:
    """Блок проверки для события экспресса и карточки матча (то, что видит пользователь)."""
    summary = next((x.removeprefix("Итог ИИ: ") for x in row.problems if x.startswith("Итог ИИ: ")), None)
    notes = [x for x in row.problems if not x.startswith("Итог ИИ: ")]
    return {
        "verdict": row.verdict,
        "aiUsed": row.status == "ok",
        "checkedAt": _iso(row.created_at),
        "summary": summary,
        "reasons": row.reasons,
        "notes": notes,
        "findings": [{"team": f["team"], "kind": f["kind"], "player": f.get("player"), "playerRole": _role(f.get("player_role")),
                      "status": f.get("status"),
                      "statement": f["statement"],
                      "impact": f["impact"], "impactReason": f.get("impact_reason"), "severity": f["severity"],
                      "certainty": f["certainty"], "url": f["source_url"], "sourceName": f["source_name"],
                      "published": f.get("published"), "firstReported": f.get("first_reported"),
                      "stale": bool(f.get("stale")), "known": bool(f.get("known"))} for f in row.findings],
        "flags": row.flags,
        "droppedCount": len(row.dropped or []),
        "sourcesOpened": len(row.sources or []),
    }
