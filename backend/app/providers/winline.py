"""Winline.kz: линия из публичного JSON-API сайта (тот же, что загружает браузер; без cookie и входа).

Проверено 04.12.2026 (HAR пользователя + запросы с сервера, без cookie и токена — 200):
  • POST /sb/api/kz/actual {"query": {...}, "with": ["markets", "competitors"], "lang": "ru", ...};
    query {"sport_id": N, "product": "prematch"} — все матчи вида спорта в линии (хоккей 277 матчей, 0,5 с;
    футбол 1620 матчей, ~6 МБ с рынками); query {"id": {"$in": [...]}} — выбранные матчи;
  • виды спорта: 149 футбол, 10 баскетбол, 102 хоккей, 172 волейбол, 167 теннис;
  • рынки (Sportradar): 1 — 1x2 основное время (исходы 1/2/3 = П1/X/П2), 16 — фора, 18 — тотал (исходы 12 больше,
    13 меньше; фора 1714 П1 / 1715 П2); баскетбол «вкл. ОТ»: 219 победитель (4/5), 223 фора, 225 тотал;
    волейбол: 186 победитель (4/5), 237 фора и 238 тотал по очкам; хоккей 406 — победитель с ОТ и буллитами;
  • фора: specifiers «hcp=-1.5» — с позиции хозяев (П1 получает hcp, П2 — −hcp): у НХЛ П1(−1.5) 2.26 / П2(+1.5) 1.59;
  • участники — с qualifier home/away.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.providers.api_sports_odds import NormalizedOdd

BASE_URL = "https://winline.kz"
BOOKMAKER = "Winline.kz"
PROVIDER = "winline"
USER_AGENT = "SPORTIQ/1.0 (+https://github.com/rishcon/miniapp_bot)"
SPORT_IDS = {"football": 149, "basketball": 10, "hockey": 102, "volleyball": 172, "tennis": 167}
DENIED = {401, 403, 429}
VOLLEYBALL_SET_LINE_MAX = Decimal("2.5")  # как у Flashscore и Olimpbet: малые линии форы по очкам не используются

_WIN3 = {1: "home", 2: "draw", 3: "away"}
_WIN2 = {4: "home", 5: "away"}
_TOTAL = {12: "over", 13: "under"}
_HCP = {1714: "home", 1715: "away"}
_REGULAR = {
    1: ("win", "regular_time", _WIN3),
    16: ("handicap", "regular_time", _HCP),
    18: ("total", "regular_time", _TOTAL),
}
# Футбол (проверено 09.12.2026 живым матчем): 19/20 — тотал хозяина/гостя (specifiers total=), 29 — обе забьют.
_FOOTBALL = {
    **_REGULAR,
    19: ("individual_total", "regular_time", {12: "home_over", 13: "home_under"}),
    20: ("individual_total", "regular_time", {12: "away_over", 13: "away_under"}),
    29: ("btts", "regular_time", {74: "yes", 76: "no"}),
}
MARKETS: dict[str, dict[int, tuple[str, str, dict[int, str]]]] = {
    "football": _FOOTBALL,
    "hockey": _REGULAR,
    "basketball": {
        1: ("win", "regular_time", _WIN3),
        219: ("win", "match", _WIN2),
        223: ("handicap", "match", _HCP),
        225: ("total", "match", _TOTAL),
    },
    "volleyball": {
        186: ("win", "match", _WIN2),
        237: ("handicap", "match_points", _HCP),
        238: ("total", "match_points", _TOTAL),
    },
}
SWAP = {"home": "away", "away": "home", "home_over": "away_over", "home_under": "away_under",
        "away_over": "home_over", "away_under": "home_under"}


class WinlineBlocked(RuntimeError):
    pass


class WinlineBudgetExhausted(RuntimeError):
    pass


class WinlineClient:
    def __init__(self, *, interval_sec: float = 2.0, max_requests: int = 20, base_url: str = BASE_URL,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.base_url, self.interval, self.max_requests = base_url.rstrip("/"), interval_sec, max_requests
        self.requests = 0
        self._sleep, self._clock, self._last = sleep, clock, None
        self._http = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                           "Accept-Language": "ru"}, timeout=60, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> WinlineClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _post(self, query: dict[str, Any], with_markets: bool) -> list[dict[str, Any]]:
        if self.requests >= self.max_requests:
            raise WinlineBudgetExhausted(f"лимит запросов Winline ({self.max_requests})")
        if self._last is not None:
            wait = self.interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self.requests += 1
        body = {"query": query, "with": ["markets", "competitors"] if with_markets else ["competitors"],
                "withQuery": {}, "lang": "ru", "fallbackLang": "en", "raw": False}
        try:
            try:
                r = self._http.post(self.base_url + "/sb/api/kz/actual", json=body)
            except httpx.TransportError:  # один повтор (запрос учтён один раз)
                self._sleep(self.interval)
                r = self._http.post(self.base_url + "/sb/api/kz/actual", json=body)
        finally:
            self._last = self._clock()
        if r.status_code in DENIED:
            raise WinlineBlocked(f"Winline ответил {r.status_code}")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def sport_events(self, sport: str) -> list[dict[str, Any]]:
        """Все матчи вида спорта в предматчевой линии (без рынков) — для привязки."""
        return self._post({"sport_id": SPORT_IDS[sport], "product": "prematch"}, with_markets=False)

    def events(self, ids: list[str]) -> list[dict[str, Any]]:
        """Выбранные матчи со всеми рынками. Матча нет в ответе — снят с линии или начался."""
        if not ids:
            return []
        return self._post({"id": {"$in": [int(i) for i in ids]}}, with_markets=True)


def _dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v)).normalize() + 0
    except (InvalidOperation, TypeError, ValueError):
        return None


def _specifiers(text: str | None) -> dict[str, str]:
    out = {}
    for part in (text or "").split("|"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def is_prematch(ev: dict[str, Any]) -> bool:
    return ev.get("product") in (None, "prematch")


def start_time(ev: dict[str, Any]) -> datetime | None:
    ms = ev.get("scheduled")
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc) if isinstance(ms, (int, float)) else None


def competitor_names(ev: dict[str, Any]) -> tuple[str | None, str | None]:
    """(хозяева, гости) — по qualifier; П1/Ф1 относятся к хозяевам."""
    comps = ev.get("competitors") or []
    by = {c.get("qualifier"): (c.get("name") or "").strip() or None for c in comps}
    if "home" in by and "away" in by:
        return by["home"], by["away"]
    if len(comps) == 2:
        return (comps[0].get("name") or "").strip() or None, (comps[1].get("name") or "").strip() or None
    return None, None


def parse_event(ev: dict[str, Any], sport: str, swapped: bool = False) -> list[NormalizedOdd]:
    """Котировки матча в общем виде (исход/тотал/фора). swapped — у нас хозяева и гости наоборот."""
    out: list[NormalizedOdd] = []
    defs = MARKETS.get(sport) or {}
    for m in ev.get("markets") or []:
        d = defs.get(m.get("id"))
        if d is None or m.get("state", 1) != 1 or m.get("status", 1) != 1:
            continue
        market, period, sides = d
        spec = _specifiers(m.get("specifiers"))
        if market not in ("win", "btts") and set(spec) - {"total", "hcp"}:
            continue  # тотал/фора отдельной четверти, партии и т. п.
        for o in m.get("outcomes") or []:
            side = sides.get(o.get("id"))
            if side is None or o.get("active") is False or o.get("state", 1) != 1:
                continue
            line: Decimal | None = None
            if market in ("total", "individual_total"):
                line = _dec(spec.get("total"))
            elif market == "handicap":
                hcp = _dec(spec.get("hcp"))
                line = None if hcp is None else (hcp if side == "home" else -hcp + 0)
            if market not in ("win", "btts") and line is None:
                continue
            if market == "handicap" and period == "match_points" and abs(line) <= VOLLEYBALL_SET_LINE_MAX:
                continue
            if swapped and side in SWAP:
                side = SWAP[side]
            value = _dec(o.get("odds"))
            if value is None or value <= 1:
                continue
            label = side if line is None else f"{side} {format(line, 'f')}"
            out.append(NormalizedOdd(bookmaker=BOOKMAKER, provider_bet_id=f"wl:{m['id']}", provider_label=label,
                                     market=market, period=period, side=side, line=line, value=value,
                                     selectable=True, source_updated_at=None))
    return out
