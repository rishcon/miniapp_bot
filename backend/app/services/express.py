"""Сборка экспрессов по правилам заказчика (раздел 5 ТЗ), методика market-v1.

market-v1 НЕ является прогнозной моделью. Он выбирает исходы, которые рынок
(консенсус нескольких букмекеров без маржи) считает наиболее вероятными,
в рамках правил заказчика:
  • 1–2 экспресса в день, EXPRESS_LEG_COUNTS событий (с 07.12.2026 — 2), общий коэффициент ≥ EXPRESS_MIN_TOTAL_ODDS
    (с 08.12.2026 — 2.10 для предупреждения перед матчем; при сборке — EXPRESS_BUILD_MIN_TOTAL_ODDS, 2.20),
    кэф события EXPRESS_LEG_MIN/MAX_ODDS (1.30–1.80);
  • один исход на матч, матч не повторяется между экспрессами;
  • общий коэффициент считается отдельно у каждой предпочтительной конторы (ODDS_BOOKMAKERS: 1xBet, Winline,
    Olimpbet) — только из её собственных коэффициентов на тот же исход, рынок, период и линию; кэфы разных
    контор не перемножаются. Контора без хотя бы одного события — комбинация у неё недоступна.
    Экспресс оформляется у конторы с наибольшим общим кэфом (свежие котировки важнее устаревших);
  • исход котируют не менее N букмекеров; линии только с половиной (x.5),
    чтобы не было возвратов и спорных расчётов;
  • событие начинается не раньше чем через express_min_lead_hours.
Если подходящих событий нет — экспресса в этот день нет.
Эффективность методики не доказана; оценка качества — этап 3 ТЗ.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import itertools
import json
import logging
from types import SimpleNamespace
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Competition,
    ExpressItem,
    ExpressReport,
    ExpressReportVersion,
    Match,
    utcnow,
)
from app.providers.api_sports_odds import PERIOD_LABELS
from app.services import model_v1
from app.services.pick_check import leg_precheck
from app.services.odds import MarketView, Quote, consensus, is_preferred, latest_quotes, source_label

log = logging.getLogger(__name__)

METHOD = "market-v1"
METHOD_NOTE = (
    "Отбор market-v1: исходы, которые букмекеры в совокупности считают наиболее вероятными, "
    "в рамках правил заказчика. Это не прогнозная модель; эффективность не проверена."
)
OUTCOME_TYPE = {"win": "win", "handicap": "handicap", "total": "total", "individual_total": "individual_total", "btts": "btts"}


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _utc(dt: datetime) -> datetime:
    from datetime import timezone

    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _fmt_line(line: Decimal | None, signed: bool = False) -> str:
    if line is None:
        return ""
    text = format(line.normalize(), "f")
    return f"+{text}" if signed and line > 0 else text


def outcome_text(market: str, period: str, side: str, line: Decimal | None, home: str, away: str, sport: str) -> str:
    unit = {"match_points": " очков", "match_sets": " партий", "match_games": " геймов"}.get(period, "")
    if market == "win":
        text = {"home": f"Победа {home}", "away": f"Победа {away}", "draw": "Ничья"}[side]
        return text + (" в основное время" if period == "regular_time" and sport in ("hockey", "basketball") else "")
    if market == "handicap":
        team = home if side == "home" else away
        return f"Фора {team} ({_fmt_line(line, signed=True)}{unit})"
    if market == "total":
        direction = "больше" if side == "over" else "меньше"
        return f"Тотал {direction} ({_fmt_line(line)}{unit})"
    if market == "btts":
        return "Обе забьют — да" if side == "yes" else "Обе забьют — нет"
    team_key, direction = side.split("_")
    team = home if team_key == "home" else away
    return f"Индивидуальный тотал {team} {'больше' if direction == 'over' else 'меньше'} ({_fmt_line(line)}{unit})"


ODDS_STALE_AFTER = timedelta(minutes=60)  # как ODDS_STALE_AFTER_MINUTES во frontend


def book_key(name: str) -> str:
    """«1xBet.kz» → «1xBet», «Winline.ru» → «Winline» — одна контора независимо от региона."""
    return name.split(".")[0]


def _in_range(q: Quote, settings: Settings) -> bool:
    return settings.express_leg_min_odds <= float(q.value) <= settings.express_leg_max_odds


def weak_segment(sport: str | None, q: Quote) -> bool:
    """Исходы, которые на истории 1xBet (01.08.2025–09.12.2026, ~283 тыс. исходов) проходят устойчиво хуже
    оценки рынка на обеих половинах периода: «обе забьют — нет» (−3.6 п. п.), баскетбол — тотал меньше (−2.1),
    волейбол — тотал больше и фора с минусом (по очкам)."""
    if q.market == "btts":
        return q.side == "no"
    if sport == "basketball" and q.market == "total":
        return q.side == "under"
    if sport == "volleyball" and q.market == "total":
        return q.side == "over"
    if sport == "volleyball" and q.market == "handicap":
        return q.line is not None and q.line < 0
    return False


def _skip_weak(match: Match, q: Quote, settings: Settings) -> bool:
    return bool(getattr(settings, "express_skip_weak_segments", False)) and weak_segment(getattr(match, "sport", None), q)


def _half_line(line: Decimal | None) -> bool:
    return line is None or (abs(line) % 1) == Decimal("0.5")


@dataclass(frozen=True)
class Candidate:
    match: Match
    quote: Quote  # лучшая котировка исхода среди предпочтительных контор (ODDS_BOOKMAKERS)
    view: MarketView  # рыночная картина исхода
    compare: tuple[Quote, ...] = ()  # котировки того же исхода у всех предпочтительных контор, по убыванию
    sharp: float | None = None  # честная вероятность по Pinnacle/бирже (The Odds API), если есть
    sharp_book: str | None = None
    adjusted: float | None = None  # вероятность рынка с поправкой (футбол: recalibrate), если нет Pinnacle
    origin: str = "market"  # market — самый вероятный исход матча по рынку; experts — исход, выбранный экспертами

    def offer(self, bookmaker: str) -> Quote | None:
        """Котировка того же исхода (рынок, период, сторона, линия) у конкретной конторы."""
        return next((q for q in self.compare if book_key(q.bookmaker) == book_key(bookmaker)), None)

    @property
    def odds(self) -> Decimal:
        return self.quote.value

    @property
    def probability(self) -> float:
        if self.sharp is not None:
            return self.sharp
        return self.adjusted if self.adjusted is not None else self.view.median

    @property
    def expected_value(self) -> float:
        return float(self.odds) * self.probability


def recalibrate(p: float, slope: float) -> float:
    """Поправка вероятности рынка: наклон к логарифму шансов. Пропорциональное снятие маржи занижает фаворитов
    футбола: на истории 1xBet 10.2025–12.2026 (77,5 тыс. исходов) наклон 1,12–1,13 на трёх точках отсечения,
    logloss на проверке лучше рынка на 0,0024–0,0031 (model-lab 07.12 и проверка 11.12.2026)."""
    if slope <= 0 or slope == 1:
        return p
    p = min(max(p, 1e-4), 1 - 1e-4)
    x = slope * math.log(p / (1 - p))
    return 1 / (1 + math.exp(-x))


def with_sharp(cand: Candidate, settings: Settings) -> Candidate | None:
    """Вероятность по Pinnacle/бирже, если есть цены (точнее медианы наших контор). Кэф ниже честного больше чем
    на sharp_max_loss — исход не берётся; без цен Pinnacle — прежнее правило (кэф не хуже рынка на 5%)."""
    from app.services.sharp import fair_prob

    q = cand.quote
    fp = fair_prob(cand.match, q.market, q.period, q.side, q.line) if getattr(cand.match, "payload", None) else None
    if fp is not None:
        cand = replace(cand, sharp=fp[0], sharp_book=fp[1])
        return cand if float(cand.odds) * cand.sharp >= 1 - getattr(settings, "sharp_max_loss", 0.03) else None
    slope = float(getattr(settings, "express_football_recal_slope", 0.0) or 0.0)
    if getattr(cand.match, "sport", None) == "football" and slope > 0:
        cand = replace(cand, adjusted=recalibrate(cand.view.median, slope))
    # Цена проверяется по рынку без поправки — так же, как value_ok у конторы экспресса. С 11.12 здесь стояла
    # вероятность с поправкой: отбор брал самый вероятный исход с плохой ценой, value_ok отбрасывал его у всех
    # контор, и матч выпадал целиком (13.12.2026, отчёт Codex: 22 из 36 футбольных кандидатов 12.12).
    return cand if float(cand.odds) * cand.view.median >= 0.95 else None


def match_candidates(match: Match, quotes: list[Quote], settings: Settings) -> list[Candidate]:
    """Все допустимые исходы матча. Вероятность — медиана всех контор без маржи; коэффициент — самый высокий
    среди предпочтительных контор (1xBet, Winline): по нему проверяются диапазон и выгодность."""
    views = consensus(quotes)
    offers: dict[tuple, list[Quote]] = {}
    for q in quotes:
        if is_preferred(q.bookmaker, settings.odds_bookmakers) and q.selectable:
            offers.setdefault((q.market, q.period, q.side, q.line), []).append(q)
    found: list[Candidate] = []
    for key, qs in offers.items():
        qs = sorted(qs, key=lambda x: x.value, reverse=True)
        fitting = [x for x in qs if _in_range(x, settings)]
        if not fitting:
            continue
        q = fitting[0]
        if not _half_line(q.line) or q.side == "draw" or _skip_weak(match, q, settings):
            continue
        view = views.get(key)
        if view is None or view.bookmakers < settings.min_bookmakers_for(getattr(match, "sport", None),
                                                                            getattr(match, "competition_id", None), q.market):
            continue
        cand = with_sharp(Candidate(match, q, view, tuple(qs)), settings)
        if cand is None:  # коэффициент заметно хуже честной цены (Pinnacle) или рынка
            continue
        found.append(cand)
    return found


def best_candidate(match: Match, quotes: list[Quote], settings: Settings) -> Candidate | None:
    """Лучший допустимый исход матча — самый вероятный (при равенстве — с большим ожиданием)."""
    return max(match_candidates(match, quotes, settings), key=lambda c: (c.probability, c.expected_value), default=None)


class _AtMostBooks:
    """Те же настройки, но минимум контор не выше n — чтобы найти матчи, которым не хватает одной конторы."""

    def __init__(self, base: Any, n: int) -> None:
        self._base, self._n = base, n

    def __getattr__(self, name: str) -> Any:
        return getattr(self._base, name)

    def min_bookmakers_for(self, *args: Any, **kwargs: Any) -> int:
        return min(self._n, self._base.min_bookmakers_for(*args, **kwargs))


def short_of_books(matches: list[Match], quotes: dict[str, list[Quote]], settings: Settings) -> list[Match]:
    """Матчи без кандидата по правилу числа контор, у которых допустимый исход есть хотя бы у двух контор:
    обычно не хватает Olimpbet — фоновый цикл его не запрашивает (13.12.2026, отчёт Codex: в 5 утренних сборках
    8–12.12 — 53 баскетбольных и 21 футбольный матч; к матчу у Olimpbet та же линия была у 27 и 21)."""
    relaxed = _AtMostBooks(settings, 2)
    found = []
    for m in matches:
        if not quotes.get(m.id) or best_candidate(m, quotes[m.id], settings) is not None:
            continue
        c = best_candidate(m, quotes[m.id], relaxed)  # type: ignore[arg-type]
        if c is not None:
            found.append((c.probability, m))
    # сначала самые вероятные исходы — при ограничении числа запросов дозапрашиваются те, что ближе к отбору
    return [m for _, m in sorted(found, key=lambda x: -x[0])]


RULE_KEYS = ("express_slot_min_totals", "express_fallback_min_total_odds", "express_leg_counts", "express_leg_min_odds",
             "express_leg_max_odds", "express_min_bookmakers", "express_min_bookmakers_by_sport",
             "express_football_recal_slope", "express_probability_first", "express_support_tolerance",
             "express_stats_filter", "express_skip_weak_segments", "express_experts_enabled",
             "express_second_requires_support", "express_block_stale_quotes", "ai_precheck_veto",
             "express_max_per_day", "express_deprioritized_sports")


def rules_snapshot(settings: Settings) -> dict[str, Any]:
    """Правила отбора на момент сборки — для журнала (сравнение версий алгоритма)."""
    rules = {k: getattr(settings, k, None) for k in RULE_KEYS}
    rules = json.loads(json.dumps(rules, default=str))
    return {"method": METHOD, "hash": hashlib.sha1(json.dumps(rules, sort_keys=True).encode()).hexdigest()[:8], **rules}


def ckey(c: Candidate) -> tuple:
    """Ключ исхода-кандидата: у матча может быть два кандидата — рыночный и выбранный экспертами."""
    return (c.match.id, c.quote.market, c.quote.period, c.quote.side, float(c.quote.line) if c.quote.line is not None else None)


def candidate_for(match: Match, quotes: list[Quote], settings: Settings, sel: dict[str, Any]) -> Candidate | None:
    """Кандидат на заданный исход (например, выбранный экспертами) по тем же правилам, что best_candidate:
    кэф в диапазоне, линия x.5, не ничья, котировка у нужного числа контор, кэф не хуже рынка."""
    line = float(sel["line"]) if sel.get("line") not in (None, "") else None
    views = consensus(quotes)
    def same(q: Quote, period: str | None) -> bool:
        return (q.market == sel.get("market") and q.side == sel.get("side") and (period is None or q.period == period)
                and (float(q.line) if q.line is not None else None) == line)
    for period in (sel.get("period"), None):  # сначала тот же период, затем любой (с овертаймом / основное время)
        qs = sorted((q for q in quotes if is_preferred(q.bookmaker, settings.odds_bookmakers) and q.selectable
                     and same(q, period)), key=lambda x: x.value, reverse=True)
        if not qs:
            continue
        qs = [x for x in qs if (x.market, x.period, x.side, x.line) == (qs[0].market, qs[0].period, qs[0].side, qs[0].line)]
        fitting = [x for x in qs if _in_range(x, settings)]
        if not fitting or not _half_line(fitting[0].line) or fitting[0].side == "draw" or _skip_weak(match, fitting[0], settings):
            return None
        q = fitting[0]
        view = views.get((q.market, q.period, q.side, q.line))
        if view is None or view.bookmakers < settings.min_bookmakers_for(getattr(match, "sport", None),
                                                                            getattr(match, "competition_id", None), q.market):
            return None
        return with_sharp(Candidate(match, q, view, tuple(qs)), settings)
    return None


def total_odds(legs: list[Candidate] | list[Decimal]) -> Decimal:
    values = [leg.odds if isinstance(leg, Candidate) else leg for leg in legs]
    product = math.prod(values, start=Decimal(1))
    return product.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class BookTotal:
    """Общий коэффициент комбинации у одной конторы — произведение только её коэффициентов."""
    bookmaker: str
    total: Decimal | None  # None — у конторы нет хотя бы одного события
    quotes: tuple[Quote, ...] = ()
    fetched_at: datetime | None = None  # самое раннее обновление среди событий
    stale: bool = False
    eligible: bool = False  # все кэфы в диапазоне и общий кэф не ниже минимума

    @property
    def available(self) -> bool:
        return self.total is not None


def combo_book_totals(combo: list[Candidate], settings: Settings, now: datetime | None = None) -> list[BookTotal]:
    """Общий кэф комбинации отдельно у каждой предпочтительной конторы (порядок ODDS_BOOKMAKERS)."""
    out = []
    min_total = Decimal(str(settings.express_min_total_odds))
    for bm in settings.odds_bookmakers:
        qs = [c.offer(bm) for c in combo]
        if not combo or any(q is None for q in qs):
            out.append(BookTotal(bm, None))
            continue
        total = total_odds([q.value for q in qs])
        fetched = min(_utc(q.fetched_at) for q in qs)
        stale = now is not None and now - fetched > ODDS_STALE_AFTER
        eligible = all(_in_range(q, settings) for q in qs) and total >= min_total
        out.append(BookTotal(bm, total, tuple(qs), fetched, stale, eligible))
    return out


def best_book(totals: list[BookTotal]) -> BookTotal | None:
    """Контора с наибольшим общим кэфом среди подходящих; свежие котировки важнее устаревших."""
    return max((t for t in totals if t.eligible), key=lambda t: (not t.stale, t.total), default=None)


def pin(combo: list[Candidate], book: BookTotal) -> list[Candidate]:
    """События комбинации с котировками одной конторы."""
    return [replace(c, quote=q) for c, q in zip(combo, book.quotes)]


def experts_map(db: Session, candidates: list[Candidate], settings: Settings) -> dict[tuple, dict[str, Any]]:
    """Мнения экспертов (сайты прогнозов, ролики, вывод ИИ) об исходе каждого кандидата, с учётом линий."""
    from app.services.experts import stances_for

    picks = {ckey(c): (c.match.id, {"market": c.quote.market, "period": c.quote.period, "side": c.quote.side,
                                     "line": float(c.quote.line) if c.quote.line is not None else None})
             for c in candidates}
    return stances_for(db, picks, getattr(settings, "express_experts_min_opinions", 3))


def expert_candidates(db: Session, matches: list[Match], quotes: dict[str, list[Quote]], settings: Settings,
                      have: set[tuple]) -> list[Candidate]:
    """Исходы, которые выбрали эксперты (вывод ИИ по мнениям, иначе вариант с большинством голосов), — как
    дополнительные кандидаты матча, если проходят те же правила отбора."""
    from app.services.experts import expert_picks

    out = []
    for m in matches:
        for sel in expert_picks(db, m.id, getattr(settings, "express_experts_min_opinions", 3)):
            c = candidate_for(m, quotes.get(m.id) or [], settings, sel)
            if c is not None and ckey(c) not in have:
                have.add(ckey(c))
                out.append(replace(c, origin="experts"))
    return out


def experts_filter(candidates: list[Candidate], smap: dict[tuple, dict[str, Any]]) -> list[dict[str, Any]]:
    """Убирает из пула исходы, против которых большинство экспертов или вывод ИИ. Список изменяется на месте."""
    rejected = []
    keep = []
    for c in candidates:
        st = smap.get(ckey(c))
        if st and st["stance"] == "against":
            p = c.match.payload
            rejected.append({"matchId": c.match.id, "participantA": p["participantA"], "participantB": p["participantB"],
                             "outcomeText": outcome_text(c.quote.market, c.quote.period, c.quote.side, c.quote.line,
                                                         p["participantA"], p["participantB"], c.match.sport),
                             "odds": float(c.odds), "reasons": [f"Мнения экспертов против: {st['text']}."],
                             "experts": st})
        else:
            keep.append(c)
    candidates[:] = keep
    return rejected


def stats_filter(candidates: list[Candidate], settings: Settings) -> list[dict[str, Any]]:
    """Убирает из пула исходы, против которых явно статистика команд (rationale.stats_against). На месте."""
    if not getattr(settings, "express_stats_filter", False):
        return []
    from app.services import rationale

    rejected, keep = [], []
    for c in candidates:
        p = c.match.payload or {}
        stub = {"participantA": p.get("participantA"), "participantB": p.get("participantB"), "sport": c.match.sport,
                "selection": {"market": c.quote.market, "period": c.quote.period, "side": c.quote.side,
                              "line": float(c.quote.line) if c.quote.line is not None else None}}
        try:
            against = rationale.stats_against(rationale.build(p, stub, None))
        except Exception:  # noqa: BLE001 — сбой разбора статистики не должен ломать сборку
            against = []
        if against:
            rejected.append({"matchId": c.match.id, "participantA": p.get("participantA"), "participantB": p.get("participantB"),
                             "outcomeText": outcome_text(c.quote.market, c.quote.period, c.quote.side, c.quote.line,
                                                         p.get("participantA"), p.get("participantB"), c.match.sport),
                             "odds": float(c.odds), "reasons": [f"Статистика против: {t}" for t in against]})
        else:
            keep.append(c)
    candidates[:] = keep
    return rejected


def value_ok(c: Candidate, q: Quote, settings: Settings) -> bool:
    """Кэф конкретной конторы не хуже честной цены (Pinnacle — не ниже чем на sharp_max_loss) или рынка (≥ 0.95).
    Кандидат проверяется по лучшему кэфу, а экспресс оформляется у одной конторы — её кэф проверяется отдельно
    (09.12.2026: Ливерпуль у Olimpbet на 3,4% ниже честного при пределе 3%)."""
    if c.sharp is not None:
        return float(q.value) * c.sharp >= 1 - getattr(settings, "sharp_max_loss", 0.03)
    return float(q.value) * c.view.median >= 0.95


def pick_option(options: list[tuple], settings: Settings, slot: int) -> tuple[tuple, list[Candidate]]:
    """Выбор пары. options: (совместная вероятность, доля поддержанных экспертами, все поддержаны, −размер, события).
    Сначала вероятность прохода; мнения экспертов решают только среди пар, чья вероятность ниже лучшей не больше
    чем на express_support_tolerance (11.12.2026, исследование Codex: у №1, с вечера 11.12 — у всех номеров;
    поддержка раньше вероятности дала пару 31% вместо 41%). Второй экспресс и так собирается только из пар,
    где все события поддержаны. express_probability_first=false — прежний порядок (сначала поддержка)."""
    if getattr(settings, "express_probability_first", True):
        top = max(o[0] for o in options)
        near = [o for o in options if o[0] >= top - getattr(settings, "express_support_tolerance", 0.02)]
        o = max(near, key=lambda o: (o[2], o[1], o[0], o[3]))
    else:
        o = max(options, key=lambda o: (o[2], o[1], o[0], o[3]))
    return (o[:4], o[4])


def slot_levels(settings: Settings, slot: int) -> list[float]:
    """Пороги общего кэфа для экспресса дня с номером slot (0 — первый) по очереди: порог номера, затем запасной,
    если он ниже. С 11.12.2026 (вечер, решение заказчика): №1 — от 2.50, №2 — от 3.00, затем 2.50."""
    main = max(settings.express_min_total_odds, getattr(settings, "express_build_min_total_odds", 0.0))
    by_slot = list(getattr(settings, "express_slot_min_totals", None) or [])
    first = float(by_slot[min(slot, len(by_slot) - 1)]) if by_slot else main
    fallback = float(getattr(settings, "express_fallback_min_total_odds", 0.0) or 0.0)
    return [first] + ([fallback] if 0 < fallback < first else [])


def _with_min_total(settings: Settings, minimum: float) -> Settings:
    if minimum == settings.express_min_total_odds:
        return settings
    return (settings.model_copy(update={"express_min_total_odds": minimum}) if hasattr(settings, "model_copy")
            else SimpleNamespace(**{**vars(settings), "express_min_total_odds": minimum}))  # type: ignore[return-value]


def _combo_book(combo: tuple[Candidate, ...], settings: Settings, level: Settings, now: datetime | None) -> BookTotal | None:
    """Контора, у которой комбинация проходит правила: все события, порог, честная цена каждого, не устаревшая цена."""
    # цена конторы экспресса старше часа — пара не берётся (11.12.2026; только когда задано время сборки)
    block_stale = now is not None and getattr(settings, "express_block_stale_quotes", False)
    totals = [t if not t.eligible or (all(value_ok(c, q, settings) for c, q in zip(combo, t.quotes))
                                      and not (t.stale and block_stale))
              else replace(t, eligible=False) for t in combo_book_totals(list(combo), level, now)]
    return best_book(totals)  # цена проверяется у той конторы, где экспресс оформляется


WIDE_POOL_MAX = 40


def wide_pool(candidates: list[Candidate], settings: Settings, slot: int, now: datetime | None) -> list[Candidate]:
    """Пул для теневого варианта «все исходы матча» (25.12.2026): события лучших допустимых пар. Обычный отбор
    берёт из матча один исход и перебирает 40 самых вероятных; здесь исходов сотни, а у самых вероятных кэф ~1.3 —
    пара из них не набирает порог. Поэтому пары идут по убыванию шанса, пока он в пределах допуска от лучшей."""
    minimum = slot_levels(settings, slot)[0]
    level = _with_min_total(settings, minimum)
    late = set(getattr(settings, "express_deprioritized_sports", None) or [])
    tolerance = getattr(settings, "express_support_tolerance", 0.02)
    rows = [(c, c.probability, max(float(q.value) for q in c.compare), getattr(c.match, "sport", None) in late)
            for c in candidates]
    for n_late in range(3):  # сначала пары без футбола
        pairs = sorted(((a[1] * b[1], i, j) for (i, a), (j, b) in itertools.combinations(enumerate(rows), 2)
                        if a[3] + b[3] == n_late and a[2] * b[2] >= minimum - 0.005 and a[0].match.id != b[0].match.id),
                       reverse=True)
        top, found = None, {}
        for joint, i, j in pairs:
            if top is not None and (joint < top - tolerance or len(found) >= WIDE_POOL_MAX):
                break
            if _combo_book((rows[i][0], rows[j][0]), settings, level, now) is None:
                continue
            top = joint if top is None else top
            found[i], found[j] = rows[i][0], rows[j][0]
        if found:
            return list(found.values())
    return []


def choose_expresses(candidates: list[Candidate], settings: Settings, top_k: int = 40,
                     now: datetime | None = None, smap: dict[tuple, dict[str, Any]] | None = None,
                     slot_offset: int = 0, min_leg_prob: float = 0.0) -> list[list[Candidate]]:
    """До express_max_per_day непересекающихся комбинаций с максимальной совместной рыночной вероятностью,
    которые целиком есть хотя бы у одной конторы с общим кэфом ≥ минимума. События возвращаются с котировками
    конторы, у которой общий кэф комбинации наибольший.
    min_leg_prob > 0 (только теневой вариант): сначала пары, где у каждого события вероятность рынка без поправок
    не ниже порога; если таких нет — обычный выбор (13.12.2026, гипотеза Codex: на архиве +3,7 п. п., не доказано)."""
    # пул шире «самых вероятных»: у них кэфы ~1.40–1.60, и пара из них не набирает общий кэф (08.12: 12 → 0 экспрессов)
    pool = sorted(candidates, key=lambda c: (c.probability, c.expected_value), reverse=True)[:top_k]
    # при сборке — общий кэф с запасом (к матчу кэфы обычно проседают); проверка и пересчёт — по основному минимуму.
    # Пороги — по номеру экспресса дня (slot_levels: №1 от 2.50, №2 от 3.00, затем 2.50).
    sizes = sorted({n for n in getattr(settings, "express_leg_counts", (2, 3)) if n >= 2}) or [2]

    # с учётом экспертов: сначала пары, где больше событий поддерживают эксперты, затем — по вероятности рынка
    support = {ckey(c): 1 if (smap or {}).get(ckey(c), {}).get("stance") == "for" else 0 for c in candidates}
    # исходы с поддержкой экспертов — в пуле всегда (их кэфы ~1.8–2.1, по вероятности они в конце списка)
    pool += [c for c in candidates if support[ckey(c)] and c not in pool]
    chosen: list[list[Candidate]] = []
    used: set[str] = set()
    late = set(getattr(settings, "express_deprioritized_sports", None) or [])
    for n in range(settings.express_max_per_day):
        best: tuple[tuple, list[Candidate]] | None = None
        available = [c for c in pool if c.match.id not in used]
        for level in [_with_min_total(settings, x) for x in slot_levels(settings, slot_offset + n)]:
            options: list[tuple] = []
            for size in sizes:
                for combo in itertools.combinations(available, size):
                    if len({c.match.id for c in combo}) < size:  # два исхода одного матча — нельзя
                        continue
                    book = _combo_book(combo, settings, level, now)
                    if book is None:
                        continue
                    joint = math.prod(c.probability for c in combo)
                    backed = sum(support[ckey(c)] for c in combo)
                    options.append((joint, backed / size, backed == size, -size, pin(list(combo), book)))
            if options and min_leg_prob > 0:
                options = [o for o in options if all(c.view.median >= min_leg_prob for c in o[4])] or options
            if options and late:  # футбол в последнюю очередь (21.12.2026): пары с наименьшим числом таких событий
                fewest = min(sum(getattr(c.match, "sport", None) in late for c in o[4]) for o in options)
                options = [o for o in options if sum(getattr(c.match, "sport", None) in late for c in o[4]) == fewest]
            if options:
                best = pick_option(options, settings, slot_offset + n)
                break
        if best is None:
            break
        legs = sorted(best[1], key=lambda c: _utc(c.match.start_time))
        chosen.append(legs)
        used.update(c.match.id for c in legs)
    return chosen


def build_threshold(total: float, settings: Settings, slot: int = 0) -> float:
    """Порог, по которому собран экспресс бота: порог его номера (№1 — 2.20, №2 — 3.00) или запасной (2.50)."""
    levels = slot_levels(settings, slot)
    return next((x for x in levels if total >= x), levels[-1])


def _leg_offers(leg: dict[str, Any]) -> dict[str, tuple[float, str | None, str]]:
    """Коэффициенты события по конторам: book_key → (кэф, время обновления, название)."""
    if leg.get("oddsCompare") is None:  # старые отчёты
        q = leg.get("oddsQuote") or {}
        return {book_key(q.get("bookmaker", "")): (leg["odds"], q.get("fetchedAt"), q.get("bookmaker", ""))}
    fallback = (leg.get("oddsQuote") or {}).get("fetchedAt")
    return {book_key(e["bookmaker"]): (e["odds"], e.get("fetchedAt") or fallback, e["bookmaker"])
            for e in leg["oddsCompare"]}


def _parse(iso: str | None) -> datetime | None:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")) if iso else None


def bookmaker_totals(legs: list[dict[str, Any]], bookmakers: list[str], now: datetime | None = None) -> list[dict[str, Any]]:
    """Общий кэф экспресса у каждой конторы по сохранённым событиям (отменённые не входят).
    Контора без хотя бы одного события — available=False; stale — котировки старше ODDS_STALE_AFTER."""
    active = [leg for leg in legs if leg.get("status") != "cancelled"]
    offers = [_leg_offers(leg) for leg in active]
    rows = []
    for bm in bookmakers:
        got = [o.get(book_key(bm)) for o in offers]
        missing = [leg["matchId"] for leg, g in zip(active, got) if g is None]
        if not active or missing:
            rows.append({"bookmaker": bm, "available": False, "total": None, "missing": missing,
                         "fetchedAt": None, "stale": False})
            continue
        times = [t for t in (_parse(g[1]) for g in got) if t is not None]
        fetched = min(times) if times else None
        rows.append({
            "bookmaker": bm, "available": True,
            "total": float(total_odds([Decimal(str(g[0])) for g in got])),
            "legOdds": [g[0] for g in got], "missing": [],
            "fetchedAt": _iso(fetched) if fetched else None,
            "stale": bool(now and fetched and now - fetched > ODDS_STALE_AFTER),
        })
    return rows


def best_total(rows: list[dict[str, Any]], prefer: str | None = None) -> dict[str, Any] | None:
    """Наибольший общий кэф: по точному произведению (как при выборе конторы, без округления до 0.01);
    при равенстве — контора самого экспресса (prefer)."""
    def exact(r: dict[str, Any]) -> float:
        return math.prod(float(x) for x in r["legOdds"]) if r.get("legOdds") else float(r["total"] or 0)

    return max((r for r in rows if r["available"]),
               key=lambda r: (not r["stale"], round(exact(r), 6), bool(prefer) and book_key(r["bookmaker"]) == book_key(prefer)),
               default=None)


# --- payload ---------------------------------------------------------------


def leg_payload(c: Candidate, competition: Competition, status: str, is_changed: bool = False,
                at: datetime | None = None) -> dict[str, Any]:
    """Событие экспресса. at — время выбора (оценка рынка в поле market — на этот момент)."""
    p = c.match.payload
    return {
        "id": f"leg-{c.match.id}",
        "matchId": c.match.id,
        "sport": c.match.sport,
        "country": competition.country,
        "countryCode": competition.country_code,
        "competitionId": competition.id,
        "tournament": competition.name,
        "leagueLogoUrl": p.get("leagueLogoUrl"),
        "participantA": p["participantA"],
        "participantB": p["participantB"],
        "participantALogoUrl": p.get("participantALogoUrl"),
        "participantBLogoUrl": p.get("participantBLogoUrl"),
        "startTimeIso": _iso(_utc(c.match.start_time)),
        "outcomeText": outcome_text(c.quote.market, c.quote.period, c.quote.side, c.quote.line, p["participantA"], p["participantB"], c.match.sport),
        "outcomeType": OUTCOME_TYPE[c.quote.market],
        "gamePeriod": PERIOD_LABELS.get(c.quote.period, c.quote.period),
        "odds": float(c.odds),
        "oddsQuote": {"bookmaker": c.quote.bookmaker, "source": source_label(c.quote.provider),
                      "fetchedAt": _iso(_utc(c.quote.fetched_at))},
        "oddsCompare": [{"bookmaker": q.bookmaker, "odds": float(q.value), "fetchedAt": _iso(_utc(q.fetched_at))}
                        for q in c.compare],
        "calculatedProbabilityPct": None,
        "status": status,
        "isChanged": is_changed,
        # Служебные поля для повторной проверки и расчёта (frontend их не использует)
        "selection": {
            "market": c.quote.market, "period": c.quote.period, "side": c.quote.side,
            "line": None if c.quote.line is None else str(c.quote.line), "bookmaker": c.quote.bookmaker,
        },
        "market": {  # оценка рынка на момент выбора — не меняется; после смены кэфов новая — в marketNow
            "bookmakers": c.view.bookmakers,
            "probabilityPct": round(c.view.median * 100, 1),
            "minPct": round(min(c.view.probs) * 100, 1),
            "maxPct": round(max(c.view.probs) * 100, 1),
            "at": _iso(_utc(at or c.quote.fetched_at)),
        },
        "pickedBy": c.origin,
        **({"sharp": {"book": c.sharp_book, "probabilityPct": round(c.sharp * 100, 1),
                      "fairOdds": round(1 / c.sharp, 2), "edgePct": round((float(c.odds) * c.sharp - 1) * 100, 1),
                      "fetchedAt": ((getattr(c.match, "payload", None) or {}).get("sharp") or {}).get("fetchedAt")}}
           if c.sharp else {}),
    }


def _compare_text(leg: dict[str, Any]) -> str:
    others = [c for c in leg.get("oddsCompare") or [] if c["bookmaker"] != leg["oddsQuote"]["bookmaker"]]
    return "" if not others else " (" + ", ".join(f"{c['bookmaker']} {c['odds']:.2f}" for c in others) + ")"


def market_estimate(leg: dict[str, Any]) -> dict[str, Any]:
    """Оценка рынка для показа: после смены кэфов — пересчитанная (marketNow), иначе на момент выбора."""
    now = leg.get("marketNow") or {}
    return now if now.get("probabilityPct") is not None else (leg.get("market") or {})


def leg_reasoning(leg: dict[str, Any]) -> str:
    m = market_estimate(leg)
    return (
        f"Коэффициент {leg['oddsQuote']['bookmaker']}: {leg['odds']:.2f}{_compare_text(leg)}. "
        f"Исход котируют {m['bookmakers']} букмекеров; "
        f"вероятность, заложенная в их коэффициенты без маржи, — около {m['probabilityPct']}% "
        f"(разброс {m['minPct']}–{m['maxPct']}%). Это оценка рынка, а не собственный прогноз."
    )


LIMITATIONS = [
    "Официальный состав проверяется за 30 минут до начала в футболе, хоккее и баскетболе; в волейболе и теннисе "
    "состава до матча нет. Отсутствующие игроки — по данным матча и новостям; форма и отдых — "
    "по накопленным матчам; таблица — официальная или расчётная с пометкой.",
    "Отбор основан на коэффициентах букмекеров (market-v1). Перед сборкой ИИ ищет в интернете травмы, дисквалификации "
    "и ротацию, а правила проверяют отдых и погоду: проверка может только снять событие, но не выбирает исход. "
    "Собственная модель не применялась.",
    "Расчётная вероятность — собственная модель model-v1 (рейтинги команд по истории). Модель на проверке: "
    "на выбор исхода не влияет; на истории сама по себе рынок не превзошла.",
]


def express_payload(
    report_id: str,
    title: str,
    local_date: str,
    legs: list[dict[str, Any]],
    generated_at: datetime,
    stages: list[dict[str, Any]],
    change_history: list[dict[str, Any]],
    extra_limitations: list[str] | None = None,
) -> dict[str, Any]:
    from app.services.lifecycle import express_status  # циклический импорт

    from app.config import get_settings

    status, is_changed = express_status(legs)
    # события экспресса — котировки одной конторы, поэтому общий кэф — её собственное произведение
    total = float(total_odds([Decimal(str(leg["odds"])) for leg in legs]))
    active = [leg for leg in legs if leg.get("status") != "cancelled"] or legs
    bookmaker = book_key(active[0]["oddsQuote"]["bookmaker"]) if active else None
    totals = bookmaker_totals(legs, get_settings().odds_bookmakers, generated_at)
    top = best_total(totals, bookmaker)
    starts = sorted(leg["startTimeIso"] for leg in legs)
    recheck = min(
        datetime.fromisoformat(s.replace("Z", "+00:00")) for s in starts
    ) - timedelta(minutes=30)
    sources = sorted({(leg["oddsQuote"]["bookmaker"], leg["oddsQuote"].get("source") or "API-Sports") for leg in legs})
    providers = sorted({src for _, src in sources})
    urls = {"API-Sports": "https://api-sports.io", "Flashscore": "https://www.flashscorekz.com/"}
    return {
        "id": report_id,
        "title": title,
        "date": local_date,
        "totalOdds": total,
        "bookmaker": bookmaker,
        "bookmakerTotals": totals,
        "bestBookmaker": top["bookmaker"] if top else None,
        "calculatedProbabilityPct": None,
        "status": status,
        "isChanged": is_changed,
        "isDemo": False,
        "lastUpdatedIso": _iso(generated_at),
        "recheckScheduledIso": _iso(recheck),
        "summaryNote": f"{len(legs)} события из разных матчей; общий коэффициент {total:.2f}"
                       + (f" у {bookmaker}" if bookmaker else "") + ".",
        "analyticalConclusion": " ".join(
            f"{leg['participantA']} — {leg['participantB']}: {leg['outcomeText']}. "
            + (" ".join(p["text"] for p in leg["rationale"] if p["stance"] != "against") if leg.get("rationale")
               else leg_reasoning(leg)) for leg in legs
        ) + " " + METHOD_NOTE,
        "verificationStages": stages,
        "sources": [
            {"id": f"src-{p.lower()}", "name": p, "category": "Расписание, счёт, коэффициенты",
             "url": urls.get(p, ""), "updatedAt": _iso(generated_at), "reliability": "medium"} for p in providers
        ] + [
            {"id": f"src-bk-{b}", "name": b, "category": f"Коэффициенты ({src})", "url": urls.get(src, ""),
             "updatedAt": _iso(generated_at), "reliability": "medium"} for b, src in sources
        ],
        "limitations": LIMITATIONS + (extra_limitations or []),
        "changeHistory": change_history,
        "legs": legs,
        "method": METHOD,
    }


def initial_stages(legs: list[dict[str, Any]], generated_at: datetime, recheck_minutes: int) -> list[dict[str, Any]]:
    stages = [
        {"id": "st-select", "title": "Отбор событий по правилам и коэффициентам", "completedAt": _iso(generated_at),
         "status": "completed", "note": METHOD_NOTE},
        {"id": "st-prelim", "title": "Предварительный отчёт", "completedAt": _iso(generated_at), "status": "completed",
         "note": "Сформирован не позднее чем за 8 часов до начала каждого события."},
    ]
    # все события проверяются вместе — за recheck_minutes до самого раннего матча экспресса
    first = min((datetime.fromisoformat(l["startTimeIso"].replace("Z", "+00:00")) for l in legs), default=generated_at)
    for leg in legs:
        stages.append({
            "id": f"st-recheck-{leg['matchId']}",
            "title": f"Повторная проверка: {leg['participantA']} — {leg['participantB']}",
            "scheduledAt": _iso(first - timedelta(minutes=recheck_minutes)),
            "status": "scheduled",
            "note": "Перед первым матчем экспресса: актуальные коэффициенты, где доступно — официальный состав, свежие новости.",
        })
    return stages


# --- сохранение --------------------------------------------------------------


def save_version(
    db: Session, report: ExpressReport, payload: dict[str, Any], generated_at: datetime, change_reason: str | None
) -> ExpressReportVersion:
    """Новая неизменяемая версия; предыдущая сохраняется."""
    previous = report.versions[-1] if report.versions else None
    version = ExpressReportVersion(
        report=report,
        version=(previous.version + 1) if previous else 1,
        previous_version_id=previous.id if previous else None,
        generated_at=generated_at,
        status=payload["status"],
        is_changed=payload["isChanged"],
        total_odds=Decimal(str(payload["totalOdds"])),
        analysis_version=METHOD,
        change_reason=change_reason,
        payload=payload,
    )
    db.add(version)
    db.flush()
    for pos, leg in enumerate(payload["legs"], start=1):
        db.add(ExpressItem(version_id=version.id, match_id=leg["matchId"], position=pos,
                           odds=Decimal(str(leg["odds"])), status=leg["status"]))
    return version


def update_match_prediction(db: Session, match: Match, leg: dict[str, Any], report_type: str, generated_at: datetime) -> None:
    """Карточка матча показывает тот же исход и статус, что и экспресс."""
    payload = dict(match.payload)
    prev = payload.get("prediction") or {}
    history = list(prev.get("changeHistory") or [])
    if report_type == "recheck" and prev.get("outcomeText") not in (None, "Анализ не выполнен") and (
        prev.get("outcomeText") != leg["outcomeText"] or prev.get("odds") != leg["odds"]
    ):
        history.append({
            "id": f"ch-{match.id}-{len(history) + 1}", "changedAt": _iso(generated_at), "title": "Повторная проверка",
            "reason": leg.get("changeReason") or "Обновлены коэффициенты",
            "previousValue": f"{prev.get('outcomeText')} · {prev.get('odds')}", "newValue": f"{leg['outcomeText']} · {leg['odds']}",
        })
    report = {
        "type": report_type,
        "windowLabel": "Предварительный отчёт" if report_type == "preliminary" else "Повторная проверка",
        "generatedAt": _iso(generated_at),
        "predictedOutcome": leg["outcomeText"],
        "outcomeType": leg["outcomeType"],
        "gamePeriod": leg["gamePeriod"],
        "odds": leg["odds"],
        "calculatedProbabilityPct": leg.get("calculatedProbabilityPct"),
        "verdict": leg["outcomeText"],
        "summary": leg_reasoning(leg),
        "factors": [{"title": "Коэффициенты букмекеров", "explanation": leg_reasoning(leg),
                     "source": leg["oddsQuote"].get("source") or "API-Sports"}],
        "risks": LIMITATIONS[:1],
    }
    payload["prediction"] = {
        "outcomeText": leg["outcomeText"], "outcomeType": leg["outcomeType"], "gamePeriod": leg["gamePeriod"],
        "odds": leg["odds"], "calculatedProbabilityPct": leg.get("calculatedProbabilityPct"), "status": leg["status"], "isChanged": leg.get("isChanged", False),
        "generatedAt": _iso(generated_at), "recheckScheduledAt": None, "reasoning": leg_reasoning(leg),
        "limitations": " ".join(LIMITATIONS), "changeHistory": history, "changeReason": leg.get("changeReason"),
        "precheck": leg.get("precheck"), "modelCheck": leg.get("modelCheck"),
        "bookmaker": (leg.get("oddsQuote") or {}).get("bookmaker"),
        "rationale": leg.get("rationale") or [],
        # описание ИИ остаётся, пока исход тот же (новое объяснение перезапишет его)
        "story": prev.get("story") if (prev.get("story") or {}).get("outcomeText") == leg["outcomeText"] else None,
    }
    payload["predictionStatus"] = leg["status"]
    payload["analyticsAvailable"] = True
    payload["reports"] = {**(payload.get("reports") or {}), report_type: report}
    match.payload = payload


def _line(value: Any) -> str | None:
    try:
        return f"{float(value):.2f}" if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def precheck_candidates(db: Session, settings: Settings, candidates: list[Candidate], slots: int, now: datetime,
                        client: Any = None, smap: dict[tuple, dict[str, Any]] | None = None, fresh: bool = False,
                        slot_offset: int = 0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Проверяет события лучших комбинаций. При AI_PRECHECK_VETO снятое событие удаляется из пула, комбинации
    пересобираются; без него (по умолчанию) серьёзные доводы «против» — только предупреждение в событии.
    Список candidates изменяется на месте. Возвращает (проверки по matchId, снятые события)."""
    from app.services.pick_check import check_candidate, leg_precheck

    checks: dict[str, Any] = {}
    rejected: list[dict[str, Any]] = []
    if not settings.ai_precheck_enabled or slots <= 0:
        return checks, rejected
    ai_left = settings.ai_precheck_max_per_build
    while True:
        pending = [c for combo in choose_expresses(candidates, settings, now=now, smap=smap, slot_offset=slot_offset)[:slots]
                   for c in combo if ckey(c) not in checks]
        if not pending:
            return checks, rejected
        for c in pending:
            p = c.match.payload
            outcome = outcome_text(c.quote.market, c.quote.period, c.quote.side, c.quote.line,
                                   p["participantA"], p["participantB"], c.match.sport)
            row = check_candidate(db, settings, c.match, c.quote, f"{outcome} ({PERIOD_LABELS.get(c.quote.period, '')})",
                                  use_ai=ai_left > 0, client=client, now=now, fresh=fresh)
            if row.input_tokens:
                ai_left -= 1
            checks[ckey(c)] = row
            if row.verdict == "veto" and getattr(settings, "ai_precheck_veto", False):
                # из пула убирается матч (у события в комбинации — котировка выбранной конторы)
                candidates[:] = [x for x in candidates if x.match.id != c.match.id]
                rejected.append({"matchId": c.match.id, "participantA": p["participantA"], "participantB": p["participantB"],
                                 "outcomeText": outcome, "odds": float(c.odds), "reasons": row.reasons,
                                 "precheck": leg_precheck(row)})


