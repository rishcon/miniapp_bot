"""Olimpbet.kz: линия из публичного JSON-API сайта (тот же, что загружает браузер; без cookie и входа).

Проверено 02.12.2026 (HAR пользователя + запросы с сервера):
  • GET /api/v2/events?sport-ids=…&page-size=…&scheduled-from/to=… — матчи с основной линией (одна линия на рынок);
    параметр постраничности не работает, но page-size до 500 принимается (306 футбольных матчей за 36 ч, ~1,3 МБ);
  • GET /api/events/{id} — матч целиком (~300 рынков, ~1 МБ): все линии тоталов и фор;
  • виды спорта: 100 футбол, 101 теннис, 102 баскетбол, 103 хоккей, 104 волейбол;
  • фора — линия с позиции участника ставки (как во Flashscore): Ф1(−1.5) в паре с Ф2(+1.5);
  • хоккей: рынки без «сОТ» — основное время (ничья 1X2 4.28 против 4.39 у 1xBet);
  • баскетбол: победа/тотал/фора «с ОТ» — рынки 1060/1076/1104; волейбол: тотал и фора по очкам — 1003/1004.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.providers.api_sports_odds import NormalizedOdd

BASE_URL = "https://olimpbet.kz"
BOOKMAKER = "Olimpbet"
PROVIDER = "olimpbet"
USER_AGENT = "SPORTIQ/1.0 (+https://github.com/rishcon/miniapp_bot)"
SPORT_IDS = {"football": 100, "tennis": 101, "basketball": 102, "hockey": 103, "volleyball": 104}
DENIED = {401, 403, 429}
VOLLEYBALL_SET_LINE_MAX = Decimal("2.5")  # как во Flashscore: малые линии форы по очкам не используются

_REGULAR = {
    1000: ("win", "regular_time", {1000: "home", 1001: "draw", 1002: "away"}),
    1003: ("total", "regular_time", {1006: "under", 1007: "over"}),
    1004: ("handicap", "regular_time", {1008: "home", 1009: "away"}),
}
# Футбол, основное время (проверено 09.12.2026 живым матчем): 1038/1039 — индивидуальный тотал хозяина/гостя
# («1» — хозяин из homeCompetitorIds, как в П1), 1070 — обе забьют.
_FOOTBALL = {
    **_REGULAR,
    1038: ("individual_total", "regular_time", {1101: "home_under", 1102: "home_over"}),
    1039: ("individual_total", "regular_time", {1103: "away_under", 1104: "away_over"}),
    1070: ("btts", "regular_time", {1175: "yes", 1176: "no"}),
}
MARKETS: dict[str, dict[int, tuple[str, str, dict[int, str]]]] = {
    "football": _FOOTBALL,
    "hockey": _REGULAR,
    "basketball": {
        1000: ("win", "regular_time", {1000: "home", 1001: "draw", 1002: "away"}),
        1060: ("win", "match", {1147: "home", 1148: "away"}),
        1076: ("total", "match", {1189: "under", 1190: "over"}),
        1104: ("handicap", "match", {1246: "home", 1247: "away"}),
    },
    "volleyball": {
        1001: ("win", "match", {1003: "home", 1004: "away"}),
        1003: ("total", "match_points", {1006: "under", 1007: "over"}),
        1004: ("handicap", "match_points", {1008: "home", 1009: "away"}),
    },
}
SWAP = {"home": "away", "away": "home", "home_over": "away_over", "home_under": "away_under",
        "away_over": "home_over", "away_under": "home_under"}


class OlimpbetBlocked(RuntimeError):
    pass


class OlimpbetBudgetExhausted(RuntimeError):
    pass


class OlimpbetClient:
    def __init__(self, *, interval_sec: float = 3.0, max_requests: int = 50, base_url: str = BASE_URL,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.base_url, self.interval, self.max_requests = base_url.rstrip("/"), interval_sec, max_requests
        self.requests = 0
        self._sleep, self._clock, self._last = sleep, clock, None
        self._http = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                           "Accept-Language": "ru", "X-Platform": "web-desktop"},
                                  timeout=30, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OlimpbetClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, path: str, params: list[tuple[str, str]] | dict[str, str]) -> httpx.Response:
        if self.requests >= self.max_requests:
            raise OlimpbetBudgetExhausted(f"лимит запросов Olimpbet ({self.max_requests})")
        if self._last is not None:
            wait = self.interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self.requests += 1
        try:
            try:
                r = self._http.get(self.base_url + path, params=params)
            except httpx.TransportError:  # один повтор (запрос учтён один раз)
                self._sleep(self.interval)
                r = self._http.get(self.base_url + path, params=params)
        finally:
            self._last = self._clock()
        if r.status_code in DENIED:
            raise OlimpbetBlocked(f"Olimpbet ответил {r.status_code} на {path}")
        return r

    def events(self, sport: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        fmt = "%Y-%m-%dT%H:%M+00:00"
        r = self._get("/api/v2/events", [
            ("locale", "ru"), ("live", "false"), ("kinds", "GENERAL"), ("statuses", "SUSPENDED,TRADING,PLANNING,OPEN"),
            ("has-line-outcomes", "true"), ("page-size", "500"), ("sport-ids", str(SPORT_IDS[sport])),
            ("scheduled-from", start.astimezone(timezone.utc).strftime(fmt)),
            ("scheduled-to", end.astimezone(timezone.utc).strftime(fmt))])
        r.raise_for_status()
        return r.json().get("items") or []

    def live_events(self, sport: str) -> list[dict[str, Any]]:
        """Матчи, которые идут сейчас: в поле statistics — счёт, время, счёт по периодам (1 запрос на вид спорта)."""
        r = self._get("/api/v2/events", [("locale", "ru"), ("live", "true"), ("kinds", "GENERAL"),
                                         ("page-size", "500"), ("sport-ids", str(SPORT_IDS[sport]))])
        r.raise_for_status()
        return r.json().get("items") or []

    def event(self, event_id: str) -> dict[str, Any] | None:
        """None — матча больше нет в линии (снят или начался)."""
        r = self._get(f"/api/events/{event_id}", {"locale": "ru"})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()


def _dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v)).normalize() + 0
    except (InvalidOperation, TypeError, ValueError):
        return None


def parse_event(ev: dict[str, Any], sport: str, swapped: bool = False) -> list[NormalizedOdd]:
    """Котировки матча в общем виде (исход/тотал/фора). swapped — у нас хозяева и гости наоборот."""
    out: list[NormalizedOdd] = []
    defs = MARKETS.get(sport) or {}
    for m in (ev.get("probabilities") or {}).get("markets") or []:
        d = defs.get(m.get("marketId"))
        if d is None or m.get("originalCategoryStatus") not in (None, "CATEGORY_TRADING"):
            continue
        market, period, sides = d
        for p in m.get("probabilities") or []:
            side = sides.get(p.get("outcomeTypeId"))
            if side is None or p.get("suspended") or p.get("tradingStatus") not in (None, "PROBABILITY_TRADING"):
                continue
            params = p.get("parameters") or []
            line = _dec(params[0].get("value")) if params else None
            if market in ("win", "btts"):
                line = None
            elif line is None:
                continue
            if market == "handicap" and period == "match_points" and abs(line) <= VOLLEYBALL_SET_LINE_MAX:
                continue
            if swapped and side in SWAP:
                side = SWAP[side]
            value = _dec(p.get("odd"))
            if value is None or value <= 1:
                continue
            label = side if line is None else f"{side} {format(line, 'f')}"
            out.append(NormalizedOdd(bookmaker=BOOKMAKER, provider_bet_id=f"ol:{m['marketId']}", provider_label=label,
                                     market=market, period=period, side=side, line=line, value=value,
                                     selectable=True, source_updated_at=None))
    return out


def competitor_names(ev: dict[str, Any]) -> tuple[str | None, str | None]:
    """(участник «1», участник «2») — как в П1/Ф1 и П2/Ф2. «1» — хозяин из homeCompetitorIds: порядок в списке
    competitors с ним не связан (Торпедо — Сочи 02.12.2026: список [Сочи, Торпедо НН], П1 1.44 — Торпедо)."""
    comps = [c for c in ev.get("competitors") or [] if c.get("type") in (None, "TEAM", "PLAYER")]
    if len(comps) != 2:
        return None, None
    home = set(ev.get("homeCompetitorIds") or [])
    if home and comps[1].get("id") in home and comps[0].get("id") not in home:
        comps = [comps[1], comps[0]]
    return comps[0].get("name"), comps[1].get("name")


PERIOD_WORD = {"football": "тайм", "hockey": "период", "basketball": "четверть", "volleyball": "партия", "tennis": "сет"}


def _pair(text: str | None) -> tuple[int, int] | None:
    try:
        a, b = (text or "").split(":")
        return int(a.strip()), int(b.strip())
    except ValueError:
        return None


def live_info(ev: dict[str, Any], sport: str) -> dict[str, Any] | None:
    """Живой счёт события Olimpbet. Счёт и счёт по периодам — с позиции хозяина (homeCompetitorIds), как П1/П2
    (проверено 02.12.2026 по живым коэффициентам: ведущая по счёту сторона — фаворит, в т. ч. при обратном
    порядке competitors). None — счёта нет."""
    st = {x.get("code"): x.get("value") for x in ev.get("statistics") or []}
    score = _pair(st.get("score"))
    if score is None:
        return None
    periods = [p for p in (_pair(x) for x in (st.get("scores_by_periods") or "").split(",")) if p is not None]
    clock = None
    if sport == "football" and st.get("current_time"):
        minute = int(str(st["current_time"]).split(":")[0]) + 1
        clock = f"{minute}′"
    elif periods:
        n = len(periods)
        word = PERIOD_WORD.get(sport, "период")
        suffix = "-я" if word in ("четверть", "партия") else "-й"
        clock = f"{n}{suffix} {word}"
    return {"score": score, "periods": periods, "clock": clock, "phase": st.get("match_phase")}
