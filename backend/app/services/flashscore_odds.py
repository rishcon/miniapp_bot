"""Коэффициенты Flashscore → общие снимки odds_snapshots (provider="flashscore").

Зачем: market-v1 (сборка экспрессов), повторная проверка и вкладка «Коэффициенты» работают по
odds_snapshots. Копия в общем формате позволяет использовать их для футбола без отдельной логики.
Сырые значения остаются в odds_open_latest (по строке при каждом изменении).

Соглашения (сверены с итогами матчей, см. тест test_flashscore_odds_settle_like_provider):
- HOME_DRAW_AWAY → win: home | draw | away;
- ASIAN_HANDICAP → handicap: линия Flashscore указана с позиции участника, на которого ставка, —
  это и есть нормализованная «фактическая фора выбранной стороны», переворачивать не нужно
  (у API-Sports наоборот — линия с позиции хозяев, переворот делается в api_sports_odds);
- OVER_UNDER → total: over | under.
В экспрессы берутся только рынки на всё основное время (FULL_TIME): расчёт таймов не согласован.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Match, SyncRun
from app.models.football import FootballMatch, OddsOpenLatest
from app.providers.api_sports_odds import NormalizedOdd

PROVIDER = "flashscore"
SOURCE_LABEL = "Flashscore"

MARKETS = {"HOME_DRAW_AWAY": ("win", "1x2"), "ASIAN_HANDICAP": ("handicap", "ah"), "OVER_UNDER": ("total", "ou")}
# FULL_TIME — основное время: в футболе 90 минут, в хоккее 60 минут без овертайма и буллитов
# (проверено 01.12.2026 на матчах с овертаймом: ничья 1X2 выиграла, «чёт/нечет» — по основному времени).
SCOPES = {"FULL_TIME": ("regular_time", "ft"), "FIRST_HALF": ("first_half", "1h"), "SECOND_HALF": ("second_half", "2h"),
          "FIRST_PERIOD": ("first_period", "1p")}
SIDES = {"win": {"home", "draw", "away"}, "handicap": {"home", "away"}, "total": {"over", "under"}}
SELECTABLE_SCOPES = {"ft"}


def bet_id(market: str, scope: str) -> str | None:
    m, s = MARKETS.get(market), SCOPES.get(scope)
    return f"fs:{m[1]}:{s[1]}" if m and s else None


def is_selectable(provider_bet_id: str) -> bool:
    parts = provider_bet_id.split(":")
    return len(parts) == 3 and parts[0] == "fs" and parts[2] in SELECTABLE_SCOPES


def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(round(float(v), 3))).normalize() + 0
    except (InvalidOperation, ValueError):
        return None


def _key(r: OddsOpenLatest) -> tuple[Any, ...]:
    return (r.bookmaker_id, r.market, r.scope, r.selection, None if r.line is None else round(float(r.line), 3))


def presence_key(bookmaker_id: Any, market: str, scope: str, selection: str, line: Any) -> list[Any]:
    return [bookmaker_id, market, scope, selection, None if line is None else round(float(line), 3)]


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalize_row(r: OddsOpenLatest) -> NormalizedOdd | None:
    pid = bet_id(r.market, r.scope)
    if pid is None or not r.bookmaker:
        return None
    market, _ = MARKETS[r.market]
    period, _ = SCOPES[r.scope]
    side = r.selection
    if side not in SIDES[market]:
        return None
    line = _dec(r.line)
    if market == "win":
        line = None
    elif line is None:
        return None
    value = _dec(r.latest)
    if value is None or value <= 1:
        return None
    label = side if line is None else f"{side} {format(line, 'f')}"
    return NormalizedOdd(bookmaker=r.bookmaker, provider_bet_id=pid, provider_label=label, market=market, period=period,
                         side=side, line=line, value=value, selectable=is_selectable(pid), source_updated_at=None)


def current_quotes(db: Session, fm: FootballMatch) -> tuple[list[NormalizedOdd], datetime | None]:
    """Котировки последнего ответа источника. Не попавшие в последний ответ или неактивные — сняты с линии."""
    last = (fm.details or {}).get("oddsLast") or {}
    present = {tuple(k) for k in last.get("keys") or []} if last else None
    latest: dict[tuple[Any, ...], OddsOpenLatest] = {}
    for r in db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id == fm.id)
                        .order_by(OddsOpenLatest.fetched_at, OddsOpenLatest.id)):
        latest[_key(r)] = r
    if not latest:
        return [], None
    out = []
    for key, r in latest.items():
        if present is not None and key not in present:
            continue
        if r.active is False:
            continue
        odd = normalize_row(r)
        if odd is not None:
            out.append(odd)
    fetched = datetime.fromisoformat(last["fetchedAt"]) if last.get("fetchedAt") else max(_utc(r.fetched_at) for r in latest.values())
    return out, _utc(fetched)


def mirror_to_snapshots(db: Session, fm: FootballMatch) -> int:
    """Переносит текущие котировки матча Flashscore в odds_snapshots карточки SPORTIQ.
    Повторный вызов без нового ответа источника ничего не меняет (идемпотентно)."""
    from app.services.odds import record_presence, store_odds

    if not fm.match_id or db.get(Match, fm.match_id) is None:
        return 0
    odds, fetched = current_quotes(db, fm)
    if not odds or fetched is None:
        return 0
    stamp = fetched.isoformat()
    prev = db.scalar(select(SyncRun).where(SyncRun.provider == PROVIDER, SyncRun.kind == "odds",
                                           SyncRun.params["matchId"].as_string() == fm.match_id)
                     .order_by(SyncRun.id.desc()).limit(1))
    if prev is not None and (prev.details or {}).get("fetchedAt") == stamp:
        return 0
    saved = store_odds(db, fm.match_id, odds, fetched, provider=PROVIDER)
    sport = db.get(Match, fm.match_id).sport
    run = SyncRun(provider=PROVIDER, sport=sport, kind="odds", params={"matchId": fm.match_id}, status="ok",
                  started_at=fetched, finished_at=fetched, items_received=len(odds), items_saved=saved, requests_made=0)
    record_presence(run, odds)
    run.details = {**(run.details or {}), "fetchedAt": stamp, "empty": False}
    db.add(run)
    db.flush()
    return saved


def mirror_all(db: Session) -> int:
    """Перенос для всех связанных матчей (после создания новых карточек и для уже накопленных данных)."""
    n = 0
    ids = db.scalars(select(OddsOpenLatest.football_match_id).distinct())
    for fm_id in list(ids):
        fm = db.get(FootballMatch, fm_id)
        if fm is not None and fm.source == PROVIDER and fm.match_id:
            n += mirror_to_snapshots(db, fm)
    db.commit()
    return n
