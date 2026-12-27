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

MARKETS = {"HOME_DRAW_AWAY": ("win", "1x2"), "ASIAN_HANDICAP": ("handicap", "ah"), "OVER_UNDER": ("total", "ou"),
           "BOTH_TEAMS_TO_SCORE": ("btts", "btts")}
# FULL_TIME — основное время: в футболе 90 минут, в хоккее 60 минут без овертайма и буллитов
# (проверено 01.12.2026 на матчах с овертаймом: ничья 1X2 выиграла, «чёт/нечет» — по основному времени).
SCOPES = {"FULL_TIME": ("regular_time", "ft"), "FIRST_HALF": ("first_half", "1h"), "SECOND_HALF": ("second_half", "2h"),
          "FIRST_PERIOD": ("first_period", "1p")}
SIDES = {"win": {"home", "draw", "away"}, "handicap": {"home", "away"}, "total": {"over", "under"}, "btts": {"yes", "no"}}
SELECTABLE_SCOPES = {"ft", "ot", "pt"}  # ot — баскетбол «матч с овертаймом», pt — волейбол «по очкам»
# Теннис (HAR 01.12.2026, сверено с итогом матча): HOME_AWAY — победитель матча, OVER_UNDER — тотал геймов,
# ASIAN_HANDICAP — фора по геймам (линия с позиции участника); рынки только FULL_TIME.
TENNIS_MARKETS = {"HOME_AWAY": ("win", "ml", "match"), "OVER_UNDER": ("total", "ou", "match_games"),
                  "ASIAN_HANDICAP": ("handicap", "ah", "match_games")}


# Баскетбол (HAR 01.12.2026, матч с овертаймом 130:126, основное время 102:102): FULL_TIME — основное время
# (ничья 1X2 выиграла), FULL_TIME_OVER_TIME — с овертаймом (HOME_AWAY: победитель матча WON).
BASKETBALL_MARKETS = {
    ("HOME_AWAY", "FULL_TIME_OVER_TIME"): ("win", "match", "fs:ml:ot"),
    ("ASIAN_HANDICAP", "FULL_TIME_OVER_TIME"): ("handicap", "match", "fs:ah:ot"),
    ("OVER_UNDER", "FULL_TIME_OVER_TIME"): ("total", "match", "fs:ou:ot"),
    ("HOME_DRAW_AWAY", "FULL_TIME"): ("win", "regular_time", "fs:1x2:ft"),
    ("OVER_UNDER", "FULL_TIME"): ("total", "regular_time", "fs:ou:ft"),
    ("ASIAN_HANDICAP", "FULL_TIME"): ("handicap", "regular_time", "fs:ah:ft"),
    ("HOME_DRAW_AWAY", "FIRST_HALF"): ("win", "first_half", "fs:1x2:1h"),
    ("OVER_UNDER", "FIRST_HALF"): ("total", "first_half", "fs:ou:1h"),
    ("ASIAN_HANDICAP", "FIRST_HALF"): ("handicap", "first_half", "fs:ah:1h"),
    ("HOME_DRAW_AWAY", "FIRST_QUARTER"): ("win", "first_quarter", "fs:1x2:1q"),
    ("OVER_UNDER", "FIRST_QUARTER"): ("total", "first_quarter", "fs:ou:1q"),
    ("ASIAN_HANDICAP", "FIRST_QUARTER"): ("handicap", "first_quarter", "fs:ah:1q"),
}


# Волейбол (HAR 01.12.2026, Проект Варшава — Трефл 3:0, очки 75:59): HOME_AWAY — победитель матча;
# OVER_UNDER FULL_TIME — тотал очков (линии 137,5–170,5; по партиям невозможно); ASIAN_HANDICAP FULL_TIME
# смешивает два рынка: линии больше ±2,5 — фора по очкам (по партиям больше 2,5 не бывает; проверено на 3:0 — 10/10);
# линии до ±2,5 бывают и форой по партиям, и форой по очкам (5 матчей по 5 партий: «по партиям» совпало 64/70,
# расхождения — линии ±1,5 по ~1,83, рассчитанные по очкам) — по линии не различимы, в общие котировки не переносятся.
VOLLEYBALL_SET_LINE_MAX = Decimal("2.5")


