"""Замена одного события экспресса по решению пользователя («⋯» → «Заменить»).

Остальные события остаются, вместо выбранного берётся самый вероятный по рынку допустимый исход другого матча
того же игрового дня, с которым экспресс целиком есть хотя бы у одной конторы и её общий кэф не ниже порога
экспресса (бот — порог сборки, свой — его «от …»). Правила отбора — те же, что при сборке (диапазон кэфа,
число контор, слабые сегменты, честная цена; у бота — и проверка статистикой). Заменённые матчи запоминаются
и повторно не предлагаются. Результат — новая версия отчёта (прежние сохраняются)."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Competition, ExpressReport, Match, utcnow
from app.services.express import (
    _iso,
    _utc,
    Candidate,
    best_candidate,
    book_key,
    express_payload,
    initial_stages,
    leg_payload,
    outcome_text,
    save_version,
    stats_filter,
    total_odds,
    value_ok,
)
from app.services.odds import latest_quotes

MIN_LEAD = timedelta(minutes=45)  # новый матч — не раньше чем через 45 мин (успеть поставить и проверить)
REFRESH_TRIES = 3  # сколько лучших замен перепроверить свежими кэфами


class ReplaceError(ValueError):
    pass


def _start(leg: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(leg["startTimeIso"].replace("Z", "+00:00"))


def _min_total(payload: dict[str, Any], settings: Settings) -> float:
    own = ((payload.get("custom") or {}).get("params") or {}).get("minTotal")
    if own:
        return float(own)
    return float(payload.get("buildMinTotal") or max(settings.express_min_total_odds, settings.express_build_min_total_odds))


def _rules(payload: dict[str, Any], settings: Settings) -> tuple[Settings, tuple[str, ...] | None, bool]:
    """Настройки отбора экспресса: для своего — его диапазон кэфа и типы исходов; для бота — правила бота."""
    params = (payload.get("custom") or {}).get("params")
    if params:
        from app.services.custom_express import CustomParams, _settings_for

        p = CustomParams(date=params["date"], sports=params.get("sports") or [], min_total=float(params["minTotal"]),
                         markets=tuple(params.get("markets") or ("win", "total", "handicap")),
                         risk=params.get("risk") or "balance")
        return _settings_for(settings, p), p.markets, False
    return settings, None, True


def _book_offer(leg: dict[str, Any], book: str) -> dict[str, Any] | None:
    return next((e for e in leg.get("oddsCompare") or [] if book_key(e["bookmaker"]) == book), None)


def _best_book(fixed: list[dict[str, Any]], c: Candidate, settings: Settings, min_total: float) -> tuple[str, Decimal] | None:
    """Контора с наибольшим общим кэфом, у которой есть все оставшиеся события и новый исход."""
    best = None
    for bm in settings.odds_bookmakers:
        book = book_key(bm)
        q = c.offer(bm)
        offers = [_book_offer(leg, book) for leg in fixed]
        if q is None or any(o is None for o in offers) or not value_ok(c, q, settings):
            continue
        if not settings.express_leg_min_odds <= float(q.value) <= settings.express_leg_max_odds:
            continue
        total = total_odds([Decimal(str(o["odds"])) for o in offers] + [q.value])
        if total >= Decimal(str(min_total)) and (best is None or total > best[1]):
            best = (book, total)
    return best


def _pool(db: Session, report: ExpressReport, payload: dict[str, Any], rules: Settings, markets: tuple[str, ...] | None,
          use_stats: bool, exclude: set[str], now: datetime) -> list[Candidate]:
    sports = ((payload.get("custom") or {}).get("params") or {}).get("sports")
    q = select(Match).where(Match.date == report.date, Match.is_demo.is_(False), Match.status == "upcoming")
    if sports:
        q = q.where(Match.sport.in_(sports))
    out = []
    for m in db.scalars(q):
        if m.id in exclude or _utc(m.start_time) < now + MIN_LEAD:
            continue
        quotes = [x for x in latest_quotes(db, m.id) if markets is None or x.market in markets]
        c = best_candidate(m, quotes, rules)
        if c is not None:
            out.append(c)
    if use_stats:
        stats_filter(out, rules)
    return sorted(out, key=lambda c: (c.probability, c.expected_value), reverse=True)


def _context(db: Session, settings: Settings, report_id: str, match_id: str, now: datetime) -> dict[str, Any]:
    report = db.get(ExpressReport, report_id)
    if report is None or report.is_demo or not report.versions:
        raise ReplaceError("Экспресс не найден.")
    payload = copy.deepcopy(report.versions[-1].payload)
    legs = payload["legs"]
    idx = next((i for i, leg in enumerate(legs) if leg["matchId"] == match_id), None)
    if idx is None:
        raise ReplaceError("Этого события нет в экспрессе.")
    if any(_start(leg) <= now for leg in legs):
        raise ReplaceError("Матч из экспресса уже начался — заменить событие нельзя.")
    rules, markets, use_stats = _rules(payload, settings)
    replaced = list(payload.get("replacedMatchIds") or [])
    exclude = {leg["matchId"] for leg in legs} | set(replaced)
    if use_stats:  # у бота матчи не повторяются между экспрессами дня
        for r in db.scalars(select(ExpressReport).where(ExpressReport.date == report.date, ExpressReport.id != report.id)):
            if r.versions and not r.id.startswith("my-"):
                exclude |= {leg["matchId"] for leg in r.versions[-1].payload["legs"]}
    return {"report": report, "payload": payload, "old": legs[idx],
            "fixed": [leg for i, leg in enumerate(legs) if i != idx], "rules": rules, "markets": markets,
            "use_stats": use_stats, "min_total": _min_total(payload, settings), "replaced": replaced, "exclude": exclude}


def option_key(c: Candidate) -> str:
    """Исход кандидата: матч, рынок, период, сторона, линия — чтобы заменить именно выбранный вариант."""
    q = c.quote
    return f"{c.match.id}|{q.market}|{q.period}|{q.side}|{'' if q.line is None else float(q.line)}"


def alternatives(db: Session, settings: Settings, report_id: str, match_id: str, now: datetime | None = None,
                 limit: int = 8) -> dict[str, Any]:
    """Варианты замены по сохранённым кэфам (без запросов): самые вероятные допустимые исходы других матчей дня."""
    now = now or utcnow()
    ctx = _context(db, settings, report_id, match_id, now)
    out = []
    for c in _pool(db, ctx["report"], ctx["payload"], ctx["rules"], ctx["markets"], ctx["use_stats"], ctx["exclude"], now):
        b = _best_book(ctx["fixed"], c, ctx["rules"], ctx["min_total"])
        if b is None:
            continue
        q = c.offer(b[0]) or c.quote
        comp = db.get(Competition, c.match.competition_id)
        p = c.match.payload
        out.append({
            "key": option_key(c), "matchId": c.match.id, "sport": c.match.sport,
            "country": comp.country if comp else None, "tournament": comp.name if comp else None,
            "participantA": p["participantA"], "participantB": p["participantB"],
            "startTimeIso": _iso(_utc(c.match.start_time)),
            "outcomeText": outcome_text(q.market, q.period, q.side, q.line, p["participantA"], p["participantB"], c.match.sport),
            "odds": float(q.value), "bookmaker": q.bookmaker, "probabilityPct": round(c.view.median * 100, 1),
            "total": float(b[1]),
        })
        if len(out) >= limit:
            break
    return {"minTotal": ctx["min_total"], "options": out}


def replace_leg(db: Session, settings: Settings, report_id: str, match_id: str, now: datetime | None = None,
                option: str | None = None) -> ExpressReport:
    """option — ключ варианта из alternatives(); нет — самый вероятный допустимый вариант."""
    now = now or utcnow()
    ctx = _context(db, settings, report_id, match_id, now)
    report, payload, old, fixed = ctx["report"], ctx["payload"], ctx["old"], ctx["fixed"]
    rules, markets, use_stats, min_total = ctx["rules"], ctx["markets"], ctx["use_stats"], ctx["min_total"]
    replaced, exclude = ctx["replaced"], ctx["exclude"]
    target = option.split("|", 1)[0] if option else None

    from app.services.match_refresh import refresh_odds

    chosen: tuple[Candidate, str] | None = None
    tried: set[str] = set()
    for _ in range(1 if target else REFRESH_TRIES):
        pool = [c for c in _pool(db, report, payload, rules, markets, use_stats, exclude, now)
                if c.match.id not in tried and (target is None or c.match.id == target)]
        found = next(((c, b) for c in pool if (b := _best_book(fixed, c, rules, min_total))), None)
        if found is None:
            break
        c = found[0]
        tried.add(c.match.id)
        try:  # перед заменой — свежие кэфы этого матча (не чаще раза в минуту на матч)
            refresh_odds(db, settings, c.match, now)
            db.expire_all()
        except Exception:  # noqa: BLE001 — без обновления сравниваем по сохранённым кэфам
            pass
        fresh = [x for x in _pool(db, report, payload, rules, markets, use_stats, exclude, now) if x.match.id == c.match.id]
        if fresh and (option is None or option_key(fresh[0]) == option) and (b := _best_book(fixed, fresh[0], rules, min_total)):
            chosen = (fresh[0], b[0])
            break
    if chosen is None and option:
        raise ReplaceError("Кэфы изменились — этот вариант больше не подходит. Откройте список заново.")
    if chosen is None:
        raise ReplaceError(f"Не нашлось замены: с остальными событиями ни одна контора не даёт общий кэф от {min_total:.2f}.")

    c, book = chosen
    q = next(x for x in c.compare if book_key(x.bookmaker) == book)
    c = replace(c, quote=q)
    comp = db.get(Competition, c.match.competition_id)
    new_leg = leg_payload(c, comp, "preliminary", at=now)
    report = db.get(ExpressReport, report_id)
    latest = report.versions[-1]
    for leg in fixed:  # всё экспресс — у одной конторы
        o = _book_offer(leg, book)
        if o and leg.get("status") != "cancelled":
            leg["odds"] = float(o["odds"])
            leg["oddsQuote"] = {**leg["oddsQuote"], "bookmaker": o["bookmaker"], "fetchedAt": o.get("fetchedAt")}
            if leg.get("selection"):
                leg["selection"] = {**leg["selection"], "bookmaker": o["bookmaker"]}
    legs = sorted(fixed + [new_leg], key=_start)
    from app.services import rationale

    rationale.attach(db, legs)
    stages = [s for s in payload["verificationStages"] if not str(s.get("id", "")).startswith("st-recheck-")]
    stages += [s for s in initial_stages(legs, now, settings.recheck_minutes) if s["id"].startswith("st-recheck-")]
    total = float(total_odds([Decimal(str(leg["odds"])) for leg in legs if leg.get("status") != "cancelled"]))
    history = payload["changeHistory"] + [{
        "id": f"{report.id}-v{latest.version + 1}", "changedAt": _iso(now), "title": "Замена события",
        "reason": "Заменено по вашему решению.",
        "previousValue": f"{old['participantA']} — {old['participantB']}: {old['outcomeText']} · {old['odds']:.2f}",
        "newValue": f"{new_leg['participantA']} — {new_leg['participantB']}: {new_leg['outcomeText']} · "
                    f"{new_leg['odds']:.2f}; общий кэф {total:.2f} у {book}",
    }]
    from app.services.lifecycle import CARRY_KEYS, _total_odds_warning

    new_payload = express_payload(report.id, report.title, report.date, legs, now, stages, history,
                                  extra_limitations=_total_odds_warning(legs, settings, payload))
    for key in CARRY_KEYS:
        if key in payload and key not in new_payload and key != "aiExplanation":  # описание было о прежнем составе
            new_payload[key] = payload[key]
    new_payload["replacedMatchIds"] = replaced + [match_id]
    version = save_version(db, report, new_payload, now, "Замена события")
    db.commit()
    try:  # уведомление всем с доступом (переключатель «Экспресс собран»)
        from app.services import messages
        from app.services.lifecycle import _notify

        _notify(db, settings, f"replaced:{report.id}:r{version.id}", "preliminaryReady",
                messages.replaced(report, new_payload, old, new_leg["matchId"], settings.timezone_default))
    except Exception:  # noqa: BLE001 — сбой очереди уведомлений не отменяет замену
        db.rollback()
    return report