def _use_experts(settings: Settings) -> bool:
    return bool(getattr(settings, "express_experts_enabled", False))


def experts_stage(legs: list[dict[str, Any]], rejected: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    with_opinions = sum(1 for leg in legs if leg.get("experts"))
    supported = sum(1 for leg in legs if (leg.get("experts") or {}).get("stance") == "for")
    note = (f"Мнения экспертов (сайты прогнозов, видеопрогнозы, вывод ИИ) есть у {with_opinions} из {len(legs)} событий, "
            f"поддерживают — {supported}; снято из-за мнений против: {len(rejected)}.")
    return {"id": "st-experts", "title": "Мнения экспертов", "completedAt": _iso(now), "status": "completed", "note": note}


def _shadow_leg(c: Candidate) -> dict[str, Any]:
    return {"matchId": c.match.id, "market": c.quote.market, "period": c.quote.period, "side": c.quote.side,
            "line": float(c.quote.line) if c.quote.line is not None else None, "odds": float(c.odds),
            "bookmaker": c.quote.bookmaker, "probability": round(c.probability, 4),
            "marketProbability": round(c.view.median, 4), "sport": getattr(c.match, "sport", None)}


def shadow_variants(unfiltered: list[Candidate], candidates: list[Candidate], settings: Settings, now: datetime,
                    smap: dict, before: int, slots: int, vetoed: set[str] | None = None,
                    wide: tuple[list[Candidate], dict] | None = None) -> dict[str, list[list[dict[str, Any]]]]:
    """Теневые варианты отбора на тех же ценах (не публикуются, хранятся в отчёте как payload.shadow и в журнале
    сборки) — для честного сравнения через 2–3 недели (11.12.2026, предложение Codex): «сначала поддержка
    экспертов» у №1, «статистика только предупреждает» (без фильтра); с 13.12 — «оба события от 55%» (both55);
    с 25.12 — «все исходы матча» (allOutcomes: wide — исходы и мнения о них) и «снять при серьёзных новостях»
    (vetoNews: vetoed — матчи с серьёзными доводами против; None — новости не проверялись, пустой список — пары нет)."""
    def copy(**kw: Any) -> Any:
        return (settings.model_copy(update=kw) if hasattr(settings, "model_copy") else SimpleNamespace(**{**vars(settings), **kw}))

    out: dict[str, list[list[dict[str, Any]]]] = {}
    try:
        out["supportFirst"] = [[_shadow_leg(c) for c in combo] for combo in choose_expresses(
            candidates, copy(express_probability_first=False), now=now, smap=smap, slot_offset=before)[:slots]]
        out["statsWarnOnly"] = [[_shadow_leg(c) for c in combo] for combo in choose_expresses(
            unfiltered, settings, now=now, smap=smap, slot_offset=before)[:slots]]
        out["both55"] = [[_shadow_leg(c) for c in combo] for combo in choose_expresses(
            candidates, settings, now=now, smap=smap, slot_offset=before, min_leg_prob=0.55)[:slots]]
        if getattr(settings, "express_deprioritized_sports", None):  # 21.12.2026: как было бы с футболом наравне
            out["footballEqual"] = [[_shadow_leg(c) for c in combo] for combo in choose_expresses(
                candidates, copy(express_deprioritized_sports=[]), now=now, smap=smap, slot_offset=before)[:slots]]
        if vetoed is not None:
            combos = choose_expresses([c for c in candidates if c.match.id not in vetoed], settings, now=now, smap=smap,
                                      slot_offset=before)[:slots]
            out["vetoNews"] = [[_shadow_leg(c) for c in combo] for combo in combos] + [[]] * (slots - len(combos))
        if wide is not None:
            pool, wide_smap = wide
            out["allOutcomes"] = [[_shadow_leg(c) for c in combo] for combo in choose_expresses(
                wide_pool(pool, settings, before, now), settings, now=now, smap=wide_smap, slot_offset=before)[:slots]]
    except Exception as exc:  # noqa: BLE001 — теневой расчёт не должен мешать сборке
        log.warning("теневые варианты: %s", exc)
    return out


def stats_stage(rejected: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    names = "; ".join(f"{r['participantA']} — {r['participantB']}: {r['outcomeText']}" for r in rejected[:5])
    note = (f"Не взяты исходы, против которых статистика команд по линии ставки (голы или очки против тотала, разница против форы): {len(rejected)}"
            + (f" — {names}" if names else "") + ".")
    return {"id": "st-stats", "title": "Проверка статистикой", "completedAt": _iso(now), "status": "completed", "note": note}


def precheck_stage(legs: list[dict[str, Any]], rejected: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    ai = sum(1 for leg in legs if (leg.get("precheck") or {}).get("aiUsed"))
    warned = sum(1 for leg in legs if (leg.get("precheck") or {}).get("verdict") == "veto")
    note = (f"Проверено событий: {len(legs) + len(rejected)}, снято: {len(rejected)}. "
            + (f"Серьёзные доводы против (событие оставлено, только предупреждение): {warned}. " if warned else "")
            + f"ИИ искал сведения в интернете для {ai + sum(1 for r in rejected if r['precheck']['aiUsed'])} из них; "
            "факты принимаются только со ссылкой на открытую страницу.")
    return {"id": "st-precheck", "title": "Проверка новостей, составов, отдыха и погоды", "completedAt": _iso(now),
            "status": "completed", "note": note}


def build_expresses(db: Session, settings: Settings, local_date: str, now: datetime | None = None,
                    client: Any = None, stats: dict[str, int] | None = None, replace: bool = False,
                    only: str | None = None, fresh: bool = False,
                    refresh: Any = None, prefetch: Any = None) -> list[ExpressReport]:
    """Собирает недостающие экспрессы на дату по уже загруженным коэффициентам. stats (если передан) получает
    статистику отбора по шагам — для оповещения о дне без экспрессов и журнала сборки (sync_runs.details).
    prefetch — дозапрос контор для матчей, которым до правила числа контор не хватает одной (short_of_books).
    replace=True — пересборка дня по текущим правилам: экспрессы бота получают новую версию с новыми событиями
    (прежние версии сохраняются); правило «за 8 часов» считается от первой сборки, матч — не раньше чем через час."""
    now = now or utcnow()
    tz = ZoneInfo(settings.timezone_default)
    existing = sorted((r for r in db.scalars(select(ExpressReport).where(ExpressReport.date == local_date,
                                                                          ExpressReport.is_demo.is_(False)))
                       if not r.id.startswith("my-")), key=lambda r: r.id)  # свои экспрессы не занимают места бота
    if replace:
        started = {leg["matchId"] for r in existing for leg in r.versions[-1].payload["legs"]
                   if _utc(datetime.fromisoformat(leg["startTimeIso"].replace("Z", "+00:00"))) <= now}
        targets = [r for r in existing if not any(leg["matchId"] in started for leg in r.versions[-1].payload["legs"])]
        if only:  # пересобрать один экспресс; остальные остаются как есть и занимают свои матчи
            targets = [r for r in targets if r.id == only]
        slots, used = settings.express_max_per_day - (len(existing) - len(targets)), {m for r in existing if r not in targets for v in r.versions for m in
                                     (i.match_id for i in v.items)}
        first = min((_utc(r.versions[0].generated_at) for r in existing if r.versions), default=now)
        earliest = max(first + timedelta(hours=settings.express_min_lead_hours), now + timedelta(hours=1))
    else:
        targets = []
        slots = settings.express_max_per_day - len(existing)
        used = {item.match_id for r in existing for v in r.versions for item in v.items}
        earliest = now + timedelta(hours=settings.express_min_lead_hours)
    if slots <= 0:
        return []

    matches = [
        m for m in db.scalars(select(Match).where(Match.date == local_date, Match.is_demo.is_(False), Match.status == "upcoming"))
        if _utc(m.start_time) >= earliest and m.id not in used
    ]
    from app.services import sharp

    quotes = {m.id: latest_quotes(db, m.id) for m in matches}
    if stats is not None:
        stats.update(rules=rules_snapshot(settings), slotOffset=len(existing) - len(targets) if replace else len(existing),
                     slots=slots, matchesBySport=dict(Counter(m.sport for m in matches)))
    if prefetch is not None and matches:
        short = short_of_books(matches, quotes, settings)
        got = 0
        if short:
            try:
                got = prefetch(short)
            except Exception as exc:  # noqa: BLE001 — без дозапроса отбор идёт по тем кэфам, что есть
                log.warning("дозапрос контор перед сборкой: %s", exc)
            for m in short:
                quotes[m.id] = latest_quotes(db, m.id)
        if stats is not None:
            stats.update(shortOfBooks=len(short), prefetched=got,
                         stillShort=len(short_of_books(short, quotes, settings)) if short else 0)
    try:  # цены Pinnacle/бирж для турниров, где есть кэфы наших контор (в пределах лимита кредитов)
        sharp_info = sharp.ensure(db, settings, [m for m in matches if quotes[m.id]], now)
    except Exception as exc:  # noqa: BLE001 — без цен Pinnacle сборка идёт как раньше
        log.warning("Pinnacle (The Odds API): %s", exc)
        sharp_info = {"error": str(exc)[:200]}
    if stats is not None:
        stats["sharp"] = sharp_info
    use_experts = _use_experts(settings)

    def collect() -> tuple[list[Candidate], dict, list, list, list[Candidate]]:
        cands = [c for m in matches if (c := best_candidate(m, quotes[m.id], settings))]
        if use_experts:
            cands += expert_candidates(db, matches, quotes, settings, {ckey(c) for c in cands})
        sm = experts_map(db, cands, settings) if use_experts else {}
        er = experts_filter(cands, sm) if use_experts else []
        unfiltered = list(cands)  # до фильтра статистики — для теневого варианта
        sr = stats_filter(cands, settings)
        return cands, sm, er, sr, unfiltered

    def collect_wide() -> tuple[list[Candidate], dict]:
        """Все допустимые исходы каждого матча — только для теневого варианта, те же фильтры."""
        cands = [c for m in matches for c in match_candidates(m, quotes[m.id], settings)]
        sm = experts_map(db, cands, settings) if use_experts else {}
        if use_experts:
            experts_filter(cands, sm)
        stats_filter(cands, settings)
        return cands, sm

    refreshed_ids: set[str] = set()
    candidates, smap, experts_rejected, stats_rejected, unfiltered = collect()
    if stats is not None:
        stats.update(matches=len(matches), candidates=len(candidates))
    before = len(existing) - len(targets) if replace else len(existing)  # номер первого собираемого экспресса дня
    if refresh is not None and candidates:
        # Сборка в два прохода (11.12.2026, исследование Codex: в 6 из 14 сборок лучшая пара держалась на цене
        # старше часа): кэфы матчей 2–3 лучших пар запрашиваются заново, отбор повторяется по свежим ценам
        wide = (settings.model_copy(update={"express_max_per_day": slots + 2}) if hasattr(settings, "model_copy")
                else SimpleNamespace(**{**vars(settings), "express_max_per_day": slots + 2}))
        top = choose_expresses(candidates, wide, now=None, smap=smap, slot_offset=before)
        top_ids = list(dict.fromkeys(c.match.id for combo in top for c in combo))
        if top_ids:
            try:
                refreshed = refresh([m for m in matches if m.id in top_ids])
            except Exception as exc:  # noqa: BLE001 — без обновления отбор идёт по прежним ценам (с проверкой возраста)
                log.warning("обновление кэфов перед сборкой: %s", exc)
                refreshed = 0
            if stats is not None:
                stats["refreshed"] = refreshed
            refreshed_ids = set(top_ids)
            for mid in top_ids:
                quotes[mid] = latest_quotes(db, mid)
            candidates, smap, experts_rejected, stats_rejected, unfiltered = collect()
    if stats is not None:
        stats["statsRejected"] = len(stats_rejected)
    checks, rejected = precheck_candidates(db, settings, candidates, slots, now, client=client, smap=smap,
                                          fresh=fresh, slot_offset=before)
    combos = choose_expresses(candidates, settings, now=now, smap=smap, slot_offset=before)[:slots]
    slot_of = {id(c): before + i for i, c in enumerate(combos)}  # номер экспресса дня, под который подобран порог
    wide = None
    try:  # теневой вариант «все исходы матча»: опубликованная пара уже выбрана, на неё это не влияет
        wide = collect_wide()
        if refresh is not None:  # цены его лучшей пары — такие же свежие, как у опубликованной
            pair = choose_expresses(wide_pool(wide[0], settings, before, None), settings, smap=wide[1], slot_offset=before)[:slots]
            ids = {c.match.id for combo in pair for c in combo} - refreshed_ids
            if ids:
                refresh([m for m in matches if m.id in ids])
                for mid in ids:
                    quotes[mid] = latest_quotes(db, mid)
                wide = collect_wide()
    except Exception as exc:  # noqa: BLE001 — теневой расчёт не должен мешать сборке
        log.warning("теневой вариант «все исходы»: %s", exc)
    vetoed = {key[0] for key, row in checks.items() if row.verdict == "veto"} if checks else None
    shadow = shadow_variants(unfiltered, candidates, settings, now, smap, before, slots, vetoed, wide)
    if stats is not None:  # журнал попытки — и для дней без опубликованного экспресса
        stats.update(
            candidates=len(candidates), candidatesBySport=dict(Counter(c.match.sport for c in candidates)),
            expertCandidates=sum(1 for c in candidates if c.origin == "experts"), expertsRejected=len(experts_rejected),
            precheckRejected=len(rejected),
            noValueBook=sum(1 for c in candidates if not any(value_ok(c, q, settings) for q in c.compare)),
            combos=[[_shadow_leg(c) for c in combo] for combo in combos], shadow=shadow)
    if use_experts and getattr(settings, "express_second_requires_support", False):
        # один экспресс бот даёт всегда; второй и дальше — только надёжный: каждое событие поддерживают эксперты
        combos = [combo for n, combo in enumerate(combos)
                  if before + n == 0 or all(smap.get(ckey(c), {}).get("stance") == "for" for c in combo)]
        if stats is not None:
            stats["unsupported"] = slots - len(combos)
    try:
        model_preds = model_v1.predictions_for(db, [c.match for combo in combos for c in combo])
    except Exception:  # noqa: BLE001 — модель в режиме наблюдения не должна мешать сборке
        model_preds = {}

    def sig_combo(combo: list[Candidate]) -> list[tuple]:
        return sorted((c.match.id, c.quote.market, c.quote.period, c.quote.side, _line(c.quote.line)) for c in combo)

    def sig_report(report: ExpressReport) -> list[tuple]:
        return sorted((l["matchId"], (l.get("selection") or {}).get("market"), (l.get("selection") or {}).get("period"),
                       (l.get("selection") or {}).get("side"), _line((l.get("selection") or {}).get("line")))
                      for l in report.versions[-1].payload["legs"])

    # Пересборка: экспресс с тем же составом остаётся на своём номере (заказчик мог уже поставить его),
    # остальные комбинации занимают оставшиеся места по порядку
    kept = {i: t for i, t in enumerate(targets) for combo in combos if sig_report(t) == sig_combo(combo)}
    combos = [c for c in combos if not any(sig_combo(c) == sig_report(t) for t in kept.values())]
    targets = [t for i, t in enumerate(targets) if i not in kept]
    created = []
    for n, combo in enumerate(combos):
        comps = {c.id: c for c in db.scalars(select(Competition).where(Competition.id.in_([x.match.competition_id for x in combo])))}
        legs = [leg_payload(c, comps[c.match.competition_id], "preliminary", at=now) for c in combo]
        for c, leg in zip(combo, legs):
            if ckey(c) in checks:
                leg["precheck"] = leg_precheck(checks[ckey(c)])
            if ckey(c) in smap:
                leg["experts"] = smap[ckey(c)]
            mc = model_v1.leg_check(model_preds.get(c.match.id), c.quote.market, c.quote.period, c.quote.side,
                                    c.quote.line, c.probability)
            if mc:  # режим наблюдения: вероятность модели показывается, на отбор не влияет
                leg["modelCheck"] = mc
                leg["calculatedProbabilityPct"] = mc["modelPct"]
        from app.services import rationale

        from app.services import travel

        # домашние города команд для перелётов: один запрос ИИ на экспресс, только недостающие (своя сессия БД)
        travel.ensure_places_isolated(settings, travel.needed_teams(db, legs))
        rationale.attach(db, legs)  # «почему этот исход» — после проверки новостей, чтобы учесть её факты
        new_value = f"Общий кэф {float(total_odds(combo)):.2f} у {book_key(combo[0].quote.bookmaker)} · Предварительный"
        if n < len(targets):
            report = targets[n]
            prev = report.versions[-1].payload
            history = list(prev.get("changeHistory") or []) + [{
                "id": f"{report.id}-v{len(report.versions) + 1}", "changedAt": _iso(now),
                "title": "Экспресс пересобран по новым правилам",
                "reason": "Учтены мнения экспертов: сайты прогнозов, видеопрогнозы и вывод ИИ по ним. " + METHOD_NOTE,
                "previousValue": " · ".join(f"{l['participantA']} — {l['participantB']}: {l['outcomeText']}"
                                            for l in prev["legs"]) + f" (общий кэф {prev['totalOdds']:.2f})",
                "newValue": new_value}]
            reason = "Пересборка по новым правилам (мнения экспертов)"
        else:
            index = len(existing) + 1 + (n - len(targets))
            while db.get(ExpressReport, f"exp-{local_date}-{index}") is not None:
                index += 1
            report = ExpressReport(id=f"exp-{local_date}-{index}", date=local_date, title=f"Экспресс №{index}", is_demo=False)
            db.add(report)
            history = [{"id": f"{report.id}-v1", "changedAt": _iso(now), "title": "Сформирован предварительный экспресс",
                        "reason": METHOD_NOTE, "newValue": new_value}]
            reason = None
        payload = express_payload(report.id, report.title, local_date, legs, now,
                                  initial_stages(legs, now, settings.recheck_minutes), history)
        slot = slot_of.get(id(combo), before + n)
        if shadow:
            payload["shadow"] = {k: v[slot - before] for k, v in shadow.items() if slot - before < len(v)}
        payload["buildMinTotal"] = build_threshold(payload["totalOdds"], settings, slot_of.get(id(combo), before + n))
        if checks:
            payload["verificationStages"].insert(1, precheck_stage(legs, rejected, now))
        if use_experts:
            payload["verificationStages"].insert(2 if checks else 1, experts_stage(legs, experts_rejected, now))
        if stats_rejected:
            payload["verificationStages"].insert(1, stats_stage(stats_rejected, now))
        if checks or experts_rejected or stats_rejected:
            payload["rejectedCandidates"] = experts_rejected + stats_rejected + rejected
        save_version(db, report, payload, now, reason)
        for c, leg in zip(combo, legs):
            update_match_prediction(db, c.match, leg, "preliminary", now)
        created.append(report)
    db.commit()
    _ = tz
    return created
