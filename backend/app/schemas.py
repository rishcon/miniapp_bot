"""DTO API. Поля в camelCase — так же, как в src/types/analytics.ts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

SportId = Literal["football", "hockey", "volleyball", "basketball", "tennis"]
ThemeMode = Literal["light", "dark", "system"]

_TIMEZONES = available_timezones()


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


T = TypeVar("T")


class Page(CamelModel, Generic[T]):
    items: list[T]
    next_cursor: str | None = None


class ErrorResponse(CamelModel):
    code: str
    message: str


# --- auth ---------------------------------------------------------------


class TelegramAuthRequest(CamelModel):
    init_data: str = Field(min_length=1, max_length=8192)


class SessionResponse(CamelModel):
    token: str
    expires_at: datetime


# --- settings -----------------------------------------------------------


class NotificationSettings(CamelModel):
    preliminary_ready: bool = True
    recheck_ready: bool = True
    lineups_confirmed: bool = True
    match_started: bool = True
    match_finished: bool = True
    express_finished: bool = True


class UserSettingsDTO(CamelModel):
    """Настройки, которые хранит сервер. Клиентские поля (dataMode, apiBaseUrl) не принимаются в хранение."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")

    selected_sports: list[SportId] = Field(min_length=1)
    selected_competition_ids: list[str] = Field(default_factory=list, max_length=500)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    timezone: str = "Asia/Almaty"
    theme: ThemeMode = "system"
    use_telegram_theme: bool = True

    @field_validator("selected_sports")
    @classmethod
    def _unique_sports(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("selected_competition_ids")
    @classmethod
    def _unique_ids(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        if value not in _TIMEZONES:
            raise ValueError("Неизвестный часовой пояс")
        return value


# --- catalog / sources / health ----------------------------------------


class CompetitionDTO(CamelModel):
    id: str
    sport: SportId
    name: str
    country: str
    country_code: str | None = None
    gender: Literal["men", "women"]
    kind: str
    enabled: bool


class DataSourceDTO(CamelModel):
    id: str
    name: str
    scope: str
    status: Literal["online", "degraded", "offline"]
    last_sync: datetime | None


class HealthResponse(CamelModel):
    status: Literal["ok"]
    env: str
    time: datetime


# Матчи, экспрессы и история пока отдаются как сохранённый payload
# (структура MatchItem / ExpressPrediction / ...History из TypeScript).
JsonObject = dict[str, Any]
