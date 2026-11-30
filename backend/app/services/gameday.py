"""Игровой день SPORTIQ: с 06:00 до 06:00 следующего дня по часовому поясу пользователя (Алматы).

Зачем: вечерние матчи Европы и Лиги чемпионов начинаются в 00:00–02:00 по Алматы. По календарю они
относились к следующему дню и не попадали ни в одну сборку экспресса (утренняя сборка «завтра» их уже
не застаёт). В игровом дне матч в 00:30 — часть предыдущего вечера. Решение пользователя от 30.11.2026.

Используется для группировки (matches.date, дата экспресса, «Вчера/Сегодня/Завтра»). Подписи дат
в списках прошлых матчей остаются календарными.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

GAME_DAY_START_HOUR = 6
DEFAULT_TZ = "Asia/Almaty"


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def game_day(dt: datetime, tz: str = DEFAULT_TZ) -> date:
    """Игровой день момента времени (начала матча или «сейчас»)."""
    local = _utc(dt).astimezone(ZoneInfo(tz))
    return (local - timedelta(hours=GAME_DAY_START_HOUR)).date()


def game_day_iso(dt: datetime, tz: str = DEFAULT_TZ) -> str:
    return game_day(dt, tz).isoformat()


def bounds(day: date, tz: str = DEFAULT_TZ) -> tuple[datetime, datetime]:
    """[начало, конец) игрового дня в UTC."""
    start = datetime.combine(day, time(GAME_DAY_START_HOUR), tzinfo=ZoneInfo(tz))
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def regroup_match_dates(db, tz: str = DEFAULT_TZ) -> int:  # noqa: ANN001 — Session
    """Пересчитывает matches.date (и payload.date) сохранённых матчей по игровому дню. Идемпотентно.
    Даты уже сформированных экспрессов не меняются (история не правится задним числом)."""
    from sqlalchemy import select

    from app.models import Match

    changed = 0
    for m in db.scalars(select(Match).where(Match.is_demo.is_(False))):
        day = game_day_iso(m.start_time, tz)
        if m.date != day or (m.payload or {}).get("date") != day:
            m.date = day
            m.payload = {**(m.payload or {}), "date": day}
            changed += 1
    db.commit()
    return changed
