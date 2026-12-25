"""«Учёт» в «Истории»: сколько экспрессов бота прошло и сколько ожидалось по рынку, итог при одинаковой ставке,
польза ручных замен событий и запасные варианты отбора (payload.shadow — только администраторам).

Считается на лету по версиям отчётов и «Истории», ничего не записывает. Ожидание — произведение вероятностей рынка
на момент выбора (leg.market; нет — 0,95/кэф). Экспрессы, снятые целиком (удалённые отчёты), не входят."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExpressReport, ExpressReportVersion, HistoryExpress, Match
from app.services.lifecycle import express_result, leg_result

REPLACED = "Замена события"  # change_reason версии (replace_leg)
REBUILT = "Пересборка"  # начало change_reason версии (build --replace)
MIN_DECIDED = 20  # меньше — выводов не делаем
DECIDED = ("won", "lost")
VARIANTS = {
    "both55": "Оба события от 55%",
    "supportFirst": "Сначала мнения экспертов",
    "statsWarnOnly": "Без фильтра статистики",
    "footballEqual": "Футбол наравне со всеми",
    "allOutcomes": "Все исходы матча, а не один",
    "vetoNews": "Убирать при серьёзных новостях (утром)",
    "vetoPrematch": "Убирать при сомнениях (за 30 минут)",
}


CAN_SKIP = ("vetoNews", "vetoPrematch")  # пустой вариант — экспресса не было бы


def _prob(leg: dict[str, Any]) -> float:
    market = leg.get("market")  # у события отчёта — оценка рынка; у события запасного варианта — название рынка
    if isinstance(market, dict) and market.get("probabilityPct"):
        return float(market["probabilityPct"]) / 100
    if leg.get("marketProbability"):
        return float(leg["marketProbability"])
    return min(0.95 / float(leg["odds"]), 0.99)


def _entry(legs: list[dict[str, Any]], statuses: list[str], total: float | None = None) -> dict[str, Any]:
    """Итог одного экспресса. Возвращённые события не участвуют ни в ожидании, ни в кэфе."""
    status = express_result(statuses)
    live = [leg for leg, s in zip(legs, statuses) if s not in ("refund", "cancelled")]
    odds = math.prod(float(leg["odds"]) for leg in live)
    if total is not None and len(live) == len(legs):
        odds = float(total)
    return {"status": status, "expected": math.prod(_prob(leg) for leg in live) if live else 0.0,
            "odds": round(odds, 2), "profit": odds - 1 if status == "won" else -1.0 if status == "lost" else 0.0}


def _summary(items: list[tuple[str, float, float]]) -> dict[str, Any]:
    """items: (статус, ожидаемая вероятность, итог при ставке 1) — в счёт идут только решённые."""
    done = [i for i in items if i[0] in DECIDED]
    won, expected = sum(i[0] == "won" for i in done), sum(i[1] for i in done)
    spread = math.sqrt(sum(i[1] * (1 - i[1]) for i in done))
    if len(done) < MIN_DECIDED:
        verdict = "few"
    elif abs(won - expected) < 2 * spread:
        verdict = "normal"
    else:
        verdict = "better" if won > expected else "worse"
    return {"decided": len(done), "won": won, "expected": round(expected, 1),
            "profit": round(sum(i[2] for i in done), 2), "verdict": verdict,
            "pending": sum(i[0] == "pending" for i in items)}


def bot_version_index(reasons: list[str | None]) -> tuple[int, bool]:
    """(номер версии, как её выбрал бот; заменял ли потом событие человек). Пересборка — новый выбор бота."""
    start = max((i for i, r in enumerate(reasons) if (r or "").startswith(REBUILT)), default=0)
    first = next((i for i in range(start + 1, len(reasons)) if reasons[i] == REPLACED), None)
    return (first - 1, True) if first is not None else (len(reasons) - 1, False)


def _settle(db: Session, legs: list[dict[str, Any]]) -> list[str]:
    out = []
    for leg in legs:
        match = db.get(Match, leg["matchId"])
        out.append(leg_result(match, leg, db)[0] if match is not None else "pending")
    return out


def _short(legs: list[dict[str, Any]], statuses: list[str], skip: set[tuple]) -> list[dict[str, Any]]:
    """События, которых нет в другом варианте экспресса."""
    return [{"participantA": leg["participantA"], "participantB": leg["participantB"], "outcomeText": leg["outcomeText"],
             "odds": leg["odds"], "status": s} for leg, s in zip(legs, statuses) if _key(leg) not in skip]


def _key(leg: dict[str, Any]) -> tuple:
    sel = leg.get("selection") or leg
    line = sel.get("line")
    return (leg["matchId"], sel["market"], sel["period"], sel["side"], None if line is None else float(line))


def _collect(db: Session, admin: bool) -> list[dict[str, Any]]:
    reports = list(db.scalars(select(ExpressReport).where(ExpressReport.id.like("exp-%"), ExpressReport.is_demo.is_(False))
                              .order_by(ExpressReport.date, ExpressReport.id)))
    # payload версии — десятки килобайт, а версий у отчёта до 20: сначала только причины, затем нужные payload
    meta: dict[str, list[tuple[int, str | None]]] = {}
    for vid, rid, reason in db.execute(select(ExpressReportVersion.id, ExpressReportVersion.report_id,
                                              ExpressReportVersion.change_reason).order_by(ExpressReportVersion.version)):
        meta.setdefault(rid, []).append((vid, reason))
    rows = []
    for report in reports:
        versions, hist = meta.get(report.id), db.get(HistoryExpress, f"hx-{report.id}")
        if not versions or hist is None:
            continue
        reasons = [r for _, r in versions]
        idx, replaced = bot_version_index(reasons)
        last = db.get(ExpressReportVersion, versions[-1][0]).payload
        by_match = {leg.get("matchId"): leg["status"] for leg in hist.payload.get("legs") or []}
        statuses = [by_match.get(leg["matchId"], "pending") for leg in last["legs"]]
        row: dict[str, Any] = {"date": report.date, "title": report.title, "replacement": None, "shadow": None,
                               "final": _entry(last["legs"], statuses, last.get("totalOdds")),
                               "events": [(s, _prob(leg), 0.0) for leg, s in zip(last["legs"], statuses)]}
        if replaced:
            bot = db.get(ExpressReportVersion, versions[idx][0]).payload
            keys, bot_keys = {_key(x) for x in last["legs"]}, {_key(x) for x in bot["legs"]}
            if keys != bot_keys:  # событие вернули обратно — замены по сути нет
                bot_st = _settle(db, bot["legs"])
                row["replacement"] = {"bot": _entry(bot["legs"], bot_st, bot.get("totalOdds")),
                                      "removed": _short(bot["legs"], bot_st, keys),
                                      "added": _short(last["legs"], statuses, bot_keys)}
        if admin:
            variants: dict[str, tuple] = {}  # вариант → (выбор бота, его события, вариант или None — пропуск, события)
            start = max((i for i, r in enumerate(reasons) if (r or "").startswith(REBUILT)), default=0)
            built = db.get(ExpressReportVersion, versions[start][0]).payload  # варианты посчитаны на ценах сборки
            shadow = {k: v for k, v in (built.get("shadow") or {}).items() if k in VARIANTS and (v or k in CAN_SKIP)}

            def outcome(legs: list[dict[str, Any]]) -> dict[str, Any]:
                return _entry(legs, _settle(db, [{**x, "status": "", "selection": x} for x in legs]))

            if shadow:
                own = _entry(built["legs"], _settle(db, built["legs"]), built.get("totalOdds"))
                own_keys = {_key(x) for x in built["legs"]}
                for k, v in shadow.items():
                    variants[k] = (own, own_keys, outcome(v) if v else None, {_key(x) for x in v})
            if pre := last.get("prematchShadow"):  # решение за 30 минут: сравнивается с составом на тот момент
                variants["vetoPrematch"] = (outcome(pre["base"]), {_key(x) for x in pre["base"]},
                                            outcome(pre["variant"]) if pre["variant"] else None,
                                            {_key(x) for x in pre["variant"]})
            row["shadow"] = variants or None
        rows.append(row)
    return rows


def _triple(e: dict[str, Any]) -> tuple[str, float, float]:
    return e["status"], e["expected"], e["profit"]


def _variants(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Каждый вариант сравнивается с выбором бота только на тех же сборках, где решены оба.
    Пропуск экспресса (вариант убрал бы событие, а замены нет) — итог 0, в «прошло из» не входит."""
    out = []
    for key, label in VARIANTS.items():
        pairs = [r["shadow"][key] for r in rows if r["shadow"] and key in r["shadow"]]
        pairs = [p for p in pairs if p[0]["status"] in DECIDED and (p[2] is None or p[2]["status"] in DECIDED)]
        if pairs:
            out.append({"id": key, "label": label, "different": sum(p[1] != p[3] for p in pairs),
                        "skipped": sum(p[2] is None for p in pairs),
                        "variant": _summary([_triple(p[2]) for p in pairs if p[2] is not None]),
                        "bot": _summary([_triple(p[0]) for p in pairs])})
    return out


