"""Конфигурация из переменных окружения. Секреты только здесь, никогда в коде и не в frontend."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing_extensions import Annotated


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["dev", "demo", "prod"] = "dev"

    database_url: str = "sqlite:///./sportiq.db"

    # Telegram
    bot_token: str = ""
    webapp_url: str = "https://rishcon.github.io/miniapp_bot/"
    # Разрешённые Telegram ID через запятую: ALLOWED_TELEGRAM_IDS=123,456
    allowed_telegram_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    # Срок действия initData (auth_date), секунды
    initdata_max_age_sec: int = 24 * 3600

    # Сессия, выдаваемая после проверки initData
    session_secret: str = ""
    session_ttl_sec: int = 12 * 3600

    # Вход без Telegram — только при ENV=dev и явно заданном ID
    dev_auth_user_id: int | None = None

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "https://rishcon.github.io",
        ]
    )

    timezone_default: str = "Asia/Almaty"

    # Поставщики данных. Ключи только на сервере.
    api_sports_key: str = ""
    # Дневной лимит запросов на каждый API (бесплатный тариф API-Sports — 100)
    api_sports_daily_limit: int = 100
    # Сколько запросов оставлять в резерве, не расходуя на синхронизацию
    api_sports_reserve: int = 10

    @field_validator("allowed_telegram_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [int(v) for v in value.replace(" ", "").split(",") if v]
        if isinstance(value, int):
            return [value]
        return value

    @field_validator("dev_auth_user_id", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @property
    def dev_auth_enabled(self) -> bool:
        return self.env == "dev" and self.dev_auth_user_id is not None

    def validate_for_runtime(self) -> None:
        """Отказ запуска с небезопасной конфигурацией вне dev."""
        if self.env != "dev":
            missing = [
                name
                for name, value in (
                    ("BOT_TOKEN", self.bot_token),
                    ("SESSION_SECRET", self.session_secret),
                )
                if not value
            ]
            if missing:
                raise RuntimeError(f"Не заданы переменные окружения: {', '.join(missing)}")
            if len(self.session_secret) < 32:
                raise RuntimeError("SESSION_SECRET должен быть не короче 32 символов")
            if not self.allowed_telegram_ids:
                raise RuntimeError("ALLOWED_TELEGRAM_IDS пуст: доступ никому не открыт")
            if not self.webapp_url.startswith("https://"):
                raise RuntimeError("WEBAPP_URL должен использовать HTTPS")


@lru_cache
def get_settings() -> Settings:
    return Settings()
