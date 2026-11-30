"""Футбольный архив (Flashscore и другие источники).

Общие правила: source — поставщик; fetched_at — момент получения (момент знания для расчёта
признаков без заглядывания в будущее); format_version — версия нормализатора; отсутствующие
значения хранятся как NULL, а не 0.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import utcnow


class SourceDocument(Base):
    """Исходный ответ поставщика (тело без заголовков/cookies). Повторный импорт того же ответа
    распознаётся по content_hash и не обрабатывается заново."""

    __tablename__ = "source_documents"
    __table_args__ = (UniqueConstraint("provider", "category", "content_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(30), index=True)
    category: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str | None] = mapped_column(String(80), index=True)
    url: Mapped[str] = mapped_column(String(300))
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))
    format_version: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    source_file: Mapped[str | None] = mapped_column(String(200))  # только имя файла
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    import_run_id: Mapped[int | None] = mapped_column(ForeignKey("sync_runs.id"))
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok | error
    error: Mapped[str | None] = mapped_column(Text)


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(40))  # Flashscore tournamentId
    template_id: Mapped[str | None] = mapped_column(String(40), index=True)
    competition_id: Mapped[str | None] = mapped_column(ForeignKey("competitions.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(40))
    start_year: Mapped[str | None] = mapped_column(String(10))
    end_year: Mapped[str | None] = mapped_column(String(10))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stages: Mapped[list[Any]] = mapped_column(JSON, default=list)
    winners: Mapped[list[Any]] = mapped_column(JSON, default=list)
    availability: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # что реально получено по сезону
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Team(Base):
    """Внутренняя команда. Внешние ID — в external_entity_links (entity_type='team', internal_ref='team:<id>')."""

    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sport: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(200))
    name_en: Mapped[str | None] = mapped_column(String(200))
    short_name: Mapped[str | None] = mapped_column(String(40))
    country: Mapped[str | None] = mapped_column(String(100))
    slug: Mapped[str | None] = mapped_column(String(120), index=True)
    logo_url: Mapped[str | None] = mapped_column(String(300))
    aliases: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sport: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(200))
    short_name: Mapped[str | None] = mapped_column(String(120))
    slug: Mapped[str | None] = mapped_column(String(120), index=True)
    nationality: Mapped[str | None] = mapped_column(String(100))
    birth_date: Mapped[str | None] = mapped_column(String(10))
    age: Mapped[int | None] = mapped_column(Integer)
    age_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # момент, на который указан возраст
    height_cm: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[str | None] = mapped_column(String(60))
    is_goalkeeper: Mapped[bool | None] = mapped_column(Boolean)
    shirt_number: Mapped[int | None] = mapped_column(Integer)
    preferred_foot: Mapped[str | None] = mapped_column(String(10))  # нет в HAR — остаётся NULL
    market_value: Mapped[int | None] = mapped_column(Integer)
    market_value_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    average_rating: Mapped[float | None] = mapped_column(Numeric(5, 2))
    current_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), index=True)
    photo_url: Mapped[str | None] = mapped_column(String(300))  # не заполняется без прав на использование
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FootballMatch(Base):
    """Футбольный матч архива. Уникален по (source, external_id); match_id — связь с карточкой
    SPORTIQ (тот же матч у API-Sports), что исключает дубли между поставщиками."""

    __tablename__ = "football_matches"
    __table_args__ = (UniqueConstraint("source", "external_id"),
                      Index("ix_fm_teams_time", "home_team_id", "away_team_id", "start_time"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(40))
    match_id: Mapped[str | None] = mapped_column(ForeignKey("matches.id", ondelete="SET NULL"), index=True)
    competition_id: Mapped[str | None] = mapped_column(ForeignKey("competitions.id"), index=True)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"), index=True)
    tournament_name: Mapped[str | None] = mapped_column(String(200))
    country_name: Mapped[str | None] = mapped_column(String(100))
    round: Mapped[str | None] = mapped_column(String(60))
    start_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20))
    stage_code: Mapped[str | None] = mapped_column(String(10))
    home_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), index=True)
    away_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), index=True)
    home_score: Mapped[int | None] = mapped_column(Integer)
    away_score: Mapped[int | None] = mapped_column(Integer)
    ht_home: Mapped[int | None] = mapped_column(Integer)
    ht_away: Mapped[int | None] = mapped_column(Integer)
    pen_home: Mapped[int | None] = mapped_column(Integer)
    pen_away: Mapped[int | None] = mapped_column(Integer)
    venue: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(120))
    referee: Mapped[str | None] = mapped_column(String(120))
    attendance: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # моментум, отсутствующие и т. п.
    completeness: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    format_version: Mapped[str] = mapped_column(String(20))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MatchTeamStat(Base):
    __tablename__ = "match_team_stats"
    __table_args__ = (UniqueConstraint("football_match_id", "source", "period", "stat_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    football_match_id: Mapped[int] = mapped_column(ForeignKey("football_matches.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(30))
    period: Mapped[str] = mapped_column(String(30))
    stat_key: Mapped[str] = mapped_column(String(60))
    provider_stat_id: Mapped[str | None] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(120))
    group_label: Mapped[str | None] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(20))
    home_value: Mapped[float | None] = mapped_column(Numeric(12, 4))
    away_value: Mapped[float | None] = mapped_column(Numeric(12, 4))
    home_text: Mapped[str | None] = mapped_column(String(40))
    away_text: Mapped[str | None] = mapped_column(String(40))
    home_success: Mapped[int | None] = mapped_column(Integer)
    home_attempts: Mapped[int | None] = mapped_column(Integer)
    away_success: Mapped[int | None] = mapped_column(Integer)
    away_attempts: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MatchLineup(Base):
    """Версии состава: новая строка при изменении содержимого (история изменений)."""

    __tablename__ = "match_lineups"
    __table_args__ = (UniqueConstraint("football_match_id", "side", "content_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    football_match_id: Mapped[int] = mapped_column(ForeignKey("football_matches.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(30))
    side: Mapped[str] = mapped_column(String(10))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    status: Mapped[str] = mapped_column(String(20))  # confirmed | predicted | unknown
    known_before_kickoff: Mapped[bool | None] = mapped_column(Boolean)  # None — не доказано
    formation: Mapped[str | None] = mapped_column(String(20))
    players: Mapped[list[Any]] = mapped_column(JSON)
    used_substitutions: Mapped[list[Any]] = mapped_column(JSON, default=list)
    missing: Mapped[list[Any]] = mapped_column(JSON, default=list)
    aggregated: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MatchPlayerStat(Base):
    __tablename__ = "match_player_stats"
    __table_args__ = (UniqueConstraint("football_match_id", "player_id", "source", "stat_key"),
                      Index("ix_mps_player_key", "player_id", "stat_key"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    football_match_id: Mapped[int] = mapped_column(ForeignKey("football_matches.id", ondelete="CASCADE"), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"))
    source: Mapped[str] = mapped_column(String(30))
    stat_key: Mapped[str] = mapped_column(String(60))
    label: Mapped[str | None] = mapped_column(String(120))
    group_label: Mapped[str | None] = mapped_column(String(60))
    unit: Mapped[str] = mapped_column(String(20))
    value: Mapped[float | None] = mapped_column(Numeric(12, 4))
    value_text: Mapped[str | None] = mapped_column(String(40))
    played: Mapped[bool | None] = mapped_column(Boolean)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MatchIncident(Base):
    __tablename__ = "match_incidents"
    __table_args__ = (UniqueConstraint("football_match_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    football_match_id: Mapped[int] = mapped_column(ForeignKey("football_matches.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(40))
    side: Mapped[str | None] = mapped_column(String(10))
    period: Mapped[str | None] = mapped_column(String(40))
    minute: Mapped[int | None] = mapped_column(Integer)
    added_time: Mapped[int | None] = mapped_column(Integer)
    minute_text: Mapped[str | None] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(30))
    player_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"))
    participants: Mapped[list[Any]] = mapped_column(JSON, default=list)
    score_home: Mapped[int | None] = mapped_column(Integer)
    score_away: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(120))
    comment: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OddsOpenLatest(Base):
    """Начальный и последний доступный коэффициент (не история движения). Новая строка — только
    когда последний коэффициент изменился относительно предыдущего импорта."""

    __tablename__ = "odds_open_latest"
    __table_args__ = (Index("ix_ool_match_market", "football_match_id", "bookmaker_id", "market", "scope"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    football_match_id: Mapped[int] = mapped_column(ForeignKey("football_matches.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(30))
    bookmaker_id: Mapped[int | None] = mapped_column(Integer)
    bookmaker: Mapped[str | None] = mapped_column(String(60))
    market: Mapped[str] = mapped_column(String(40))
    scope: Mapped[str] = mapped_column(String(20))
    selection: Mapped[str] = mapped_column(String(40))
    line: Mapped[float | None] = mapped_column(Numeric(8, 2))
    opening: Mapped[float | None] = mapped_column(Numeric(8, 3))
    latest: Mapped[float | None] = mapped_column(Numeric(8, 3))
    active: Mapped[bool | None] = mapped_column(Boolean)
    result: Mapped[str | None] = mapped_column(String(30))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
