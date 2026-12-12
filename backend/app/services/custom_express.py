"""«Собрать свой экспресс»: пользователь выбирает день, виды спорта, число событий, общий кэф, типы исходов
и профиль риска; отбор — тот же market-v1 (вероятность — медиана контор без маржи; общий кэф считается отдельно
у 1xBet, Winline и Olimpbet, экспресс оформляется у конторы с наибольшим общим кэфом). Сохраняется как обычный отчёт с ID «my-…»: повторная проверка, расчёт, «История» и
уведомления работают так же. ИИ-проверка новостей для своего экспресса не выполняется (суточный лимит ИИ).
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Competition, ExpressReport, Match, utcnow
from app.services import model_v1
from app.services.express import (
    METHOD_NOTE,
    _utc,
    Candidate,
    best_book,
    best_candidate,
    book_key,
    combo_book_totals,
    express_payload,
    initial_stages,
    leg_payload,
    pin,
    save_version,
    total_odds,
)
from app.services.odds import latest_quotes

PREFIX = "my-"
MAX_PER_DAY = 5
MIN_LEAD = timedelta(minutes=15)
RISK = {"safe": (1.25, 1.70), "balance": (1.40, 2.10), "bold": (1.80, 2.60)}
RISK_LABEL = {"safe": "надёжнее", "balance": "баланс", "bold": "выше кэф"}
MARKETS = ("win", "total", "handicap", "individual_total", "btts")
DEFAULT_MARKETS = ("win", "total", "handicap")
POOL = 14


class CustomExpressError(ValueError):
    pass


@dataclass
class CustomParams:
    date: str
    sports: list[str]
    legs: int = 3
    min_total: float = 3.0
    markets: tuple[str, ...] = DEFAULT_MARKETS
    risk: str = "balance"
    exclude: tuple[str, ...] = ()


def is_custom(report_id: str) -> bool:
    return report_id.startswith(PREFIX)


def _settings_for(settings: Settings, p: CustomParams) -> Settings:
    lo, hi = RISK[p.risk]
    return Settings(**{**settings.model_dump(), "express_leg_min_odds": lo, "express_leg_max_odds": hi,
                       "express_min_total_odds": p.min_total})


def candidates(db: Session, settings: Settings, p: CustomParams, now: datetime) -> list[Candidate]:
    cs = _settings_for(settings, p)
    out = []
    for m in db.scalars(select(Match).where(Match.date == p.date, Match.is_demo.is_(False), Match.status == "upcoming",
                                            Match.sport.in_(p.sports))):
        start = m.start_time if m.start_time.tzinfo else m.start_time.replace(tzinfo=timezone.utc)
        if start < now + MIN_LEAD or m.id in p.exclude:
            continue
        quotes = [q for q in latest_quotes(db, m.id) if q.market in p.markets]
        c = best_candidate(m, quotes, cs)
        if c is not None:
            out.append(c)
    return out


def choose(cands: list[Candidate], p: CustomParams, settings: Settings,
           now: datetime | None = None) -> list[Candidate] | None:
    """Комбинация ровно из p.legs событий с наибольшей совместной вероятностью рынка, которая целиком есть хотя бы
    у одной конторы с общим кэфом ≥ минимума; события — с котировками конторы с наибольшим общим кэфом."""
    cs = _settings_for(settings, p)
    pool = sorted(cands, key=lambda c: (c.probability, c.expected_value), reverse=True)[:POOL]
    best: tuple[float, list[Candidate]] | None = None
    for combo in itertools.combinations(pool, p.legs):
        joint = math.prod(c.probability for c in combo)
        if best is not None and joint <= best[0]:
            continue
        book = best_book(combo_book_totals(list(combo), cs, now))
        if book is not None:
            best = (joint, pin(list(combo), book))
    return sorted(best[1], key=lambda c: _utc(c.match.start_time)) if best else None


def build_custom(db: Session, settings: Settings, p: CustomParams, owner_telegram_id: int | None,
                 now: datetime | None = None) -> ExpressReport:
    now = now or utcnow()
    if not p.sports:
        raise CustomExpressError("Выберите хотя бы один вид спорта.")
    if p.legs not in (2, 3, 4):
        raise CustomExpressError("Число событий — от 2 до 4.")
    if p.risk not in RISK or not set(p.markets) <= set(MARKETS) or not p.markets:
        raise CustomExpressError("Неизвестный профиль риска или тип исхода.")
    existing = [r for r in db.scalars(select(ExpressReport).where(ExpressReport.date == p.date)) if is_custom(r.id)]
    if len(existing) >= MAX_PER_DAY:
        raise CustomExpressError(f"На этот день уже собрано {MAX_PER_DAY} своих экспрессов — удалите лишний.")
    cands = candidates(db, settings, p, now)
    combo = choose(cands, p, settings, now)
    if combo is None:
        raise CustomExpressError(
            f"Не нашлось {p.legs} подходящих событий (кандидатов: {len(cands)}). "
            "Попробуйте другие виды спорта, меньший общий кэф, профиль «выше кэф» или другой день.")
    try:
        preds = model_v1.predictions_for(db, [c.match for c in combo])
    except Exception:  # noqa: BLE001 — модель в режиме наблюдения не должна мешать сборке
        preds = {}
    comps = {c.id: c for c in db.scalars(select(Competition).where(Competition.id.in_([x.match.competition_id for x in combo])))}
    legs = [leg_payload(c, comps[c.match.competition_id], "preliminary") for c in combo]
    for c, leg in zip(combo, legs):
        mc = model_v1.leg_check(preds.get(c.match.id), c.quote.market, c.quote.period, c.quote.side, c.quote.line, c.probability)
        if mc:
            leg["modelCheck"] = mc
            leg["calculatedProbabilityPct"] = mc["modelPct"]
    from app.services import rationale

    from app.services import travel

    # домашние города команд для перелётов: один запрос ИИ на экспресс, только недостающие (своя сессия БД)
    travel.ensure_places_isolated(settings, travel.needed_teams(db, legs))
    rationale.attach(db, legs)
    n = max([int(r.id.rsplit("-", 1)[-1]) for r in existing if r.id.rsplit("-", 1)[-1].isdigit()] + [0]) + 1
    report_id = f"{PREFIX}{p.date}-{n}"
    report = ExpressReport(id=report_id, date=p.date, title=f"Мой экспресс №{n}", is_demo=False)
    db.add(report)
    params = {"date": p.date, "sports": p.sports, "legs": p.legs, "minTotal": p.min_total, "markets": list(p.markets),
              "risk": p.risk}
    payload = express_payload(
        report_id, report.title, p.date, legs, now, initial_stages(legs, now, settings.recheck_minutes),
        [{"id": f"{report_id}-v1", "changedAt": now.isoformat(), "title": "Собран по вашим параметрам",
          "reason": METHOD_NOTE, "newValue": f"Общий кэф {float(total_odds(combo)):.2f} у {book_key(combo[0].quote.bookmaker)} · {RISK_LABEL[p.risk]}"}],
    )
    payload["custom"] = {"params": params, "ownerTelegramId": owner_telegram_id,
                         "note": "Собран по вашим параметрам. ИИ-проверка новостей для своего экспресса не выполнялась."}
    save_version(db, report, payload, now, None)
    db.commit()
    return report


def delete_custom(db: Session, report_id: str, now: datetime | None = None) -> None:
    """Удалить свой экспресс, пока ни один его матч не начался (история не переписывается)."""
    now = now or utcnow()
    report = db.get(ExpressReport, report_id)
    if report is None or not is_custom(report_id):
        raise CustomExpressError("Это не ваш экспресс.")
    for leg in report.versions[-1].payload["legs"]:
        start = datetime.fromisoformat(leg["startTimeIso"].replace("Z", "+00:00"))
        if start <= now:
            raise CustomExpressError("Матч из экспресса уже начался — удалить нельзя.")
    from sqlalchemy import delete

    from app.models import ExpressItem, ExpressReportVersion, HistoryEvent, HistoryExpress

    vids = [v.id for v in report.versions]
    db.execute(delete(ExpressItem).where(ExpressItem.version_id.in_(vids)))
    db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id == report_id))
    db.execute(delete(HistoryEvent).where(HistoryEvent.id.like(f"he-{report_id}-%")))
    db.execute(delete(HistoryExpress).where(HistoryExpress.id == f"hx-{report_id}"))
    db.execute(delete(ExpressReport).where(ExpressReport.id == report_id))
    db.commit()
