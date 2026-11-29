"""Единый интерфейс адаптеров поставщиков данных (раздел 9 ТЗ).

Каждый поставщик — отдельный адаптер. Ответы нормализуются в NormalizedMatch,
сохраняются внешние ID, время источника и время получения.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

ScheduleStatus = Literal["upcoming", "live", "finished", "postponed", "cancelled"]


class ProviderError(Exception):
    """Ошибка поставщика. retryable — имеет ли смысл повторить запрос позже."""

    def __init__(self, message: str, *, retryable: bool = False, status_code: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class QuotaExceeded(ProviderError):
    """Дневной лимит исчерпан или зарезервирован — запрос не отправлялся."""


@dataclass(frozen=True)
class NormalizedTeam:
    external_id: str
    name: str
    logo_url: str | None = None


@dataclass(frozen=True)
class NormalizedMatch:
    provider: str
    external_id: str
    sport: str
    league_external_id: str
    league_name: str
    season: str
    start_time: datetime  # UTC
    status: ScheduleStatus
    provider_status: str  # исходный код статуса поставщика
    home: NormalizedTeam
    away: NormalizedTeam
    score_home: int | None = None
    score_away: int | None = None
    # Детализация по периодам: [{"label": "1-й тайм", "home": 1, "away": 0}, ...]
    periods: list[dict[str, object]] = field(default_factory=list)
    round: str | None = None
    venue: str | None = None
    city: str | None = None
    country: str | None = None
    country_code: str | None = None
    league_logo_url: str | None = None


@dataclass(frozen=True)
class LeagueInfo:
    external_id: str
    name: str
    country: str | None
    type: str | None
    current_season: str | None
    # Флаги покрытия поставщика для текущего сезона (что заявлено, не что проверено)
    coverage: dict[str, bool | None]
