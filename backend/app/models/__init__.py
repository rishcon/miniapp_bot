"""Модель хранения (раздел 10 ТЗ), первый срез.

Ключевые поля для фильтрации и ограничений вынесены в колонки с индексами.
Полная структура отчёта/матча пока лежит в `payload` (JSON в формате DTO frontend);
по мере подключения поставщиков данных она разносится по отдельным таблицам.
Версии отчётов неизменяемы: исправление = новая версия.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    first_name: Mapped[str | None] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    settings: Mapped["UserSettings | None"] = relationship(back_populates="user")


class AccessGrant(Base):
    """Доступ к приложению, выданный администратором (владельцы — ALLOWED_TELEGRAM_IDS в .env).
    status: active — доступ есть; pending — человек написал боту /start и ждёт решения; denied — отклонён."""

    __tablename__ = "access_grants"

    telegram_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    name: Mapped[str | None] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255))
    added_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserSettings(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="settings")


class Competition(Base):
    __tablename__ = "competitions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    sport: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(255))
    country: Mapped[str] = mapped_column(String(100))
    country_code: Mapped[str | None] = mapped_column(String(10))
    gender: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(30))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Внешние ID у поставщиков: {"api-sports": "39"}
    provider_ids: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Покрытие данных: {"schedule": true, "lineups": null, ...}; null = не проверено
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str | None] = mapped_column(Text)


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (Index("ix_matches_date_sport", "date", "sport"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    sport: Mapped[str] = mapped_column(String(20))
    competition_id: Mapped[str] = mapped_column(ForeignKey("competitions.id"), index=True)
    date: Mapped[str] = mapped_column(String(10))  # календарная дата YYYY-MM-DD
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ExpressReport(Base):
    """Сводный отчёт (экспресс). Содержимое — в неизменяемых версиях."""

    __tablename__ = "express_reports"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    date: Mapped[str] = mapped_column(String(10), index=True)
    title: Mapped[str] = mapped_column(String(100))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    versions: Mapped[list["ExpressReportVersion"]] = relationship(
        back_populates="report", order_by="ExpressReportVersion.version"
    )


class ExpressReportVersion(Base):
    __tablename__ = "express_report_versions"
    __table_args__ = (UniqueConstraint("report_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("express_reports.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    previous_version_id: Mapped[int | None] = mapped_column(ForeignKey("express_report_versions.id"))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30))
    is_changed: Mapped[bool] = mapped_column(Boolean, default=False)
    total_odds: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    analysis_version: Mapped[str] = mapped_column(String(50), default="demo")
    change_reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)

    report: Mapped[ExpressReport] = relationship(back_populates="versions")
    items: Mapped[list["ExpressItem"]] = relationship(back_populates="version_row")


class ExpressItem(Base):
    """Событие экспресса: ссылка версии отчёта на матч (для проверки повторов)."""

    __tablename__ = "express_items"
    __table_args__ = (UniqueConstraint("version_id", "match_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("express_report_versions.id"), index=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id"))
    position: Mapped[int] = mapped_column(Integer)
    odds: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    status: Mapped[str] = mapped_column(String(30))

    version_row: Mapped[ExpressReportVersion] = relationship(back_populates="items")


class HistoryExpress(Base):
    __tablename__ = "history_expresses"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    date: Mapped[str] = mapped_column(String(10), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class HistoryEvent(Base):
    __tablename__ = "history_events"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    date: Mapped[str] = mapped_column(String(10), index=True)
    sport: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    scope: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20))
    last_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class ProviderMatchLink(Base):
    """Внешний ID матча у поставщика → наш матч (уникальность исключает дубли)."""

    __tablename__ = "provider_match_links"
    __table_args__ = (UniqueConstraint("provider", "sport", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    sport: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(40))
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    source_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OddsSnapshot(Base):
    """Снимок котировки (раздел 10 ТЗ). Новая строка — только при изменении значения,
    поэтому таблица одновременно хранит историю движения линии."""

    __tablename__ = "odds_snapshots"
    __table_args__ = (Index("ix_odds_match_market", "match_id", "bookmaker", "market", "period"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40))
    bookmaker: Mapped[str] = mapped_column(String(60))
    market: Mapped[str] = mapped_column(String(30))  # win | handicap | total | individual_total | btts
    period: Mapped[str] = mapped_column(String(30))  # match | regular_time | ...
    side: Mapped[str] = mapped_column(String(20))  # home | draw | away | over | under | home_over ...
    line: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))  # линия форы/тотала; нет у исхода
    value: Mapped[Decimal] = mapped_column(Numeric(8, 3))
    provider_bet_id: Mapped[str] = mapped_column(String(20))
    provider_label: Mapped[str] = mapped_column(String(80))  # исходная подпись: "Over 2.5"
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SyncRun(Base):
    """Журнал синхронизаций: время, результат, ошибки, остаток квоты (раздел 12 ТЗ)."""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    sport: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(40))  # games_by_date | leagues
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="running")  # ok | partial | error | skipped
    items_received: Mapped[int] = mapped_column(Integer, default=0)
    items_saved: Mapped[int] = mapped_column(Integer, default=0)
    requests_made: Mapped[int] = mapped_column(Integer, default=0)
    quota_remaining: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class SerpApiRequest(Base):
    """Журнал и постоянный кеш запросов SerpApi (без ключа). billed — консервативно учитывается в квоте."""

    __tablename__ = "serpapi_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    engine: Mapped[str] = mapped_column(String(30))
    purpose: Mapped[str] = mapped_column(String(40))  # standings | games | stats | search
    params: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), index=True)  # pending | ok | empty | error
    billed: Mapped[bool] = mapped_column(Boolean, default=True)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalEntityLink(Base):
    """Соответствие внутренней сущности и Google Knowledge Graph ID (kgmid).
    status: confirmed — проверено по стране/виду спорта/турниру; probable — однозначное, но не точное
    совпадение названия; ambiguous — несколько кандидатов, нужна ручная проверка."""

    __tablename__ = "external_entity_links"
    __table_args__ = (UniqueConstraint("provider", "entity_type", "internal_ref"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(30))  # google
    entity_type: Mapped[str] = mapped_column(String(20))  # competition | season | team | player | match
    internal_ref: Mapped[str] = mapped_column(String(120))  # competition id / "football:165" / match id
    external_id: Mapped[str | None] = mapped_column(String(80), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    sport: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class StandingsSnapshot(Base):
    """Снимок турнирной таблицы. Только добавляется: история пригодна для исследований
    без использования информации из будущего (fetched_at — момент знания)."""

    __tablename__ = "standings_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    competition_id: Mapped[str] = mapped_column(ForeignKey("competitions.id"), index=True)
    source: Mapped[str] = mapped_column(String(40))  # google_sports
    season_name: Mapped[str | None] = mapped_column(String(40))
    season_kgmid: Mapped[str | None] = mapped_column(String(80))
    groups: Mapped[list[Any]] = mapped_column(JSON)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("serpapi_requests.id"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ExternalGame(Base):
    """Матч из Google Sports. Связан с нашим матчем (match_id), если совпали турнир, команды и время;
    несвязанные используются только для формы и календаря, без создания дубликатов."""

    __tablename__ = "external_games"
    __table_args__ = (UniqueConstraint("source", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(80))
    competition_id: Mapped[str] = mapped_column(ForeignKey("competitions.id"), index=True)
    match_id: Mapped[str | None] = mapped_column(ForeignKey("matches.id", ondelete="SET NULL"), index=True)
    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CompetitionStat(Base):
    """Статистика турнира (лидеры по голам, передачам, карточкам и т. п.) — снимки."""

    __tablename__ = "competition_stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    competition_id: Mapped[str] = mapped_column(ForeignKey("competitions.id"), index=True)
    source: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(30))  # leaders
    data: Mapped[list[Any]] = mapped_column(JSON)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("serpapi_requests.id"))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HeadToHeadCache(Base):
    """Очные встречи пары команд (обновление раз в 7 дней, 1 запрос)."""

    __tablename__ = "head_to_head_cache"
    __table_args__ = (UniqueConstraint("sport", "pair_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sport: Mapped[str] = mapped_column(String(20))
    pair_key: Mapped[str] = mapped_column(String(60))  # "165-168" (меньший ID первым)
    entries: Mapped[list[Any]] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TeamPlace(Base):
    """Домашний город команды (для расчёта перелётов): найден ИИ с поиском в интернете один раз и проверен
    геокодингом (город должен находиться на карте). status: ok | not_found."""

    __tablename__ = "team_places"
    __table_args__ = (UniqueConstraint("sport", "name_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sport: Mapped[str] = mapped_column(String(20))
    name_key: Mapped[str] = mapped_column(String(200), index=True)
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(200))
    country_code: Mapped[str | None] = mapped_column(String(10))
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 5))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 5))
    status: Mapped[str] = mapped_column(String(16), default="ok")
    source: Mapped[str] = mapped_column(String(40), default="openai")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExpertTip(Base):
    """Прогноз эксперта/каппера с открытого сайта (этап 2 ТЗ): ставка в исходном виде и в рынках SPORTIQ,
    привязка к матчу, итог после матча. На отбор исходов не влияет — сначала накапливается проверка точности."""

    __tablename__ = "expert_tips"
    __table_args__ = (UniqueConstraint("site", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site: Mapped[str] = mapped_column(String(30), index=True)
    external_id: Mapped[str] = mapped_column(String(160))
    sport: Mapped[str | None] = mapped_column(String(20))
    home: Mapped[str] = mapped_column(String(200))
    away: Mapped[str] = mapped_column(String(200))
    tournament: Mapped[str] = mapped_column(String(200), default="")
    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    author: Mapped[str] = mapped_column(String(120), default="")
    author_role: Mapped[str] = mapped_column(String(40), default="")
    author_stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pick_raw: Mapped[str] = mapped_column(String(300))
    selection: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # {market, period, side, line}
    odds: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    text: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    match_id: Mapped[str | None] = mapped_column(ForeignKey("matches.id", ondelete="SET NULL"), index=True)
    result: Mapped[str] = mapped_column(String(16), default="pending")  # pending | won | lost | refund | void
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # вывод ИИ: доводы, уверенность, хеш входа
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class YoutubeVideo(Base):
    """Ролик канала с прогнозами: субтитры и ставки, извлечённые ИИ (становятся ExpertTip site=youtube).
    status: skipped (не прогноз/старый) | new (есть текст, ждёт ИИ) | no_subs | done | no_picks | error."""

    __tablename__ = "youtube_videos"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    channel: Mapped[str] = mapped_column(String(200), default="")
    channel_handle: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    duration: Mapped[int | None] = mapped_column(Integer)
    lang: Mapped[str | None] = mapped_column(String(16))
    transcript: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    picks: Mapped[list[Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramPost(Base):
    """Пост Telegram-канала прогнозиста: текст и купон-картинка → ставки, извлечённые ИИ (ExpertTip site=telegram).
    status: skipped (не прогноз/старый) | new (ждёт ИИ) | done | no_picks | error. Картинка лежит в MEDIA_DIR/telegram
    до разбора и удаляется после."""

    __tablename__ = "telegram_posts"

    id: Mapped[str] = mapped_column(String(60), primary_key=True)  # <id канала>:<id сообщения>
    channel: Mapped[str] = mapped_column(String(200), default="")
    channel_ref: Mapped[str] = mapped_column(String(200), index=True)
    url: Mapped[str] = mapped_column(String(300), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    image_path: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    picks: Mapped[list[Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GeoCache(Base):
    """Координаты города проведения матча (геокодинг Open-Meteo), чтобы не запрашивать повторно."""

    __tablename__ = "geo_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    query_key: Mapped[str] = mapped_column(String(200), unique=True)  # "dortmund|DE"
    found: Mapped[bool] = mapped_column(Boolean)
    name: Mapped[str | None] = mapped_column(String(200))
    country_code: Mapped[str | None] = mapped_column(String(10))
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 5))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 5))
    source: Mapped[str] = mapped_column(String(40), default="open-meteo")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WeatherSnapshot(Base):
    """Прогноз погоды на время начала матча (раздел 10 ТЗ: weather_snapshots)."""

    __tablename__ = "weather_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(40))
    location_name: Mapped[str] = mapped_column(String(200))
    latitude: Mapped[float] = mapped_column(Numeric(9, 5))
    longitude: Mapped[float] = mapped_column(Numeric(9, 5))
    forecast_for: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    temperature_c: Mapped[float | None] = mapped_column(Numeric(5, 1))
    precipitation_probability: Mapped[int | None] = mapped_column(Integer)
    precipitation_mm: Mapped[float | None] = mapped_column(Numeric(6, 2))
    wind_ms: Mapped[float | None] = mapped_column(Numeric(5, 1))
    humidity_pct: Mapped[int | None] = mapped_column(Integer)
    weather_code: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Publication(Base):
    """Публикация из разрешённого источника (раздел 10 ТЗ: publications).
    Хранятся заголовок, ссылка на конкретный материал и краткое описание из ленты."""

    __tablename__ = "publications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[str] = mapped_column(String(40), index=True)
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(5))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TeamAlias(Base):
    """Варианты названия команды (латиница → кириллица и сокращения) для поиска в новостях."""

    __tablename__ = "team_aliases"
    __table_args__ = (UniqueConstraint("sport", "team_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sport: Mapped[str] = mapped_column(String(20))
    team_name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[list[str]] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(40))  # rules | openai:<model>
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NewsExtraction(Base):
    """Сведения о матче, извлечённые моделью из публикаций; проверяются по тексту публикаций."""

    __tablename__ = "news_extractions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    model: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))  # ok | rejected | error | refused | empty
    publication_ids: Mapped[list[int]] = mapped_column(JSON)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    problems: Mapped[list[Any]] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PickCheck(Base):
    """Проверка кандидата экспресса перед сборкой: поиск ИИ в интернете (травмы, дисквалификации, ротация,
    тренер) и правила по нашим данным (отдых, погода). Может только снять событие, но не добавить.
    Факты ИИ принимаются, только если ссылка есть среди страниц, которые модель действительно открыла."""

    __tablename__ = "pick_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), index=True)
    selection_key: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))  # ok | partial (без ИИ) | error
    verdict: Mapped[str] = mapped_column(String(10))  # keep | veto
    reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    findings: Mapped[list[Any]] = mapped_column(JSON, default=list)  # принятые факты ИИ
    dropped: Mapped[list[Any]] = mapped_column(JSON, default=list)  # отброшенные (без источника, устаревшие)
    flags: Mapped[list[Any]] = mapped_column(JSON, default=list)  # правила по нашим данным
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)  # страницы, открытые при поиске
    model: Mapped[str | None] = mapped_column(String(80))
    problems: Mapped[list[Any]] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AiExplanation(Base):
    """Объяснение версии отчёта, написанное языковой моделью по фактам.

    input_hash — хеш фактов, версии промпта и модели: одинаковые входные данные
    повторно не отправляются (раздел 9 ТЗ). Отклонённые проверкой ответы тоже
    сохраняются — для аудита, но не показываются.
    """

    __tablename__ = "ai_explanations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_version_id: Mapped[int] = mapped_column(ForeignKey("express_report_versions.id"), index=True)
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))  # ok | rejected | error | refused
    facts: Mapped[dict[str, Any]] = mapped_column(JSON)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    problems: Mapped[list[Any]] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class NotificationOutbox(Base):
    """Очередь уведомлений бота. idempotency_key исключает дубли при перезапуске."""

    __tablename__ = "notification_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    telegram_id: Mapped[int] = mapped_column(Integer, index=True)
    text: Mapped[str] = mapped_column(Text)
    deep_link: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TennisPlayerCache(Base):
    """Кеш профилей, статистики по покрытиям и истории матчей теннисистов (вкл. пары и микст)."""

    __tablename__ = "tennis_player_cache"
    __table_args__ = (UniqueConstraint("tour", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tour: Mapped[str] = mapped_column(String(10))  # atp | wta
    external_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    country_code: Mapped[str | None] = mapped_column(String(10))
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    surface_summary: Mapped[list[Any] | None] = mapped_column(JSON)
    recent_matches: Mapped[list[Any] | None] = mapped_column(JSON)
    profile_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TennisRankingCache(Base):
    """Кеш рейтингов ATP/WTA (одиночный, парный, гонка)."""

    __tablename__ = "tennis_ranking_cache"
    __table_args__ = (UniqueConstraint("tour", "group", "race", "player_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tour: Mapped[str] = mapped_column(String(10), index=True)
    group: Mapped[str] = mapped_column(String(20))  # singles | doubles
    race: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, index=True)
    points: Mapped[int] = mapped_column(Integer)
    player_id: Mapped[str] = mapped_column(String(40))
    player_name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str | None] = mapped_column(String(100))
    country_code: Mapped[str | None] = mapped_column(String(10))
    ranking_date: Mapped[str | None] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# Футбольный архив — отдельный модуль; импорт регистрирует таблицы в метаданных
from app.models.football import (  # noqa: E402
    FootballMatch,
    MatchIncident,
    MatchLineup,
    MatchPlayerStat,
    MatchTeamStat,
    OddsOpenLatest,
    Player,
    Season,
    SourceDocument,
    Team,
)

__football__ = [FootballMatch, MatchIncident, MatchLineup, MatchPlayerStat, MatchTeamStat, OddsOpenLatest, Player,
                Season, SourceDocument, Team]