def _volleyball(market: str, scope: str, line: Any) -> tuple[str, str, str] | None:
    if scope != "FULL_TIME":
        return None  # 1-я партия — только в сырых данных
    if market == "HOME_AWAY":
        return ("win", "match", "fs:ml:ft")
    if market == "OVER_UNDER":
        return ("total", "match_points", "fs:ou:pt")
    if market == "ASIAN_HANDICAP" and line is not None:
        if abs(Decimal(str(line))) <= VOLLEYBALL_SET_LINE_MAX:
            return None  # партии или очки — не различимо
        return ("handicap", "match_points", "fs:ahp:pt")
    return None


def _market_period(market: str, scope: str, sport: str, line: Any = None) -> tuple[str, str, str] | None:
    """(рынок, период SPORTIQ, provider_bet_id) или None, если рынок не переносится."""
    if sport == "volleyball":
        return _volleyball(market, scope, line)
    if sport == "basketball":
        return BASKETBALL_MARKETS.get((market, scope))
    if sport == "tennis":
        m = TENNIS_MARKETS.get(market)
        return (m[0], m[2], f"fs:{m[1]}:ft") if m and scope == "FULL_TIME" else None
    m, s = MARKETS.get(market), SCOPES.get(scope)
    if m and m[0] == "btts" and sport != "football":
        return None  # «обе забьют» — только футбол (у хоккея не сверено)
    return (m[0], s[0], f"fs:{m[1]}:{s[1]}") if m and s else None


def bet_id(market: str, scope: str, sport: str = "football", line: Any = None) -> str | None:
    mp = _market_period(market, scope, sport, line)
    return mp[2] if mp else None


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


SWAP = {"home": "away", "away": "home"}
# Winline.ru во Flashscore всегда приходит с active=false. 02.12.2026 флаг считали ненадёжным, но 04.12.2026
# выяснилось: эти котировки заморожены (у 99% матчей не менялись больше суток) — флаг верный, Winline — с winline.kz
ACTIVE_FLAG_UNRELIABLE: set[int] = set()


def normalize_row(r: OddsOpenLatest, sport: str = "football", swapped: bool = False) -> NormalizedOdd | None:
    """swapped — у карточки SPORTIQ игроки в обратном порядке (теннис: Tennis API ↔ Flashscore)."""
    mp = _market_period(r.market, r.scope, sport, r.line)
    if mp is None or not r.bookmaker:
        return None
    market, period, pid = mp
    side = r.selection
    if swapped and market in ("win", "handicap"):
        side = SWAP.get(side, side)
    if side not in SIDES[market]:
        return None
    line = _dec(r.line)
    if market in ("win", "btts"):
        line = None
    elif line is None:
        return None
    value = _dec(r.latest)
    if value is None or value <= 1:
        return None
    label = side if line is None else f"{side} {format(line, 'f')}"
    return NormalizedOdd(bookmaker=r.bookmaker, provider_bet_id=pid, provider_label=label, market=market, period=period,
                         side=side, line=line, value=value, selectable=is_selectable(pid), source_updated_at=None)


def match_sport(db: Session, fm: FootballMatch) -> str:
    m = db.get(Match, fm.match_id) if fm.match_id else None
    return m.sport if m else "football"


def is_swapped(fm: FootballMatch) -> bool:
    return bool((fm.extra or {}).get("swapped"))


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
    sport, swapped = match_sport(db, fm), is_swapped(fm)
    out = []
    for key, r in latest.items():
        if present is not None and key not in present:
            continue
        if r.active is False and r.bookmaker_id not in ACTIVE_FLAG_UNRELIABLE:
            continue
        odd = normalize_row(r, sport, swapped)
        if odd is not None:
            out.append(odd)
    fetched = datetime.fromisoformat(last["fetchedAt"]) if last.get("fetchedAt") else max(_utc(r.fetched_at) for r in latest.values())
    return out, _utc(fetched)


