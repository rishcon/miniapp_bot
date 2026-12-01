"""Нормализованные структуры Flashscore (не таблицы БД).

Принципы:
- отсутствующее значение — None, а не 0;
- исходные подписи и коды поставщика сохраняются рядом с нормализованными;
- неизвестные поля не интерпретируются, а складываются в `extra`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PROVIDER = "flashscore"
FORMAT_VERSION = "fs-2026-11"  # версия разбора; повышать при изменении нормализаторов


@dataclass
class TeamRef:
    id: str | None
    name: str | None
    slug: str | None = None
    logo: str | None = None
    short_name: str | None = None
    event_participant_id: str | None = None  # ID участника конкретного события (JA/JB, eventParticipants.id)


@dataclass
class Score:
    home: int | None = None
    away: int | None = None
    ht_home: int | None = None
    ht_away: int | None = None
    pen_home: int | None = None
    pen_away: int | None = None
    sh_home: int | None = None  # второй тайм (BC/BD в списках матчей)
    sh_away: int | None = None
    regular_home: int | None = None  # счёт без учёта серии пенальти, если поставщик его дал
    regular_away: int | None = None
    display: str | None = None  # как показано поставщиком (в H2H победитель серии получает +1)
    # Сырые поля счёта по частям из списков матчей (BA…BJ, AT/AU). Значение зависит от вида спорта:
    # футбол — BC/BD второй тайм; хоккей — BA/BB, BC/BD, BE/BF периоды, BG/BH овертайм, AT/AU основное время.
    parts: dict[str, int] = field(default_factory=dict)


@dataclass
class MatchInfo:
    id: str
    start_ts: int | None
    status: str  # upcoming | live | finished | postponed | cancelled
    status_code: str | None  # AB
    stage_code: str | None  # AC — детальная стадия
    stage_text: str | None
    home: TeamRef
    away: TeamRef
    score: Score = field(default_factory=Score)
    round: str | None = None
    tournament_name: str | None = None
    tournament_short: str | None = None
    country_name: str | None = None
    country_id: str | None = None
    template_id: str | None = None
    tournament_id: str | None = None
    stage_id: str | None = None
    venue: str | None = None
    city: str | None = None
    referee: str | None = None
    attendance: int | None = None
    capacity: int | None = None
    category: str = ""  # results | fixtures | h2h | summary | standings_form
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class StandingRow:
    position: int | None
    team: TeamRef
    played: int | None
    wins: int | None
    draws: int | None
    losses: int | None
    goals_for: int | None
    goals_against: int | None
    points: int | None
    zone_code: str | None = None
    zone_label: str | None = None
    zone_color: str | None = None
    highlighted: bool = False
    form: list[dict[str, Any]] = field(default_factory=list)  # последние матчи (до 5), без предстоящего
    next_match: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class StandingsTable:
    title: str | None
    kind: str | None  # «Итого» (общая); дом/выезд в сохранённых HAR не встречались
    rows: list[StandingRow]
    zones: list[dict[str, str]]
    columns: list[dict[str, str]]
    tiebreak_note: str | None = None


@dataclass
class StatLine:
    period: str  # match | 1st_half | 2nd_half | <исходная подпись>
    period_label: str
    group: str | None
    provider_id: str | None
    key: str
    label: str
    home_text: str | None
    away_text: str | None
    home_value: float | None
    away_value: float | None
    unit: str  # count | percent | xg
    home_success: int | None = None
    home_attempts: int | None = None
    away_success: int | None = None
    away_attempts: int | None = None


@dataclass
class Incident:
    id: str | None
    side: str | None  # home | away
    period: str | None
    minute_text: str | None
    minute: int | None
    added_time: int | None
    kind: str  # goal | yellow_card | red_card | substitution | ...
    participants: list[dict[str, Any]]
    score_home: int | None = None
    score_away: int | None = None
    reason: str | None = None
    comment: str | None = None
    raw_codes: list[str] = field(default_factory=list)


@dataclass
class LineupPlayer:
    id: str
    name: str | None
    list_name: str | None
    number: int | None
    group: str  # starter | substitute | coach | missing | unsure
    role_titles: list[str] = field(default_factory=list)
    is_captain: bool = False
    is_goalkeeper: bool = False
    formation_line: int | None = None
    formation_order: int | None = None
    rating: float | None = None
    average_rating: float | None = None
    age: int | None = None
    height: int | None = None
    market_value: int | None = None
    nationality: str | None = None
    slug: str | None = None
    reason: str | None = None
    sub_in_minute: str | None = None
    sub_out_minute: str | None = None


@dataclass
class TeamLineup:
    side: str
    event_participant_id: str | None
    team_name: str | None
    formation: str | None
    players: list[LineupPlayer]
    used_substitutions: list[dict[str, Any]]
    aggregated: dict[str, Any]
    average_rating: float | None
    status: str  # confirmed | predicted | unknown


@dataclass
class PlayerProfile:
    id: str
    name: str | None
    short_name: str | None
    slug: str | None
    team_id: str | None
    country_id: int | None = None
    nationality: str | None = None
    position: str | None = None
    is_goalkeeper: bool | None = None
    number: int | None = None
    age: int | None = None
    height: int | None = None
    market_value: int | None = None
    average_rating: float | None = None
    in_base_lineup: bool | None = None


@dataclass
class PlayerStat:
    player_id: str
    type_id: str
    label: str | None
    group: str | None
    value_text: str | None
    value: float | None
    unit: str  # count | percent | decimal


@dataclass
class H2HRow:
    section: str  # overall | home | away
    subsection: str  # last (последние игры одной из команд) | h2h
    section_label: str | None
    subsection_label: str | None
    match: MatchInfo
    perspective_side: str | None  # KS: home/away — сторона «своей» команды в этой строке
    perspective_result: str | None  # WIS: w/d/l/wo/lo — результат «своей» команды (как у поставщика)
    perspective_team_id: str | None = None


@dataclass
class OddsQuote:
    bookmaker_id: int | None
    bookmaker: str | None
    market: str  # HOME_DRAW_AWAY | OVER_UNDER | ...
    scope: str  # FULL_TIME | FIRST_HALF | SECOND_HALF
    selection: str  # home | draw | away | over | under | yes | no | ...
    line: float | None
    opening: float | None
    latest: float | None
    active: bool | None
    result: str | None
    change: str | None = None
    previous: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def as_dict(obj: Any) -> Any:
    return asdict(obj)
