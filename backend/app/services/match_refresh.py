"""Кнопка «Обновить» в карточке матча и подгрузка свежих данных при открытии.

Футбол (Flashscore): все доступные сейчас части матча одним проходом — состав (официальный или вероятный),
отсутствующие, форма, бомбардиры, коэффициенты; после матча — сводная статистика и статистика игроков.
Остальные виды спорта (API-Sports): только коэффициенты — суточная квота мала.

Защита источника и квоты: ручное обновление матча не чаще раза в минуту; при открытии карточки (auto) —
только если данным больше 10 минут; API-Sports — не чаще раза в 10 минут на матч.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, SyncRun, utcnow

MANUAL_COOLDOWN = timedelta(seconds=60)
AUTO_MIN_AGE = timedelta(minutes=10)
API_SPORTS_COOLDOWN = timedelta(minutes=10)
MANUAL_INTERVAL_SEC = 0.7  # пауза между запросами одного обновления (вместо 3 с фонового цикла)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).isoformat(timespec="seconds").replace("+00:00", "Z")


def _last_run(db: Session, kinds: tuple[str, ...], match_id: str) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.kind.in_(kinds), SyncRun.params["matchId"].as_string() == match_id)
                     .order_by(SyncRun.id.desc()).limit(1))


def _result(refreshed: bool, reason: str, **extra: Any) -> dict[str, Any]:
    return {"refreshed": refreshed, "reason": reason, **extra}


def refresh_match(db: Session, settings: Settings, match: Match, *, auto: bool = False,
                  now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    if match.is_demo:
        return _result(False, "Демонстрационные данные не обновляются.")
    if match.sport in ("football", "hockey", "tennis", "basketball", "volleyball") and settings.flashscore_for(match.sport):
        return _refresh_football(db, settings, match, auto, now)
    return _refresh_api_sports(db, settings, match, auto, now)


def _refresh_football(db: Session, settings: Settings, match: Match, auto: bool, now: datetime) -> dict[str, Any]:
    from app.services import flashscore_sync as fs
    from app.services.flashscore_network import fetch_match_parts, parts_for

    if not settings.flashscore_network_allowed:
        return _result(False, "Сетевой сбор Flashscore выключен.")
    fm = fs.linked_fm(db, match)
    if fm is None:
        return _result(False, "Матч не найден на Flashscore — обновлять нечего.")
    last = _last_run(db, ("flashscore_net_manual",), match.id)
    if last is not None and now - _utc(last.started_at) < MANUAL_COOLDOWN:
        wait = int((MANUAL_COOLDOWN - (now - _utc(last.started_at))).total_seconds()) + 1
        return _result(False, f"Матч только что обновлялся. Повторить можно через {wait} с.", retryAfterSec=wait)
    if auto:
        fetched = [datetime.fromisoformat(v) for v in ((fm.details or {}).get("netFetched") or {}).values()]
        if fetched and now - _utc(max(fetched)) < AUTO_MIN_AGE:
            return _result(False, "Данные свежие — обновление не требуется.", updatedAt=_iso(max(fetched)))
    parts = parts_for(fm, match.sport)
    run = fetch_match_parts(db, settings, fm, parts, kind="manual", interval_sec=MANUAL_INTERVAL_SEC, now=now)
    if run.status != "ok":
        return _result(False, f"Flashscore не ответил: {run.error or run.status}", source="Flashscore")
    return _result(True, "Обновлено из Flashscore.", source="Flashscore", parts=list(parts),
                   requests=run.requests_made, updatedAt=_iso(now))


def _refresh_api_sports(db: Session, settings: Settings, match: Match, auto: bool, now: datetime) -> dict[str, Any]:
    from app.providers.api_sports import ApiSportsClient
    from app.services.match_context import odds_history
    from app.services.odds import fetch_match_odds
    from app.services.sync import known_remaining

    if match.sport not in ("hockey", "basketball", "volleyball", "football") or not settings.api_sports_key \
            or not settings.api_sports_enabled_for(match.sport):
        return _result(False, "Для этого вида спорта ручное обновление недоступно.")
    last = _last_run(db, ("odds",), match.id)
    if last is not None and now - _utc(last.started_at) < API_SPORTS_COOLDOWN:
        return _result(False, "Коэффициенты обновлялись меньше 10 минут назад (бережём суточную квоту API-Sports).",
                       updatedAt=_iso(last.finished_at or last.started_at))
    if auto:
        return _result(False, "Автообновление при открытии — только для видов спорта из Flashscore (квота API-Sports ограничена).")
    client = ApiSportsClient(match.sport, settings.api_sports_key, reserve=settings.api_sports_reserve,
                             initial_remaining=known_remaining(db, match.sport))
    try:
        run = fetch_match_odds(db, client, match)
    finally:
        client.close()
    if run.status != "ok":
        return _result(False, f"API-Sports: {run.error or run.status}", source="API-Sports")
    m = db.get(Match, match.id)
    m.payload = {**m.payload, "oddsHistory": odds_history(db, m)}
    db.commit()
    return _result(True, "Коэффициенты обновлены (API-Sports).", source="API-Sports", parts=["odds"],
                   requests=run.requests_made, updatedAt=_iso(now))
