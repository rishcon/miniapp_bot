"""The Odds API (the-odds-api.com): цены Pinnacle и бирж — для честной вероятности исхода.

Запрос — лига целиком: GET /v4/sports/{sport}/odds?regions=eu&markets=…; стоимость — число рынков × регионов
(заголовки x-requests-last, x-requests-remaining). Ставки в этих конторах не делаются — только оценка цены."""

from __future__ import annotations

from typing import Any

import httpx

BASE = "https://api.the-odds-api.com/v4"

# Турниры каталога → ключи The Odds API. Хоккей не подключён: у Pinnacle победа и тотал — с овертаймом,
# а у нас — основное время.
SPORT_KEYS = {
    "fb-uefa-champions-league": "soccer_uefa_champs_league", "fb-uefa-europa-league": "soccer_uefa_europa_league",
    "fb-uefa-conference-league": "soccer_uefa_europa_conference_league", "fb-uefa-nations-league": "soccer_uefa_nations_league",
    "fb-eng-premier-league": "soccer_epl", "fb-eng-championship": "soccer_efl_champ", "fb-eng-league-one": "soccer_england_league1",
    "fb-esp-la-liga": "soccer_spain_la_liga", "fb-esp-segunda": "soccer_spain_segunda_division",
    "fb-ita-serie-a": "soccer_italy_serie_a", "fb-ita-serie-b": "soccer_italy_serie_b",
    "fb-ger-bundesliga": "soccer_germany_bundesliga", "fb-ger-2-bundesliga": "soccer_germany_bundesliga2",
    "fb-fra-ligue-1": "soccer_france_ligue_one", "fb-fra-ligue-2": "soccer_france_ligue_two",
    "fb-por-primeira": "soccer_portugal_primeira_liga", "fb-ned-eredivisie": "soccer_netherlands_eredivisie",
    "fb-tur-super-lig": "soccer_turkey_super_league", "fb-sui-super-league": "soccer_switzerland_superleague",
    "fb-ksa-pro-league": "soccer_saudi_arabia_pro_league", "fb-usa-mls": "soccer_usa_mls",
    "bk-nba": "basketball_nba", "bk-euroleague-men": "basketball_euroleague", "bk-aus-nbl": "basketball_nbl",
}
SHARP_BOOKS = ("pinnacle", "betfair_ex_eu", "matchbook")  # по порядку предпочтения
BOOK_NAMES = {"pinnacle": "Pinnacle", "betfair_ex_eu": "Betfair", "matchbook": "Matchbook"}


class OddsApiError(RuntimeError):
    pass


def fetch_odds(key: str, sport_key: str, markets: str = "h2h,totals,spreads",
               transport: httpx.BaseTransport | None = None) -> tuple[list[dict[str, Any]], int | None, int]:
    """(события, остаток кредитов, стоимость запроса)."""
    with httpx.Client(timeout=30, transport=transport) as http:
        r = http.get(f"{BASE}/sports/{sport_key}/odds",
                     params={"apiKey": key, "regions": "eu", "markets": markets, "oddsFormat": "decimal",
                             "bookmakers": ",".join(SHARP_BOOKS)})
    if r.status_code in (401, 403, 429):
        raise OddsApiError(f"HTTP {r.status_code}: {r.text[:120]}")
    r.raise_for_status()

    def num(h: str) -> int | None:
        v = r.headers.get(h)
        try:
            return int(float(v)) if v is not None else None
        except ValueError:
            return None

    return r.json(), num("x-requests-remaining"), num("x-requests-last") or 0