_UNKNOWN = object()


def mirror_to_snapshots(db: Session, fm: FootballMatch, prev_stamp: Any = _UNKNOWN) -> int:
    """Переносит текущие котировки матча Flashscore в odds_snapshots карточки SPORTIQ.
    Повторный вызов без нового ответа источника ничего не меняет (идемпотентно).
    prev_stamp — время прошлого переноса, если оно уже известно (mirror_all читает журнал один раз)."""
    from app.services.odds import record_presence, store_odds

    if not fm.match_id or db.get(Match, fm.match_id) is None:
        return 0
    odds, fetched = current_quotes(db, fm)
    if not odds or fetched is None:
        return 0
    stamp = fetched.isoformat()
    if prev_stamp is _UNKNOWN:
        prev = db.scalar(select(SyncRun).where(SyncRun.provider == PROVIDER, SyncRun.kind == "odds",
                                               SyncRun.params["matchId"].as_string() == fm.match_id)
                         .order_by(SyncRun.id.desc()).limit(1))
        prev_stamp = (prev.details or {}).get("fetchedAt") if prev is not None else None
    if prev_stamp == stamp:
        return 0
    saved = store_odds(db, fm.match_id, odds, fetched, provider=PROVIDER)
    sport = match_sport(db, fm)
    run = SyncRun(provider=PROVIDER, sport=sport, kind="odds", params={"matchId": fm.match_id}, status="ok",
                  started_at=fetched, finished_at=fetched, items_received=len(odds), items_saved=saved, requests_made=0)
    record_presence(run, odds)
    run.details = {**(run.details or {}), "fetchedAt": stamp, "empty": False}
    db.add(run)
    db.flush()
    return saved


def mirror_all(db: Session) -> int:
    """Перенос для всех связанных матчей (после создания новых карточек и для уже накопленных данных).
    Журнал читается одним запросом, запись фиксируется после каждого матча: проход идёт по всему архиву, и одна
    транзакция на весь проход минутами не давала писать в базу остальным (27.12.2026 — не открывалось приложение)."""
    n = 0
    stamps = {mid: stamp for mid, stamp in db.execute(
        select(SyncRun.params["matchId"].as_string(), SyncRun.details["fetchedAt"].as_string())
        .where(SyncRun.provider == PROVIDER, SyncRun.kind == "odds").order_by(SyncRun.id))}
    ids = db.scalars(select(OddsOpenLatest.football_match_id).distinct())
    for fm_id in list(ids):
        fm = db.get(FootballMatch, fm_id)
        if fm is not None and fm.source == PROVIDER and fm.match_id:
            n += mirror_to_snapshots(db, fm, stamps.get(fm.match_id))
            db.commit()
    return n


RESULT_MAP = {"WON": "won", "LOST": "lost", "RETURN": "refund", "VOID": "refund"}


def provider_result(db: Session, fm: FootballMatch, selection: dict[str, Any]) -> str | None:
    """Итог котировки события у источника (won/lost/refund) — как рассчитал Flashscore, в т. ч. при отказе
    теннисиста. None — источник ещё не рассчитал или такой котировки нет."""
    from app.services.odds import canonical_bookmaker

    sport, swapped = match_sport(db, fm), is_swapped(fm)
    want_line = None if selection.get("line") is None else Decimal(str(selection["line"]))
    # мнение эксперта — без конторы: годится расчёт любой (у события экспресса — только своей)
    want_book = canonical_bookmaker(selection["bookmaker"]) if selection.get("bookmaker") else None
    for r in db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id == fm.id)
                        .order_by(OddsOpenLatest.fetched_at.desc(), OddsOpenLatest.id.desc())):
        odd = normalize_row(r, sport, swapped)
        if odd is None or odd.market != selection["market"] or odd.period != selection["period"] or odd.side != selection["side"]:
            continue
        if odd.line != want_line or (want_book is not None and canonical_bookmaker(odd.bookmaker) != want_book):
            continue
        if r.result in RESULT_MAP:
            return RESULT_MAP[r.result]
    return None

