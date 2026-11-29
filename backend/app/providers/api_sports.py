"""Адаптер API-Sports: футбол (v3), хоккей, баскетбол, волейбол (v1).

Формат ответов сверен с реальными ответами API (образцы — tests/fixtures/api_sports).
Лимиты бесплатного тарифа: 100 запросов в сутки и 10 в минуту на каждый API.
Проверено на ключе: /status тоже расходует суточную квоту, поэтому остаток берётся
из заголовка x-ratelimit-requests-remaining ответов с данными, а между запусками —
из журнала синхронизаций (initial_remaining).
Ключ передаётся только в заголовке и не попадает в логи и тексты ошибок.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Any

import httpx

from app.providers.base import (
    LeagueInfo,
    NormalizedMatch,
    NormalizedTeam,
    ProviderError,
    QuotaExceeded,
    ScheduleStatus,
)

logger = logging.getLogger("sportiq.providers.api_sports")

PROVIDER = "api-sports"

HOSTS: dict[str, str] = {
    "football": "https://v3.football.api-sports.io",
    "hockey": "https://v1.hockey.api-sports.io",
    "basketball": "https://v1.basketball.api-sports.io",
    "volleyball": "https://v1.volleyball.api-sports.io",
}
GAMES_PATH = {"football": "/fixtures", "hockey": "/games", "basketball": "/games", "volleyball": "/games"}

# Коды статусов поставщика → статус расписания. Неизвестный код не превращается
# в «завершён»: он сохраняется как есть и считается в журнале синхронизации.
_LIVE = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "INT", "P1", "P2", "P3", "OT", "PT",
         "Q1", "Q2", "Q3", "Q4", "S1", "S2", "S3", "S4", "S5"}
_FINISHED = {"FT", "AET", "PEN", "AOT", "AP"}
_POSTPONED = {"PST", "POST", "SUSP"}
_CANCELLED = {"CANC", "ABD", "AWD", "WO", "INTR"}
_UPCOMING = {"NS", "TBD"}  # TBD — время начала ещё не определено


def map_status(code: str) -> ScheduleStatus | None:
    code = (code or "").upper()
    if code in _UPCOMING:
        return "upcoming"
    if code in _LIVE:
        return "live"
    if code in _FINISHED:
        return "finished"
    if code in _POSTPONED:
        return "postponed"
    if code in _CANCELLED:
        return "cancelled"
    return None


def _parse_time(value: str | None, timestamp: int | None) -> datetime:
    if timestamp:
        return datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    if value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    raise ProviderError("В ответе нет времени начала матча")


def _team(raw: dict[str, Any] | None) -> NormalizedTeam:
    raw = raw or {}
    return NormalizedTeam(external_id=str(raw.get("id", "")), name=str(raw.get("name") or "—"), logo_url=raw.get("logo"))


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# --- нормализация по видам спорта -----------------------------------------


def normalize_football(item: dict[str, Any]) -> NormalizedMatch:
    fx, lg = item["fixture"], item["league"]
    status_code = (fx.get("status") or {}).get("short", "")
    score = item.get("score") or {}
    periods = []
    for key, label in (("halftime", "1-й тайм"), ("fulltime", "Основное время"), ("extratime", "Дополнительное время"), ("penalty", "Серия пенальти")):
        part = score.get(key) or {}
        if part.get("home") is not None:
            periods.append({"label": label, "home": part["home"], "away": part["away"]})
    venue = fx.get("venue") or {}
    goals = item.get("goals") or {}
    return NormalizedMatch(
        provider=PROVIDER, external_id=str(fx["id"]), sport="football",
        league_external_id=str(lg["id"]), league_name=lg.get("name", ""), season=str(lg.get("season", "")),
        start_time=_parse_time(fx.get("date"), fx.get("timestamp")),
        status=map_status(status_code) or "upcoming", provider_status=status_code,
        home=_team((item.get("teams") or {}).get("home")), away=_team((item.get("teams") or {}).get("away")),
        score_home=_int(goals.get("home")), score_away=_int(goals.get("away")), periods=periods,
        round=lg.get("round"), venue=venue.get("name"), city=venue.get("city"),
        country=lg.get("country"), league_logo_url=lg.get("logo"),
    )


def _normalize_games(item: dict[str, Any], sport: str) -> NormalizedMatch:
    lg = item["league"]
    country = item.get("country") or {}
    status_code = (item.get("status") or {}).get("short", "")
    scores = item.get("scores") or {}
    periods: list[dict[str, object]] = []

    if sport == "basketball":
        home_s, away_s = scores.get("home") or {}, scores.get("away") or {}
        score_home, score_away = _int(home_s.get("total")), _int(away_s.get("total"))
        for key, label in (("quarter_1", "1-я четверть"), ("quarter_2", "2-я четверть"), ("quarter_3", "3-я четверть"), ("quarter_4", "4-я четверть"), ("over_time", "Овертайм")):
            if home_s.get(key) is not None:
                periods.append({"label": label, "home": home_s[key], "away": away_s.get(key)})
    else:
        score_home, score_away = _int(scores.get("home")), _int(scores.get("away"))
        raw_periods = item.get("periods") or {}
        labels = (
            {"first": "1-й период", "second": "2-й период", "third": "3-й период", "overtime": "Овертайм", "penalties": "Буллиты"}
            if sport == "hockey"
            else {"first": "1-я партия", "second": "2-я партия", "third": "3-я партия", "fourth": "4-я партия", "fifth": "5-я партия"}
        )
        for key, label in labels.items():
            value = raw_periods.get(key)
            if value is None:
                continue
            if isinstance(value, str) and "-" in value:  # хоккей: "1-3"
                h, a = value.split("-", 1)
                periods.append({"label": label, "home": _int(h), "away": _int(a)})
            elif isinstance(value, dict) and value.get("home") is not None:  # волейбол
                periods.append({"label": label, "home": value["home"], "away": value.get("away")})

    teams = item.get("teams") or {}
    venue = item.get("venue")
    return NormalizedMatch(
        provider=PROVIDER, external_id=str(item["id"]), sport=sport,
        league_external_id=str(lg["id"]), league_name=lg.get("name", ""), season=str(lg.get("season", "")),
        start_time=_parse_time(item.get("date"), item.get("timestamp")),
        status=map_status(status_code) or "upcoming", provider_status=status_code,
        home=_team(teams.get("home")), away=_team(teams.get("away")),
        score_home=score_home, score_away=score_away, periods=periods,
        round=item.get("week") or item.get("stage"),
        venue=venue if isinstance(venue, str) else None,
        country=country.get("name"), country_code=(country.get("code") or None), league_logo_url=lg.get("logo"),
    )


def normalize_game(item: dict[str, Any], sport: str) -> NormalizedMatch:
    return normalize_football(item) if sport == "football" else _normalize_games(item, sport)


def normalize_league(item: dict[str, Any], sport: str) -> LeagueInfo:
    lg = item.get("league") or item
    country = item.get("country") or lg.get("country") or {}
    seasons = item.get("seasons") or lg.get("seasons") or []
    # Порядок сезонов в ответе не гарантирован: берём отмеченный current или самый поздний
    current = next((s for s in seasons if s.get("current") is True), None)
    if current is None and seasons:
        current = max(seasons, key=lambda s: str(s.get("year", s.get("season"))))
    cov_raw = (current or {}).get("coverage") or {}
    coverage: dict[str, bool | None] = {
        "odds": cov_raw.get("odds"),
        "standings": cov_raw.get("standings"),
    }
    if sport == "football":
        fixtures = cov_raw.get("fixtures") or {}
        coverage.update(
            lineups=fixtures.get("lineups"),
            statistics=fixtures.get("statistics_fixtures"),
            injuries=cov_raw.get("injuries"),
        )
    else:
        stats = ((cov_raw.get("games") or {}).get("statistics") or {})
        coverage.update(statistics=stats.get("teams") if stats else None, lineups=None)
    season_value = None if current is None else current.get("year", current.get("season"))
    return LeagueInfo(
        external_id=str(lg["id"]), name=lg.get("name", ""), country=country.get("name"), type=lg.get("type"),
        current_season=None if season_value is None else str(season_value), coverage=coverage,
    )


# --- HTTP-клиент -----------------------------------------------------------


class ApiSportsClient:
    """Клиент одного вида спорта: свой хост, свои лимиты."""

    MAX_ATTEMPTS = 3
    PER_MINUTE = 10

    def __init__(
        self,
        sport: str,
        api_key: str,
        *,
        reserve: int = 10,
        initial_remaining: int | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 20.0,
    ) -> None:
        if sport not in HOSTS:
            raise ValueError(f"API-Sports не поддерживает вид спорта {sport}")
        if not api_key:
            raise ProviderError("API_SPORTS_KEY не задан")
        self.sport = sport
        self.reserve = reserve
        self._sleep = sleep
        self._clock = clock
        self._recent: deque[float] = deque()
        self.remaining_today: int | None = initial_remaining
        self.requests_made = 0
        self._http = httpx.Client(
            base_url=HOSTS[sport],
            headers={"x-apisports-key": api_key},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ApiSportsClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _throttle(self) -> None:
        """Не более PER_MINUTE запросов за скользящие 60 секунд."""
        now = self._clock()
        while self._recent and now - self._recent[0] >= 60:
            self._recent.popleft()
        if len(self._recent) >= self.PER_MINUTE:
            wait = 60 - (now - self._recent[0]) + 0.5
            logger.info("%s: пауза %.1f с из-за поминутного лимита", self.sport, wait)
            self._sleep(wait)
        self._recent.append(self._clock())

    def _request(self, path: str, params: dict[str, Any], *, counts: bool = True) -> dict[str, Any]:
        if counts:
            # Остаток неизвестен (первый запрос суток) — запрос разрешён, остаток придёт в заголовке
            if self.remaining_today is not None and self.remaining_today - 1 < self.reserve:
                raise QuotaExceeded(
                    f"{self.sport}: осталось {self.remaining_today} запросов, резерв {self.reserve} — запрос не отправлен"
                )

        last_error: ProviderError | None = None
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            if counts:
                self._throttle()
            try:
                response = self._http.get(path, params=params)
            except httpx.TimeoutException:
                last_error = ProviderError(f"{self.sport} {path}: тайм-аут", retryable=True)
            except httpx.HTTPError as exc:
                last_error = ProviderError(f"{self.sport} {path}: сетевая ошибка {type(exc).__name__}", retryable=True)
            else:
                if counts:
                    self.requests_made += 1
                remaining = response.headers.get("x-ratelimit-requests-remaining")
                if remaining is not None and remaining.lstrip("-").isdigit():
                    self.remaining_today = int(remaining)
                last_error = self._check(response, path)
                if last_error is None:
                    return response.json()
            if not last_error.retryable or attempt == self.MAX_ATTEMPTS:
                raise last_error
            backoff = 2 ** attempt
            logger.warning("%s; повтор %d через %d с", last_error, attempt + 1, backoff)
            self._sleep(backoff)
        raise last_error or ProviderError("Неизвестная ошибка")

    def _check(self, response: httpx.Response, path: str) -> ProviderError | None:
        if response.status_code == 429:
            return ProviderError(f"{self.sport} {path}: 429 Too Many Requests", retryable=True, status_code=429)
        if response.status_code >= 500:
            return ProviderError(f"{self.sport} {path}: ошибка сервера {response.status_code}", retryable=True, status_code=response.status_code)
        if response.status_code >= 400:
            return ProviderError(f"{self.sport} {path}: HTTP {response.status_code}", status_code=response.status_code)
        try:
            body = response.json()
        except ValueError:
            return ProviderError(f"{self.sport} {path}: ответ не JSON", retryable=True)
        errors = body.get("errors")
        if errors:  # API-Sports возвращает ошибки в теле при HTTP 200
            items = errors.items() if isinstance(errors, dict) else enumerate(errors)
            text = "; ".join(f"{k}: {v}" for k, v in items)
            retryable = isinstance(errors, dict) and ("rateLimit" in errors or "requests" in errors)
            return ProviderError(f"{self.sport} {path}: {text}", retryable=retryable)
        return None

    # --- методы данных -------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Статус подписки и остаток. Расходует 1 запрос суточной квоты."""
        body = self._request("/status", {})
        resp = body.get("response") or {}
        if isinstance(resp, list):
            resp = resp[0] if resp else {}
        requests = resp.get("requests") or {}
        if "current" in requests and "limit_day" in requests:
            self.remaining_today = int(requests["limit_day"]) - int(requests["current"])
        return {"subscription": resp.get("subscription"), "requests": requests}

    def leagues(self) -> list[LeagueInfo]:
        body = self._request("/leagues", {})
        return [normalize_league(item, self.sport) for item in body.get("response") or []]

    def odds_for_game(self, external_id: str) -> dict[str, Any] | None:
        """Коэффициенты одного матча (1 запрос). None — у поставщика коэффициентов нет."""
        param = "fixture" if self.sport == "football" else "game"
        body = self._request("/odds", {param: external_id})
        items = body.get("response") or []
        return items[0] if items else None

    def lineups(self, external_id: str) -> dict[str, Any]:
        """Официальные составы (только футбол, 1 запрос). confirmed — обе команды со стартовым составом."""
        if self.sport != "football":
            raise ProviderError("Составы у API-Sports доступны только для футбола")
        body = self._request("/fixtures/lineups", {"fixture": external_id})
        teams = body.get("response") or []
        confirmed = len(teams) == 2 and all(len(t.get("startXI") or []) >= 11 for t in teams)
        return {
            "confirmed": confirmed,
            "teams": [
                {
                    "name": (t.get("team") or {}).get("name"),
                    "formation": t.get("formation"),
                    "coach": (t.get("coach") or {}).get("name"),
                    "startXI": [((p.get("player") or {}).get("name"), (p.get("player") or {}).get("pos")) for p in t.get("startXI") or []],
                }
                for t in teams
            ],
        }

    def injuries(self, external_id: str) -> list[dict[str, Any]]:
        """Травмы и отсутствующие на матч (только футбол, 1 запрос; на бесплатном тарифе доступно)."""
        if self.sport != "football":
            raise ProviderError("Травмы у API-Sports доступны только для футбола")
        body = self._request("/injuries", {"fixture": external_id})
        return [
            {"teamId": str((x.get("team") or {}).get("id", "")), "player": (x.get("player") or {}).get("name"),
             "type": (x.get("player") or {}).get("type"), "reason": (x.get("player") or {}).get("reason")}
            for x in body.get("response") or []
        ]

    H2H_PATHS = {"football": ("/fixtures/headtohead", "h2h"), "hockey": ("/games/h2h", "h2h"),
                 "volleyball": ("/games/h2h", "h2h"), "basketball": ("/games", "h2h")}

    def head_to_head(self, home_id: str, away_id: str) -> list[NormalizedMatch]:
        """Все очные встречи (1 запрос; без параметра last — он закрыт на бесплатном тарифе)."""
        path, param = self.H2H_PATHS[self.sport]
        body = self._request(path, {param: f"{home_id}-{away_id}"})
        result = []
        for item in body.get("response") or []:
            try:
                result.append(normalize_game(item, self.sport))
            except (KeyError, TypeError, ValueError, ProviderError):
                continue
        return result

    def games_by_date(self, day: date) -> tuple[list[NormalizedMatch], list[str]]:
        """Все матчи за дату UTC (один запрос). Возвращает матчи и ошибки разбора отдельных записей."""
        body = self._request(GAMES_PATH[self.sport], {"date": day.isoformat(), "timezone": "UTC"})
        matches, problems = [], []
        for item in body.get("response") or []:
            try:
                matches.append(normalize_game(item, self.sport))
            except (KeyError, TypeError, ValueError, ProviderError) as exc:
                problems.append(f"{type(exc).__name__}: {exc}")
        return matches, problems
