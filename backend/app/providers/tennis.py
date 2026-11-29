"""Адаптер поставщика теннисных данных (docs.tennis-api.com через RapidAPI).

Поддерживает:
  • расписание (одиночные, парные, микст);
  • результаты завершённых матчей и счёт по сетам;
  • текущие рейтинги ATP/WTA (одиночный, парный, гонка) и историю рейтинга;
  • историю матчей игрока (включая парные и микст для учёта нагрузки);
  • личные встречи (H2H) с разбивкой по покрытиям;
  • игровые покрытия (Hard, Clay, I.hard, Carpet, Grass);
  • профили игроков (рука, рост, вес, тренер, статус, форма, лучший рейтинг);
  • предматчевые коэффициенты (Pinnacle, Marathonbet и расширенный фид).

Лимит бесплатного тарифа: 50 запросов в сутки, 4 запроса в секунду.
Ключ передаётся только в заголовках и никогда не попадает в логи.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.providers.base import (
    NormalizedMatch,
    NormalizedTeam,
    ProviderError,
    QuotaExceeded,
    ScheduleStatus,
)

logger = logging.getLogger("sportiq.providers.tennis")

PROVIDER = "tennis-api"
DEFAULT_HOST = "tennis-api-atp-wta-itf.p.rapidapi.com"

COURT_SURFACES: dict[int, str] = {
    1: "Hard",
    2: "Clay",
    3: "I.hard",
    4: "Carpet",
    5: "Grass",
}

SURFACE_LABELS_RU: dict[str, str] = {
    "Hard": "Хард",
    "Clay": "Грунт",
    "I.hard": "Хард (зал)",
    "Indoor Hard": "Хард (зал)",
    "Carpet": "Ковёр (зал)",
    "Grass": "Трава",
}

INDOOR_SURFACES = {"I.hard", "Indoor Hard", "Carpet"}

# Частые коды стран МОК (3 буквы) → ISO 3166-1 alpha-2 (для флагов на frontend)
IOC_TO_ISO2: dict[str, str] = {
    "ARG": "ar", "AUS": "au", "AUT": "at", "BEL": "be", "BLR": "by", "BOL": "bo",
    "BRA": "br", "BUL": "bg", "CAN": "ca", "CHI": "cl", "CHN": "cn", "COL": "co",
    "CRO": "hr", "CZE": "cz", "DEN": "dk", "ECU": "ec", "EGY": "eg", "ESA": "sv",
    "ESP": "es", "EST": "ee", "FIN": "fi", "FRA": "fr", "GBR": "gb", "GEO": "ge",
    "GER": "de", "GRE": "gr", "HUN": "hu", "IND": "in", "IRL": "ie", "ISR": "il",
    "ITA": "it", "JPN": "jp", "KAZ": "kz", "KOR": "kr", "LAT": "lv", "LTU": "lt",
    "MDA": "md", "MEX": "mx", "MON": "mc", "NED": "nl", "NOR": "no", "NZL": "nz",
    "PER": "pe", "POL": "pl", "POR": "pt", "ROU": "ro", "RSA": "za", "RUS": "ru",
    "SLO": "si", "SRB": "rs", "SUI": "ch", "SVK": "sk", "SWE": "se", "THA": "th",
    "TPE": "tw", "TUN": "tn", "TUR": "tr", "UKR": "ua", "URU": "uy", "USA": "us",
    "UZB": "uz", "VEN": "ve",
}

_SET_SCORE_RE = re.compile(r"^(\d+)-(\d+)(?:\((\d+)\))?$")


def ioc_to_iso2(code: str | None) -> str | None:
    if not code:
        return None
    clean = code.strip().upper()
    if len(clean) == 2:
        return clean.lower()
    return IOC_TO_ISO2.get(clean)


def normalize_surface(court: Any, court_id: int | None = None) -> tuple[int | None, str | None, bool]:
    """Возвращает (surface_id, surface_name, is_indoor)."""
    sid = court_id
    name: str | None = None
    if isinstance(court, dict):
        if sid is None and court.get("id") is not None:
            sid = _int(court.get("id"))
        raw_name = court.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            name = raw_name.strip()
    elif isinstance(court, str) and court.strip():
        name = court.strip()
    if name is None and sid is not None:
        name = COURT_SURFACES.get(sid)
    if sid is None and name:
        for k, v in COURT_SURFACES.items():
            if v.lower() == name.lower():
                sid = k
                break
    is_indoor = (sid in (3, 4)) or (name in INDOOR_SURFACES)
    return sid, name, is_indoor


def surface_label_ru(surface_name: str | None) -> str | None:
    if not surface_name:
        return None
    return SURFACE_LABELS_RU.get(surface_name, surface_name)


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
        return d if d > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def is_doubles_match(raw: dict[str, Any]) -> bool:
    """Парные и микст-матчи содержат members или '/' в именах."""
    for key in ("player1", "player2"):
        pl = raw.get(key) or {}
        if pl.get("members"):
            return True
        name = str(pl.get("name") or "")
        if "/" in name:
            return True
    return False


def parse_tennis_score(result_text: str | None) -> tuple[int | None, int | None, list[dict[str, object]]]:
    """Разбирает счёт вида '7-6(5) 6-7(3) 6-4', '7-6(4) 4-1 ret.', 'w/o'.

    Возвращает (sets_p1, sets_p2, periods). Для w/o без счёта — (None, None, []).
    """
    if not result_text:
        return None, None, []
    text = result_text.strip()
    if text.lower() in ("w/o", "wo", "walkover"):
        return None, None, []
    periods: list[dict[str, object]] = []
    sets_p1, sets_p2 = 0, 0
    for token in text.split():
        m = _SET_SCORE_RE.match(token)
        if not m:
            continue
        g1, g2 = int(m.group(1)), int(m.group(2))
        idx = len(periods) + 1
        periods.append({"label": f"{idx}-й сет", "home": g1, "away": g2})
        # Сет засчитывается как завершённый при стандартной победе в сете (или тайбрейке)
        if (g1 >= 6 or g2 >= 6) and (abs(g1 - g2) >= 2 or max(g1, g2) == 7 or m.group(3) is not None):
            if g1 > g2:
                sets_p1 += 1
            elif g2 > g1:
                sets_p2 += 1
    if not periods:
        return None, None, []
    return sets_p1, sets_p2, periods


@dataclass(frozen=True)
class TennisQuote:
    bookmaker: str
    market: str
    period: str
    side: str
    line: Decimal | None
    value: Decimal
    unit: str | None = None


@dataclass(frozen=True)
class NormalizedTennisMatch:
    match: NormalizedMatch
    tour: str  # atp | wta
    is_doubles: bool
    rank_id: int | None
    rank_name: str | None
    surface_id: int | None
    surface_name: str | None
    is_indoor: bool
    start_time_status: str
    live_match_id: str | None
    player1_country: str | None
    player2_country: str | None
    player1_members: list[dict[str, Any]] = field(default_factory=list)
    player2_members: list[dict[str, Any]] = field(default_factory=list)
    h2h_summary: dict[str, Any] | None = None
    odds: list[TennisQuote] = field(default_factory=list)
    result_type: str | None = None


@dataclass(frozen=True)
class TennisRankingEntry:
    tour: str
    group: str  # singles | doubles
    race: bool
    position: int
    points: int
    player_id: str
    player_name: str
    country: str | None
    country_code: str | None
    ranking_date: str | None


@dataclass(frozen=True)
class TennisPlayerProfile:
    external_id: str
    tour: str
    name: str
    country: str | None
    country_code: str | None
    birthday: str | None
    player_status: str | None
    current_rank: int | None
    points: int | None
    progress: int | None
    best_rank: int | None
    best_rank_date: str | None
    ranking_date: str | None
    turned_pro: str | None
    height_cm: str | None
    weight_kg: str | None
    plays: str | None
    coach: str | None
    birthplace: str | None
    residence: str | None
    form: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TennisPastMatch:
    external_id: str
    match_key: str | None
    tour: str
    date: datetime | None
    tournament_id: str | None
    tournament_name: str
    rank_id: int | None
    surface_name: str | None
    round_name: str | None
    is_doubles: bool
    winner_id: str
    winner_name: str
    loser_id: str
    loser_name: str
    winner_members: list[dict[str, Any]] = field(default_factory=list)
    loser_members: list[dict[str, Any]] = field(default_factory=list)
    result: str | None = None
    result_type: str | None = None


def _extract_upcoming_odds(raw: dict[str, Any]) -> list[TennisQuote]:
    quotes: list[TennisQuote] = []
    p1 = raw.get("player1") or {}
    p2 = raw.get("player2") or {}
    bm_p1 = p1.get("oddBookmaker")
    bm_p2 = p2.get("oddBookmaker")
    o1, o2 = _decimal(p1.get("odd")), _decimal(p2.get("odd"))
    if bm_p1 and o1:
        quotes.append(TennisQuote(str(bm_p1), "win", "match", "home", None, o1))
    if bm_p2 and o2:
        quotes.append(TennisQuote(str(bm_p2), "win", "match", "away", None, o2))

    row = raw.get("odds")
    if isinstance(row, dict) and row.get("bookmaker"):
        bm = str(row["bookmaker"])
        id1_o = str(row.get("id1_o") or "")
        id2_o = str(row.get("id2_o") or "")
        p1_id = str(p1.get("id") or "")
        p2_id = str(p2.get("id") or "")
        k1, k2 = _decimal(row.get("k1")), _decimal(row.get("k2"))
        # Порядок id1_o/id2_o может отличаться от player1/player2
        if id1_o and id1_o == p2_id and id2_o == p1_id:
            home_k, away_k = k2, k1
        else:
            home_k, away_k = k1, k2
        if home_k:
            quotes.append(TennisQuote(bm, "win", "match", "home", None, home_k))
        if away_k:
            quotes.append(TennisQuote(bm, "win", "match", "away", None, away_k))

        total_line = _decimal(row.get("total"))
        total_unit = row.get("totalUnit")
        ktb, ktm = _decimal(row.get("ktb")), _decimal(row.get("ktm"))
        period = "match_sets" if total_unit == "sets" else ("match_games" if total_unit == "games" else "match")
        if total_line is not None:
            if ktb:
                quotes.append(TennisQuote(bm, "total", period, "over", total_line, ktb, unit=total_unit))
            if ktm:
                quotes.append(TennisQuote(bm, "total", period, "under", total_line, ktm, unit=total_unit))
    return quotes


def normalize_upcoming_match(raw: dict[str, Any], tour_override: str | None = None) -> NormalizedTennisMatch | None:
    """Нормализует запись из /tennis/v2/upcoming/matches или /fixtures.

    Если время начала ещё не назначено (startTimeStatus='not_scheduled' и date=None),
    берётся дата начала турнира только как ориентир? Нет — по правилам документации
    нельзя подставлять дату старта турнира вместо времени матча, поэтому при date=None
    возвращает None (матч без расписанного времени не попадает в сетку).
    """
    start_dt = _parse_iso(raw.get("startTime") or raw.get("date"))
    if start_dt is None:
        return None
    tour = (tour_override or raw.get("type") or "atp").lower()
    t = raw.get("tournament") or {}
    rank_obj = t.get("rank") or {}
    rank_id = _int(t.get("rankId") if t.get("rankId") is not None else raw.get("rank") or rank_obj.get("id"))
    rank_name = rank_obj.get("name") if isinstance(rank_obj, dict) else None

    surface_id, surface_name, is_indoor = normalize_surface(
        t.get("court") or raw.get("court"),
        _int(t.get("courtId")),
    )

    p1 = raw.get("player1") or {}
    p2 = raw.get("player2") or {}
    p1_country = p1.get("countryAcr")
    p2_country = p2.get("countryAcr")
    t_country_details = t.get("countryDetails") or {}
    t_country_name = t_country_details.get("name") if isinstance(t_country_details, dict) else None
    t_country_acr = t.get("country") if isinstance(t.get("country"), str) else t.get("countryAcr")
    venue_raw = t.get("venue") or raw.get("venue")
    venue_name = venue_raw.get("name") if isinstance(venue_raw, dict) else (venue_raw if isinstance(venue_raw, str) else None)
    city = t.get("city") or raw.get("city")
    if not city and isinstance(venue_raw, dict):
        city = venue_raw.get("city")

    round_obj = raw.get("round") or {}
    round_name = round_obj.get("name") if isinstance(round_obj, dict) else None
    season = str(start_dt.year)
    if t.get("date"):
        t_dt = _parse_iso(t.get("date"))
        if t_dt:
            season = str(t_dt.year)

    ext_id = str(raw.get("matchId") or raw.get("id") or "")
    nm = NormalizedMatch(
        provider=PROVIDER,
        external_id=ext_id,
        sport="tennis",
        league_external_id=str(t.get("id") or ""),
        league_name=str(t.get("name") or ""),
        season=season,
        start_time=start_dt,
        status="upcoming",
        provider_status=str(raw.get("startTimeStatus") or "scheduled"),
        home=NormalizedTeam(external_id=str(p1.get("id") or ""), name=str(p1.get("name") or "—")),
        away=NormalizedTeam(external_id=str(p2.get("id") or ""), name=str(p2.get("name") or "—")),
        round=round_name,
        venue=str(venue_name) if venue_name else None,
        city=str(city) if city else None,
        country=t_country_name or t_country_acr,
        country_code=ioc_to_iso2(t_country_acr),
    )
    return NormalizedTennisMatch(
        match=nm,
        tour=tour,
        is_doubles=is_doubles_match(raw),
        rank_id=rank_id,
        rank_name=rank_name,
        surface_id=surface_id,
        surface_name=surface_name,
        is_indoor=is_indoor,
        start_time_status=str(raw.get("startTimeStatus") or "scheduled"),
        live_match_id=raw.get("liveMatchId"),
        player1_country=p1_country,
        player2_country=p2_country,
        player1_members=list(p1.get("members") or []),
        player2_members=list(p2.get("members") or []),
        h2h_summary=raw.get("h2hSummary") if isinstance(raw.get("h2hSummary"), dict) else None,
        odds=_extract_upcoming_odds(raw),
    )


def normalize_result_match(raw: dict[str, Any], tour: str) -> NormalizedTennisMatch | None:
    """Нормализует завершённый матч из /tennis/v2/{atp|wta}/results/{date}.

    В результатах player1 всегда победитель, player2 — проигравший.
    """
    start_dt = _parse_iso(raw.get("date"))
    if start_dt is None:
        return None
    t = raw.get("tournament") or {}
    rank_obj = t.get("rank") or {}
    rank_id = _int(t.get("rankId") if t.get("rankId") is not None else (rank_obj.get("id") if isinstance(rank_obj, dict) else None))
    rank_name = rank_obj.get("name") if isinstance(rank_obj, dict) else None
    surface_id, surface_name, is_indoor = normalize_surface(t.get("court"), _int(t.get("courtId")))

    p1 = raw.get("player1") or {}
    p2 = raw.get("player2") or {}
    result_type = str(raw.get("result_type") or "completed").lower()
    sets_p1, sets_p2, periods = parse_tennis_score(raw.get("result"))
    if sets_p1 is None and result_type == "walkover":
        status: ScheduleStatus = "finished"
    else:
        status = "finished"

    t_country_acr = t.get("countryAcr")
    round_obj = raw.get("round") or {}
    round_name = round_obj.get("name") if isinstance(round_obj, dict) else None

    ext_id = str(raw.get("matchKey") or raw.get("matchId") or raw.get("id") or "")
    nm = NormalizedMatch(
        provider=PROVIDER,
        external_id=ext_id,
        sport="tennis",
        league_external_id=str(t.get("id") or raw.get("tournamentId") or ""),
        league_name=str(t.get("name") or ""),
        season=str(start_dt.year),
        start_time=start_dt,
        status=status,
        provider_status=result_type,
        home=NormalizedTeam(external_id=str(p1.get("id") or raw.get("player1Id") or ""), name=str(p1.get("name") or "—")),
        away=NormalizedTeam(external_id=str(p2.get("id") or raw.get("player2Id") or ""), name=str(p2.get("name") or "—")),
        score_home=sets_p1,
        score_away=sets_p2,
        periods=periods,
        round=round_name,
        country=t_country_acr,
        country_code=ioc_to_iso2(t_country_acr),
    )
    return NormalizedTennisMatch(
        match=nm,
        tour=tour.lower(),
        is_doubles=is_doubles_match(raw),
        rank_id=rank_id,
        rank_name=rank_name,
        surface_id=surface_id,
        surface_name=surface_name,
        is_indoor=is_indoor,
        start_time_status="finished",
        live_match_id=raw.get("matchKey"),
        player1_country=p1.get("countryAcr"),
        player2_country=p2.get("countryAcr"),
        player1_members=list(p1.get("members") or []),
        player2_members=list(p2.get("members") or []),
        result_type=result_type,
    )


def normalize_past_match(raw: dict[str, Any], tour: str) -> TennisPastMatch:
    t = raw.get("tournament") or {}
    _, surface_name, _ = normalize_surface(t.get("court"), _int(t.get("courtId")))
    round_obj = raw.get("round") or {}
    p1 = raw.get("player1") or {}
    p2 = raw.get("player2") or {}
    return TennisPastMatch(
        external_id=str(raw.get("matchId") or raw.get("id") or ""),
        match_key=raw.get("matchKey"),
        tour=tour.lower(),
        date=_parse_iso(raw.get("date")),
        tournament_id=str(t.get("id") or raw.get("tournamentId") or "") or None,
        tournament_name=str(t.get("name") or ""),
        rank_id=_int(t.get("rankId")),
        surface_name=surface_name,
        round_name=round_obj.get("name") if isinstance(round_obj, dict) else None,
        is_doubles=is_doubles_match(raw),
        winner_id=str(p1.get("id") or raw.get("player1Id") or ""),
        winner_name=str(p1.get("name") or "—"),
        loser_id=str(p2.get("id") or raw.get("player2Id") or ""),
        loser_name=str(p2.get("name") or "—"),
        winner_members=list(p1.get("members") or []),
        loser_members=list(p2.get("members") or []),
        result=raw.get("result"),
        result_type=raw.get("result_type"),
    )


def normalize_player_profile(raw: dict[str, Any], tour: str) -> TennisPlayerProfile:
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    info = data.get("information") if isinstance(data.get("information"), dict) else {}
    country_obj = data.get("country") if isinstance(data.get("country"), dict) else {}
    best_rank = data.get("bestRank") if isinstance(data.get("bestRank"), dict) else {}
    cur_rank_obj = data.get("curRank") if isinstance(data.get("curRank"), dict) else {}
    acr = data.get("countryAcr") or country_obj.get("acronym")
    return TennisPlayerProfile(
        external_id=str(data.get("id") or ""),
        tour=tour.lower(),
        name=str(data.get("name") or "—"),
        country=country_obj.get("name") or acr,
        country_code=ioc_to_iso2(acr),
        birthday=data.get("birthday"),
        player_status=data.get("playerStatus"),
        current_rank=_int(data.get("currentRank") or cur_rank_obj.get("position")),
        points=_int(data.get("points")),
        progress=_int(data.get("progress")),
        best_rank=_int(best_rank.get("position")),
        best_rank_date=best_rank.get("date"),
        ranking_date=data.get("rankingDate") or cur_rank_obj.get("date"),
        turned_pro=info.get("turnedPro"),
        height_cm=str(info.get("height") or data.get("height") or "") or None,
        weight_kg=str(info.get("weight") or "") or None,
        plays=info.get("plays"),
        coach=data.get("coach") or info.get("coach"),
        birthplace=info.get("birthplace"),
        residence=info.get("residence"),
        form=[str(x).lower() for x in (data.get("form") or []) if x],
    )


def normalize_ranking_entry(raw: dict[str, Any], tour: str, group: str, race: bool) -> TennisRankingEntry:
    pl = raw.get("player") or {}
    country_obj = pl.get("country") if isinstance(pl.get("country"), dict) else {}
    acr = pl.get("countryAcr") or country_obj.get("acronym")
    pts = raw.get("racePoints") if race and raw.get("racePoints") is not None else raw.get("rankingPoints", raw.get("point"))
    return TennisRankingEntry(
        tour=tour.lower(),
        group=group,
        race=race,
        position=int(raw.get("position") or 0),
        points=int(pts or 0),
        player_id=str(pl.get("id") or ""),
        player_name=str(pl.get("name") or "—"),
        country=country_obj.get("name") or acr,
        country_code=ioc_to_iso2(acr),
        ranking_date=raw.get("date"),
    )


# --- HTTP-клиент -----------------------------------------------------------


class TennisApiClient:
    """HTTP-клиент docs.tennis-api.com (RapidAPI) с контролем квоты, троттлингом и повторами."""

    MAX_ATTEMPTS = 3
    MIN_INTERVAL_SEC = 0.28  # <= 4 req/sec на бесплатном тарифе

    def __init__(
        self,
        api_key: str,
        *,
        host: str = DEFAULT_HOST,
        daily_limit: int = 50,
        reserve: int = 5,
        initial_remaining: int | None = None,
        on_quota_update: Callable[[int | None], None] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 20.0,
    ) -> None:
        if not api_key:
            raise ProviderError("TENNIS_API_KEY не задан")
        self.sport = "tennis"
        self.host = host
        self.reserve = reserve
        self.daily_limit = daily_limit
        self._on_quota_update = on_quota_update
        self._sleep = sleep
        self._clock = clock
        self._last_request_at: float | None = None
        self.remaining_today: int | None = initial_remaining if initial_remaining is not None else daily_limit
        self.requests_made = 0
        self._cache: dict[tuple[str, tuple[tuple[str, Any], ...]], Any] = {}
        self._http = httpx.Client(
            base_url=f"https://{host}",
            headers={"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": host},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> TennisApiClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            elapsed = self._clock() - self._last_request_at
            if elapsed < self.MIN_INTERVAL_SEC:
                self._sleep(self.MIN_INTERVAL_SEC - elapsed)
        self._last_request_at = self._clock()

    def _request(self, path: str, params: dict[str, Any] | None = None, *, use_cache: bool = True) -> dict[str, Any]:
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        cache_key = (path, tuple(sorted(clean_params.items())))
        if use_cache and cache_key in self._cache:
            return self._cache[cache_key]

        last_error: ProviderError | None = None
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            if self.remaining_today is not None and self.remaining_today - 1 < self.reserve:
                raise QuotaExceeded(
                    f"tennis-api: осталось {self.remaining_today} запросов, резерв {self.reserve} — запрос не отправлен"
                )
            self._throttle()
            response: httpx.Response | None = None
            try:
                response = self._http.get(path, params=clean_params)
            except httpx.TimeoutException:
                last_error = ProviderError(f"tennis-api {path}: тайм-аут", retryable=True)
            except httpx.HTTPError as exc:
                last_error = ProviderError(f"tennis-api {path}: сетевая ошибка {type(exc).__name__}", retryable=True)
            else:
                self.requests_made += 1
                remaining = response.headers.get("x-ratelimit-requests-remaining")
                if remaining is not None and remaining.lstrip("-").isdigit():
                    self.remaining_today = int(remaining)
                elif self.remaining_today is not None:
                    # Если поставщик не прислал заголовок, ведём консервативный
                    # локальный счёт, начиная с дневного лимита тарифа.
                    self.remaining_today = max(0, self.remaining_today - 1)
                if self._on_quota_update is not None:
                    try:
                        self._on_quota_update(self.remaining_today)
                    except Exception:  # noqa: BLE001 — запрос уже потрачен, повторять его нельзя
                        logger.exception("Не удалось сохранить остаток квоты tennis-api")
                if response.status_code == 429 and self.remaining_today is not None and self.remaining_today <= self.reserve:
                    raise QuotaExceeded(
                        f"tennis-api: суточная квота исчерпана или достигнут резерв ({self.remaining_today})"
                    )
                last_error = self._check(response, path)
                if last_error is None:
                    body = response.json()
                    if use_cache and isinstance(body, dict):
                        self._cache[cache_key] = body
                    return body
            if not last_error.retryable or attempt == self.MAX_ATTEMPTS:
                raise last_error
            retry_after = response.headers.get("retry-after") if response is not None else None
            backoff = int(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt
            logger.warning("%s; повтор %d через %d с", last_error, attempt + 1, backoff)
            self._sleep(backoff)
        raise last_error or ProviderError("Неизвестная ошибка tennis-api")

    def _check(self, response: httpx.Response, path: str) -> ProviderError | None:
        if response.status_code == 429:
            return ProviderError(f"tennis-api {path}: 429 Too Many Requests", retryable=True, status_code=429)
        if response.status_code >= 500:
            return ProviderError(f"tennis-api {path}: ошибка сервера {response.status_code}", retryable=True, status_code=response.status_code)
        if response.status_code == 403:
            return ProviderError(f"tennis-api {path}: 403 доступ ограничен тарифом или ключом", status_code=403)
        if response.status_code >= 400:
            return ProviderError(f"tennis-api {path}: HTTP {response.status_code}", status_code=response.status_code)
        try:
            body = response.json()
        except ValueError:
            return ProviderError(f"tennis-api {path}: ответ не JSON", retryable=True)
        if isinstance(body, dict) and body.get("error") is True:
            return ProviderError(f"tennis-api {path}: {body.get('message') or 'ошибка ответа'}")
        return None

    # --- расписание и результаты ---------------------------------------------

    def upcoming_matches(
        self,
        *,
        tour: str | None = None,
        date_only: date | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        group: str | None = None,
        include_all: bool = False,
        page: int = 1,
        limit: int = 100,
    ) -> tuple[list[NormalizedTennisMatch], bool]:
        """Ближайшие матчи (одиночные/парные) с коэффициентами, покрытием и H2H."""
        path = f"/tennis/v2/upcoming/matches/{tour.lower()}" if tour else "/tennis/v2/upcoming/matches"
        params: dict[str, Any] = {
            "include": "all,fixtureDetails,metadata",
            "page": page,
            "limit": limit,
            "sortBy": "startTime",
        }
        if date_only:
            params["dateOnly"] = date_only.isoformat()
        elif date_from and date_to:
            params["dateFrom"] = date_from.isoformat()
            params["dateTo"] = date_to.isoformat()
        if group:
            params["group"] = group
        if include_all:
            params["includeAll"] = "true"
        body = self._request(path, params)
        rows = [
            item for raw in (body.get("matches") or [])
            if (item := normalize_upcoming_match(raw, tour_override=tour)) is not None
        ]
        return rows, bool(body.get("hasNextPage"))

    def fixtures_by_date(
        self,
        tour: str,
        day: date,
        *,
        group: str = "both",
        page: int = 1,
        page_size: int = 100,
    ) -> tuple[list[NormalizedTennisMatch], bool]:
        tour = tour.lower()
        params = {
            "include": "round,tournament,tournament.court,tournament.rank,tournament.country,h2h",
            "filter": f"PlayerGroup:{group}",
            "pageNo": page,
            "pageSize": page_size,
        }
        body = self._request(f"/tennis/v2/{tour}/fixtures/{day.isoformat()}", params)
        rows = [
            item for raw in (body.get("data") or [])
            if (item := normalize_upcoming_match(raw, tour_override=tour)) is not None
        ]
        return rows, bool(body.get("hasNextPage"))

    def results_by_date(
        self,
        tour: str,
        day: date,
        *,
        group: str = "both",
        page: int = 1,
        page_size: int = 100,
    ) -> tuple[list[NormalizedTennisMatch], bool]:
        tour = tour.lower()
        params = {
            "filter": f"PlayerGroup:{group}",
            "pageNo": page,
            "pageSize": page_size,
        }
        body = self._request(f"/tennis/v2/{tour}/results/{day.isoformat()}", params)
        rows = [
            item for raw in (body.get("data") or [])
            if (item := normalize_result_match(raw, tour)) is not None
        ]
        return rows, bool(body.get("hasNextPage"))

    def match_detail(self, match_id: str, *, tour: str | None = None, source: str | None = None) -> dict[str, Any]:
        params = {"type": tour.lower() if tour else None, "source": source}
        return self._request(f"/tennis/v2/matches/{match_id}", params)

    def match_live(self, match_id: str, *, tour: str | None = None) -> dict[str, Any]:
        params = {"type": tour.lower() if tour else None, "source": "today"}
        return self._request(f"/tennis/v2/matches/{match_id}/live", params, use_cache=False)

    def match_odds(self, match_id: str, *, tour: str | None = None, source: str | None = None) -> list[dict[str, Any]]:
        params = {"type": tour.lower() if tour else None, "source": source}
        body = self._request(f"/tennis/v2/matches/{match_id}/odds", params, use_cache=False)
        return list(body.get("odds") or [])

    # --- рейтинги и профили игроков ------------------------------------------

    def rankings(
        self,
        tour: str,
        *,
        group: str = "singles",
        race: bool = False,
        page: int = 1,
        page_size: int = 100,
    ) -> tuple[list[TennisRankingEntry], bool]:
        tour = tour.lower()
        params: dict[str, Any] = {"pageNo": page, "pageSize": page_size}
        if race and group == "singles":
            params["race"] = "true"
        body = self._request(f"/tennis/v2/{tour}/ranking/{group}", params)
        entries = [
            normalize_ranking_entry(raw, tour, group, race)
            for raw in (body.get("data") or [])
        ]
        return entries, bool(body.get("hasNextPage"))

    def player_profile(self, tour: str, player_id: str | int) -> TennisPlayerProfile | None:
        body = self._request(
            f"/tennis/v2/{tour.lower()}/player/profile/{player_id}",
            {"include": "form,ranking,country"},
        )
        if not body or not (body.get("data") or body.get("id")):
            return None
        return normalize_player_profile(body, tour)

    def player_past_matches(
        self,
        tour: str,
        player_id: str | int,
        *,
        group: str = "both",
        include_stats: bool = False,
        page: int = 1,
        page_size: int = 30,
    ) -> list[TennisPastMatch]:
        include = "round,tournament.court,tournament.rank" + (",stat" if include_stats else "")
        body = self._request(
            f"/tennis/v2/{tour.lower()}/player/past-matches/{player_id}",
            {"include": include, "filter": f"PlayerGroup:{group}", "pageNo": page, "pageSize": page_size},
        )
        return [normalize_past_match(raw, tour) for raw in (body.get("data") or [])]

    def player_surface_summary(self, tour: str, player_id: str | int) -> list[dict[str, Any]]:
        body = self._request(f"/tennis/v2/{tour.lower()}/player/surface-summary/{player_id}")
        return list(body.get("data") or [])

    # --- личные встречи (H2H) и поиск ----------------------------------------

    def h2h_info(self, tour: str, player1_id: str | int, player2_id: str | int, *, include_all: bool = False) -> list[dict[str, Any]]:
        params = {"includeAll": "true"} if include_all else {}
        body = self._request(f"/tennis/v2/{tour.lower()}/h2h/info/{player1_id}/{player2_id}", params)
        return list(body.get("data") or [])

    def h2h_matches(
        self,
        tour: str,
        player1_id: str | int,
        player2_id: str | int,
        *,
        surface: str | None = None,
        include_all: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "include": "round,tournament,tournament.court",
            "pageNo": page,
            "pageSize": page_size,
        }
        if surface:
            params["surface"] = surface
        if include_all:
            params["includeAll"] = "true"
        body = self._request(f"/tennis/v2/{tour.lower()}/h2h/matches/{player1_id}/{player2_id}", params)
        entries: list[dict[str, Any]] = []
        for raw in body.get("data") or []:
            dt = _parse_iso(raw.get("date"))
            t = raw.get("tournament") or {}
            _, s_name, _ = normalize_surface(t.get("court"), _int(t.get("courtId")))
            p1 = raw.get("player1") or {}
            p2 = raw.get("player2") or {}
            entries.append({
                "date": dt.date().isoformat() if dt else "",
                "tournament": t.get("name") or "",
                "surface": surface_label_ru(s_name) or s_name,
                "homeTeam": p1.get("name") or "—",
                "awayTeam": p2.get("name") or "—",
                "score": raw.get("result") or "—",
                "winner": "home",  # в ответах h2h/matches player1 всегда победитель
                "winnerId": str(p1.get("id") or raw.get("player1Id") or ""),
            })
        return entries

    def search_players(self, query: str) -> list[dict[str, Any]]:
        body = self._request("/tennis/v2/search", {"search": query})
        return list(body.get("data") or body.get("players") or [])

    def tournaments_calendar(self, tour: str, year: int, *, page: int = 1, page_size: int = 100) -> list[dict[str, Any]]:
        body = self._request(
            f"/tennis/v2/{tour.lower()}/tournament/calendar/{year}",
            {"pageNo": page, "pageSize": page_size},
        )
        return list(body.get("data") or [])
