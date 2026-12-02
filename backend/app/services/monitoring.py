"""Оповещение разработчика о длительной недоступности источника (ТЗ, раздел 12).

Источник считается недоступным, если его последнее успешное обращение старше порога, хотя worker работает
(свежие отметки шагов), или если Flashscore ответил отказом доступа (401/403/429). Одно сообщение на сбой
и одно — при восстановлении (идемпотентные ключи outbox). Получатели — ALERT_TELEGRAM_IDS, по умолчанию
первый разрешённый аккаунт (владелец).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import SyncRun, utcnow
from app.services import notifications

OK_STATUSES = ("ok", "partial")
WORKER_ALIVE = timedelta(minutes=15)


@dataclass(frozen=True)
class Watched:
    name: str
    title: str
    provider: str
    kinds: tuple[str, ...]
    max_age: timedelta
    enabled: Callable[[Settings], bool]


SOURCES = (
    Watched("flashscore", "Flashscore (матчи, коэффициенты, составы)", "flashscore",
            ("flashscore_net_cycle", "flashscore_net_prematch", "flashscore_net_manual", "flashscore_net_odds"),
            timedelta(hours=3), lambda s: s.flashscore_network_allowed),
    Watched("tennis-api", "Tennis API (теннис)", "tennis-api", ("upcoming", "results", "rankings"),
            timedelta(hours=26), lambda s: bool(s.tennis_api_key)),
    Watched("rss", "Новостные RSS-ленты", "rss", ("rss",), timedelta(hours=6), lambda s: True),
    Watched("olimpbet", "Olimpbet (коэффициенты)", "olimpbet", ("olimpbet_link", "odds"), timedelta(hours=3),
            lambda s: s.olimpbet_enabled),
)
WORKER_DOWN = timedelta(minutes=20)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def recipients(settings: Settings) -> list[int]:
    return list(settings.alert_telegram_ids or settings.allowed_telegram_ids[:1])


def worker_alive(db: Session, now: datetime) -> bool:
    last = db.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.provider == "sportiq"))
    return last is not None and now - _utc(last) <= WORKER_ALIVE


def last_ok(db: Session, w: Watched) -> datetime | None:
    return _utc(db.scalar(select(func.max(func.coalesce(SyncRun.finished_at, SyncRun.started_at))).where(
        SyncRun.provider == w.provider, SyncRun.kind.in_(w.kinds), SyncRun.status.in_(OK_STATUSES))))


def recent_block(db: Session, now: datetime) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.provider == "flashscore", SyncRun.kind == "flashscore_blocked",
                                           SyncRun.started_at >= now - timedelta(hours=24))
                     .order_by(SyncRun.id.desc()).limit(1))


def _state(db: Session, name: str) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.provider == "monitor", SyncRun.kind == "source_alert",
                                           SyncRun.params["source"].as_string() == name)
                     .order_by(SyncRun.id.desc()).limit(1))


def _send(db: Session, settings: Settings, key: str, text: str) -> None:
    for tid in recipients(settings):
        notifications.enqueue(db, key=f"{key}:{tid}", telegram_id=tid, text=text)


def check_sources(db: Session, settings: Settings, now: datetime | None = None) -> list[str]:
    """Проверить источники; вернуть имена недоступных. Сообщения — только при смене состояния."""
    now = now or utcnow()
    if not worker_alive(db, now):
        return []  # worker стоит — не сыпать ложными тревогами (сам worker проверяется по журналам)
    down = []
    for w in SOURCES:
        if not w.enabled(settings):
            continue
        ok_at = last_ok(db, w)
        reason = None
        if ok_at is None or now - ok_at > w.max_age:
            ago = "ни одного успешного обращения" if ok_at is None else \
                f"последнее успешное обращение {int((now - ok_at).total_seconds() // 3600)} ч назад"
            reason = f"{ago} (порог {int(w.max_age.total_seconds() // 3600)} ч)"
        if w.name == "flashscore":
            block = recent_block(db, now)
            if block is not None and not (block.details or {}).get("cleared"):
                status = (block.params or {}).get("status")
                reason = f"отказ доступа к ресурсу «{(block.params or {}).get('resource')}» (HTTP {status})" + \
                    (f"; {reason}" if reason else "")
        state = _state(db, w.name)
        was_down = state is not None and state.status == "down"
        if reason:
            down.append(w.name)
            if not was_down:
                db.add(SyncRun(provider="monitor", sport="all", kind="source_alert", status="down",
                               params={"source": w.name}, finished_at=now, error=reason[:500]))
                db.commit()
                _send(db, settings, f"source-down:{w.name}:{now.strftime('%Y%m%d%H%M')}",
                      f"⚠️ SPORTIQ: источник недоступен — {w.title}.\n{reason}.\n"
                      "Данные по нему не обновляются; экспрессы и расчёт могут задержаться.")
        elif was_down:
            db.add(SyncRun(provider="monitor", sport="all", kind="source_alert", status="up",
                           params={"source": w.name}, finished_at=now))
            db.commit()
            since = _utc(state.started_at)
            dur = f" (сбой длился ~{max(1, int((now - since).total_seconds() // 3600))} ч)" if since else ""
            _send(db, settings, f"source-up:{w.name}:{now.strftime('%Y%m%d%H%M')}",
                  f"✅ SPORTIQ: источник снова работает — {w.title}{dur}.")
    return down


def check_worker(db: Session, settings: Settings, now: datetime | None = None) -> bool:
    """Наблюдатель за worker (запускается в контейнере бота): worker отмечает шаги в sync_runs каждую минуту.
    Нет отметок дольше WORKER_DOWN — одно сообщение; после восстановления — «снова работает». True — worker жив."""
    now = now or utcnow()
    last = _utc(db.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.provider == "sportiq")))
    alive = last is not None and now - last <= WORKER_DOWN
    state = _state(db, "worker")
    was_down = state is not None and state.status == "down"
    if not alive and not was_down:
        mins = "нет отметок" if last is None else f"{int((now - last).total_seconds() // 60)} мин без отметок"
        db.add(SyncRun(provider="monitor", sport="all", kind="source_alert", status="down", params={"source": "worker"},
                       finished_at=now, error=mins))
        db.commit()
        _send(db, settings, f"source-down:worker:{now.strftime('%Y%m%d%H%M')}",
              f"⚠️ SPORTIQ: фоновый обработчик (worker) не работает ({mins}). Не обновляются матчи и коэффициенты, "
              "не собираются экспрессы, нет повторных проверок и расчёта.\nПерезапуск на сервере: "
              "docker compose -f deploy/docker-compose.yml restart worker")
    elif alive and was_down:
        db.add(SyncRun(provider="monitor", sport="all", kind="source_alert", status="up", params={"source": "worker"},
                       finished_at=now))
        db.commit()
        _send(db, settings, f"source-up:worker:{now.strftime('%Y%m%d%H%M')}", "✅ SPORTIQ: фоновый обработчик снова работает.")
    return alive