def _period(pid: str, rows: list[dict[str, Any]], admin: bool) -> dict[str, Any]:
    changed = [r for r in rows if r["replacement"]]
    both = [r for r in changed if r["final"]["status"] in DECIDED and r["replacement"]["bot"]["status"] in DECIDED]
    return {
        "id": pid,
        "expresses": _summary([_triple(r["final"]) for r in rows]),
        "events": _summary([e for r in rows for e in r["events"]]),
        "replacements": {
            "bot": _summary([_triple(r["replacement"]["bot"]) for r in both]),
            "final": _summary([_triple(r["final"]) for r in both]),
            "items": [{"date": r["date"], "title": r["title"], "removed": r["replacement"]["removed"],
                       "added": r["replacement"]["added"], "botStatus": r["replacement"]["bot"]["status"],
                       "botOdds": r["replacement"]["bot"]["odds"], "finalStatus": r["final"]["status"],
                       "finalOdds": r["final"]["odds"]} for r in reversed(changed)],
        },
        "variants": _variants(rows) if admin else None,
    }


def track_record(db: Session, settings: Settings, admin: bool) -> dict[str, Any]:
    rows, since = _collect(db, admin), settings.express_rules_since
    return {"rulesSince": since, "periods": [
        _period("current", [r for r in rows if r["date"] >= since], admin),
        _period("before", [r for r in rows if r["date"] < since], admin),
        _period("all", rows, admin)]}
