"""Коэффициенты: загрузка, хранение снимков, рыночная оценка вероятности.

Рыночная вероятность — это вероятность, заложенная в коэффициенты букмекеров
после удаления маржи. Это факт о рынке, а не прогноз модели: поле
calculatedProbabilityPct остаётся пустым до проверенной модели (раздел 8 ТЗ).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Match, OddsSnapshot, ProviderMatchLink, SyncRun, utcnow
from app.providers.api_sports import PROVIDER, ApiSportsClient
from app.providers.api_sports_odds import NormalizedOdd, canonical_bookmaker, normalize_odds
from app.providers.base import ProviderError, QuotaExceeded

QuoteKey = tuple[str, str, str, str, Decimal | None]  # bookmaker, market, period, side, line


@dataclass(frozen=True)
class Quote:
    bookmaker: str
    market: str
    period: str
    side: str
    line: Decimal | None
    value: Decimal
    selectable: bool
    fetched_at: datetime
    source_updated_at: datetime | None
    provider_label: str
    provider: str = PROVIDER


SOURCE_LABELS = {"api-sports": "API-Sports", "flashscore": "Flashscore", "olimpbet": "Olimpbet", "winline": "Winline"}


def source_label(provider: str) -> str:
    return SOURCE_LABELS.get(provider, provider)


def is_preferred(bookmaker: str, preferred: list[str]) -> bool:
    """«1xBet.kz» (Flashscore) — региональная версия 1xBet из настройки ODDS_BOOKMAKERS."""
    return bookmaker in preferred or bookmaker.split(".")[0] in preferred


def store_odds(db: Session, match_id: str, odds: list[NormalizedOdd], fetched_at: datetime, provider: str = PROVIDER) -> int:
    """Новая строка только если значение изменилось относительно последнего снимка."""
    latest: dict[tuple[str, str, str], Decimal] = {}
    for snap in db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == match_id).order_by(OddsSnapshot.id)):
        latest[(snap.bookmaker, snap.provider_bet_id, snap.provider_label)] = Decimal(snap.value)
    inserted = 0
    for o in odds:
        bookmaker = canonical_bookmaker(o.bookmaker)
        key = (bookmaker, o.provider_bet_id, o.provider_label)
        if latest.get(key) == o.value:
            continue
        db.add(OddsSnapshot(
            match_id=match_id, provider=provider, bookmaker=bookmaker, market=o.market, period=o.period,
            side=o.side, line=o.line, value=o.value, provider_bet_id=o.provider_bet_id,
            provider_label=o.provider_label, source_updated_at=o.source_updated_at, fetched_at=fetched_at,
        ))
        latest[key] = o.value
        inserted += 1
    return inserted


def last_fetch_time(db: Session, match_id: str) -> datetime | None:
    run = _last_ok_run(db, match_id)
    return run.finished_at if run else None


def fetch_match_odds(db: Session, client: ApiSportsClient, match: Match) -> SyncRun:
    """1 запрос. Журнал фиксирует и пустой ответ (коэффициентов у поставщика нет)."""
    link = db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.match_id == match.id, ProviderMatchLink.provider == PROVIDER))
    run = SyncRun(provider=PROVIDER, sport=match.sport, kind="odds", params={"matchId": match.id})
    db.add(run)
    if link is None:
        run.status, run.error, run.finished_at = "skipped", "Нет внешнего ID матча", utcnow()
        db.commit()
        return run
    before = client.requests_made
    try:
        item = client.odds_for_game(link.external_id)
    except QuotaExceeded as exc:
        run.status, run.error = "skipped", str(exc)
    except ProviderError as exc:
        run.status, run.error = "error", str(exc)
    else:
        fetched_at = utcnow()
        odds = normalize_odds(item, match.sport) if item else []
        run.items_received = len(odds)
        run.items_saved = store_odds(db, match.id, odds, fetched_at)
        run.status = "ok"
        run.details = {"empty": not odds}
        record_presence(run, odds)
    run.requests_made = client.requests_made - before
    run.quota_remaining = client.remaining_today
    run.finished_at = utcnow()
    db.commit()
    return run


# Дополнительные поставщики: их котировки объединяются с основным источником матча, а не заменяют его
SUPPLEMENT_PROVIDERS = ("olimpbet", "winline")


def _last_ok_run(db: Session, match_id: str, provider: str | None = None) -> SyncRun | None:
    """Последнее успешное получение коэффициентов: основного источника (provider=None) или указанного."""
    q = select(SyncRun).where(SyncRun.kind == "odds", SyncRun.status == "ok",
                              SyncRun.params["matchId"].as_string() == match_id)
    q = q.where(SyncRun.provider == provider) if provider else q.where(SyncRun.provider.notin_(SUPPLEMENT_PROVIDERS))
    return db.scalar(q.order_by(SyncRun.id.desc()).limit(1))


def latest_quotes(db: Session, match_id: str) -> list[Quote]:
    """Актуальные котировки из последнего успешного получения.
    Котировки, которых не было в последнем ответе, считаются снятыми с линии.
    Только конторы из ODDS_ALLOWED_BOOKMAKERS (1xBet, Winline, Olimpbet): остальные не участвуют ни в оценке, ни в показе."""
    from app.config import get_settings
    from app.providers.api_sports_odds import MARKETS
    from app.services.flashscore_odds import PROVIDER as FS, is_selectable

    match = db.get(Match, match_id)
    runs = [r for r in [_last_ok_run(db, match_id)] + [_last_ok_run(db, match_id, p) for p in SUPPLEMENT_PROVIDERS] if r]
    if not runs or match is None:
        return []
    present: dict[tuple, SyncRun] = {}
    for run in runs:
        for k in (run.details or {}).get("present", []):
            present[tuple(k)] = run
    latest: dict[tuple[str, str, str], OddsSnapshot] = {}
    for snap in db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == match_id).order_by(OddsSnapshot.id)):
        latest[(snap.bookmaker, snap.provider_bet_id, snap.provider_label)] = snap
    result = []
    settings = get_settings()
    for key, snap in latest.items():
        run = present.get(key)
        if run is None or not settings.bookmaker_allowed(snap.bookmaker):
            continue
        if snap.provider == FS:
            selectable = is_selectable(snap.provider_bet_id)
        elif snap.provider in SUPPLEMENT_PROVIDERS:
            selectable = True  # переводятся только рынки, допустимые для экспресса
        else:
            definition = MARKETS.get(match.sport, {}).get(snap.provider_bet_id)
            selectable = definition.selectable if definition else False
        result.append(Quote(
            bookmaker=snap.bookmaker, market=snap.market, period=snap.period, side=snap.side,
            line=Decimal(snap.line) if snap.line is not None else None, value=Decimal(snap.value),
            selectable=selectable,
            fetched_at=run.finished_at or snap.fetched_at, source_updated_at=snap.source_updated_at,
            provider_label=snap.provider_label, provider=snap.provider,
        ))
    return result


def record_presence(run: SyncRun, odds: list[NormalizedOdd]) -> None:
    run.details = {**(run.details or {}), "present": [[canonical_bookmaker(o.bookmaker), o.provider_bet_id, o.provider_label] for o in odds]}


# --- рыночная оценка -------------------------------------------------------


def _group_key(q: Quote) -> tuple:
    """Взаимоисключающие исходы одного рынка у одного букмекера."""
    if q.market == "win":
        return (q.bookmaker, q.market, q.period)
    if q.market == "handicap":
        # Home -1.5 образует пару с Away +1.5
        signed = q.line if q.side == "home" else (-q.line if q.line is not None else None)
        return (q.bookmaker, q.market, q.period, signed)
    if q.market == "individual_total":
        return (q.bookmaker, q.market, q.period, q.side.split("_")[0], q.line)
    return (q.bookmaker, q.market, q.period, q.line)


def fair_probabilities(quotes: list[Quote]) -> dict[QuoteKey, float]:
    """Вероятность без маржи для каждой котировки (нормировка 1/коэф. внутри рынка)."""
    groups: dict[tuple, list[Quote]] = {}
    for q in quotes:
        groups.setdefault(_group_key(q), []).append(q)
    result: dict[QuoteKey, float] = {}
    for group in groups.values():
        # Исход в основное время (футбол, хоккей) — три исхода с ничьей; остальное — два.
        # Неполный рынок пропускается, а не нормируется как двухисходный.
        three_way = group[0].market == "win" and group[0].period == "regular_time"
        expected = 3 if three_way else 2
        if len(group) != expected:
            continue  # неполный рынок — маржу корректно не убрать
        inv = [1 / float(q.value) for q in group]
        total = sum(inv)
        for q, p in zip(group, inv):
            result[(q.bookmaker, q.market, q.period, q.side, q.line)] = p / total
    return result


@dataclass(frozen=True)
class MarketView:
    """Рыночная картина одного исхода по всем букмекерам."""

    market: str
    period: str
    side: str
    line: Decimal | None
    probs: list[float]  # вероятность без маржи у каждого букмекера

    @property
    def bookmakers(self) -> int:
        return len(self.probs)

    @property
    def median(self) -> float:
        return statistics.median(self.probs)

    @property
    def spread(self) -> float:
        return max(self.probs) - min(self.probs)


def consensus(quotes: list[Quote]) -> dict[tuple[str, str, str, Decimal | None], MarketView]:
    fair = fair_probabilities(quotes)
    views: dict[tuple[str, str, str, Decimal | None], list[float]] = {}
    for (_bk, market, period, side, line), p in fair.items():
        views.setdefault((market, period, side, line), []).append(p)
    return {k: MarketView(k[0], k[1], k[2], k[3], v) for k, v in views.items()}


def is_fresh(fetched_at: datetime | None, now: datetime, max_age: timedelta) -> bool:
    if fetched_at is None:
        return False
    if fetched_at.tzinfo is None:
        from datetime import timezone

        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return now - fetched_at <= max_age


# --- таблица текущих коэффициентов (вкладка «Коэффициенты») -----------------------------------

MARKET_TITLES = {"win": "Исход", "total": "Тотал", "handicap": "Фора", "individual_total": "Индивидуальный тотал",
                 "btts": "Обе забьют"}
PERIOD_ORDER = ["regular_time", "match", "match_games", "match_points", "match_sets", "first_half", "second_half",
                "first_period", "first_quarter"]
MARKET_ORDER = ["win", "handicap", "total", "individual_total", "btts"]


def _row_label(market: str, side: str, line: Decimal | None, home: str, away: str) -> str:
    def fmt(x: Decimal, signed: bool = False) -> str:
        s = format(x.normalize(), "f")
        return f"+{s}" if signed and x > 0 else s

    if market == "win":
        return {"home": f"П1 · {home}", "draw": "Ничья", "away": f"П2 · {away}"}.get(side, side)
    if market == "total" and line is not None:
        return f"{'Больше' if side == 'over' else 'Меньше'} {fmt(line)}"
    if market == "handicap" and line is not None:
        return f"{home if side == 'home' else away} ({fmt(line, signed=True)})"
    if market == "btts":
        return {"yes": "Да", "no": "Нет"}.get(side, side)
    if market == "individual_total" and line is not None and "_" in side:
        team, dirn = side.split("_", 1)
        return f"{home if team == 'home' else away}: {'больше' if dirn == 'over' else 'меньше'} {fmt(line)}"
    return f"{side} {fmt(line) if line is not None else ''}".strip()


def odds_table(db: Session, match: Match) -> dict[str, Any]:
    """Все текущие котировки последнего ответа источника: рынок × период → строки исходов × букмекеры.
    Только данные источника; линии без пары и неактивные котировки уже отброшены latest_quotes."""
    from app.providers.api_sports_odds import PERIOD_LABELS

    quotes = latest_quotes(db, match.id)
    if not quotes:
        return {"available": False, "markets": [], "bookmakers": [],
                "note": "Коэффициенты по матчу ещё не получены."}
    p = match.payload
    home, away = p.get("participantA") or "Хозяева", p.get("participantB") or "Гости"
    books = sorted({q.bookmaker for q in quotes}, key=lambda b: (not b.lower().startswith("1xbet"), b))
    groups: dict[tuple[str, str], dict[tuple[str, Any], dict[str, Any]]] = {}
    for q in quotes:
        rows = groups.setdefault((q.market, q.period), {})
        key = (q.side, q.line)
        row = rows.setdefault(key, {"side": q.side, "line": float(q.line) if q.line is not None else None,
                                    "label": _row_label(q.market, q.side, q.line, home, away), "quotes": {},
                                    "selectable": False})
        row["quotes"][q.bookmaker] = float(q.value)
        row["selectable"] = row["selectable"] or q.selectable
    side_order = {"home": 0, "draw": 1, "away": 2, "over": 0, "under": 1, "yes": 0, "no": 1,
                  "home_over": 0, "home_under": 1, "away_over": 2, "away_under": 3}
    markets = []
    for (market, period), rows in groups.items():
        items = sorted(rows.values(), key=lambda r: ((r["line"] if r["line"] is not None else 0)
                                                     * (-1 if market == "handicap" and r["side"] == "away" else 1),
                                                     side_order.get(r["side"], 9)))
        markets.append({"id": f"{market}:{period}", "market": market, "period": period,
                        "title": f"{MARKET_TITLES.get(market, market)} · {PERIOD_LABELS.get(period, period)}",
                        "rows": items})
    markets.sort(key=lambda m: (PERIOD_ORDER.index(m["period"]) if m["period"] in PERIOD_ORDER else 99,
                                MARKET_ORDER.index(m["market"]) if m["market"] in MARKET_ORDER else 99))
    fetched = max(q.fetched_at for q in quotes)
    providers = sorted({SOURCE_LABELS.get(q.provider, q.provider) for q in quotes})
    return {"available": True, "bookmakers": books, "markets": markets,
            "fetchedAt": (fetched if fetched.tzinfo else fetched.replace(tzinfo=timezone.utc)).isoformat(),
            "source": ", ".join(providers)}
