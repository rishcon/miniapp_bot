"""SerpApi: Google Sports API (engine=google_sports) и Google Search API (engine=google).

Документация (изучена 29.11.2026): serpapi.com/google-sports-api, /google-sports-league-results,
/google-sports-team-results, /sports-results, /account-api, /search-api.

  • GET https://serpapi.com/search.json, параметр engine.
  • google_sports: kgmid (обязателен), sp ∈ {ft, bs, bb, cr, af, ih, rg} (ft — футбол, bs — баскетбол,
    ih — хоккей; волейбола и тенниса в списке нет), type ∈ {league, team, game},
    tab ∈ {gm, sn, pl, br, st, rn, ov} (обязателен для league/team), season_kgmid, hl, gl, mpd/moa/mob.
  • Account API (https://serpapi.com/account.json) бесплатный; ответ содержит api_key и e-mail —
    наружу отдаются только поля квоты.
  • Кешированные SerpApi поиски квоту не тратят, кеш SerpApi живёт 1 час; no_cache не используется.
Ключ не попадает в логи, тексты ошибок и сохранённые параметры.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.providers.base import ProviderError

logger = logging.getLogger("sportiq.providers.serpapi")


class RedactApiKey(logging.Filter):
    """SerpApi принимает ключ только параметром URL, а httpx логирует URL запросов на уровне INFO.
    Фильтр вычищает api_key из любых записей логов (защита, даже если подробные логи включены)."""

    _pattern = __import__("re").compile(r"api_key=[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.msg = record.getMessage()
            record.args = ()
        if isinstance(record.msg, str) and "api_key=" in record.msg:
            record.msg = self._pattern.sub("api_key=***", record.msg)
        return True


def install_log_redaction() -> None:
    for name in ("httpx", "httpcore", "httpx2"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactApiKey) for f in lg.filters):
            lg.addFilter(RedactApiKey())


install_log_redaction()

SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"

SPORT_CODES = {"football": "ft", "basketball": "bs", "hockey": "ih"}  # волейбол и теннис не поддерживаются engine=google_sports
TABS = {"games": "gm", "standings": "sn", "players": "pl", "brackets": "br", "stats": "st", "rankings": "rn"}

# Поля Account API, которые можно хранить и показывать (без api_key, e-mail, id аккаунта)
ACCOUNT_FIELDS = ("plan_name", "searches_per_month", "plan_searches_left", "extra_credits", "total_searches_left",
                  "this_month_usage", "this_hour_searches", "account_rate_limit_per_hour", "plan_renewal_date",
                  "account_status")


class SerpApiError(ProviderError):
    """Ошибка SerpApi. billed — мог ли запрос списать квоту (консервативно)."""

    def __init__(self, message: str, *, retryable: bool = False, status_code: int | None = None, billed: bool = False) -> None:
        super().__init__(message, retryable=retryable, status_code=status_code)
        self.billed = billed


def public_params(params: dict[str, Any]) -> dict[str, Any]:
    """Параметры без ключа — для кеша, журнала и логов."""
    return {k: v for k, v in sorted(params.items()) if k != "api_key" and v is not None}


def sanitize(body: dict[str, Any]) -> dict[str, Any]:
    """Удаляет из ответа всё, что может содержать ключ: search_parameters.api_key и ссылки с api_key."""
    clean = dict(body)
    if isinstance(clean.get("search_parameters"), dict):
        clean["search_parameters"] = {k: v for k, v in clean["search_parameters"].items() if k != "api_key"}
    meta = clean.get("search_metadata")
    if isinstance(meta, dict):
        clean["search_metadata"] = {k: v for k, v in meta.items() if k in ("id", "status", "created_at", "processed_at", "total_time_taken")}
    return clean


class SerpApiClient:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None, timeout: float = 60.0) -> None:
        if not api_key:
            raise SerpApiError("SERPAPI_KEY не задан")
        self._key = api_key
        self._http = httpx.Client(timeout=timeout, transport=transport, headers={"User-Agent": "SPORTIQ/0.1"})
        self.billed_requests = 0

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SerpApiClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, url: str, params: dict[str, Any], *, billed: bool) -> dict[str, Any]:
        try:
            response = self._http.get(url, params={**params, "api_key": self._key})
        except httpx.TimeoutException as exc:
            raise SerpApiError("SerpApi: тайм-аут", retryable=True, billed=billed) from exc
        except httpx.HTTPError as exc:
            raise SerpApiError(f"SerpApi: сетевая ошибка {type(exc).__name__}", retryable=True) from exc
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {}
        message = str(body.get("error") or "")[:300].replace(self._key, "***")
        if status == 401:
            raise SerpApiError("SerpApi 401: неверный ключ", status_code=401)
        if status == 403:
            raise SerpApiError(f"SerpApi 403: доступ запрещён ({message})", status_code=403)
        if status == 429:
            raise SerpApiError(f"SerpApi 429: превышен лимит ({message})", retryable=True, status_code=429)
        if status >= 500:
            raise SerpApiError(f"SerpApi {status}: ошибка сервера", retryable=True, status_code=status, billed=billed)
        if status >= 400:
            raise SerpApiError(f"SerpApi {status}: {message}", status_code=status, billed=billed)
        if message:
            # Например, «Google hasn't returned any results for this query» — HTTP 200 с error
            raise SerpApiError(f"SerpApi: {message}", status_code=status, billed=billed)
        return body

    def account(self) -> dict[str, Any]:
        """Остаток квоты (бесплатно). Возвращаются только поля квоты."""
        body = self._get(ACCOUNT_URL, {}, billed=False)
        return {k: body.get(k) for k in ACCOUNT_FIELDS}

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        """Платный поиск (google_sports или google). Ответ очищен от ключа."""
        self.billed_requests += 1
        return sanitize(self._get(SEARCH_URL, params, billed=True))


def sports_params(kgmid: str, sport: str, entity: str, tab: str | None, *, season_kgmid: str | None = None,
                  hl: str = "en", gl: str = "us") -> dict[str, Any]:
    if sport not in SPORT_CODES:
        raise SerpApiError(f"Google Sports API не поддерживает вид спорта {sport}")
    params: dict[str, Any] = {"engine": "google_sports", "kgmid": kgmid, "sp": SPORT_CODES[sport], "type": entity,
                              "hl": hl, "gl": gl}
    if tab:
        params["tab"] = TABS.get(tab, tab)
    if season_kgmid:
        params["season_kgmid"] = season_kgmid
    return params
