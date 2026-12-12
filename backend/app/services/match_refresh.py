"""Кнопка «Обновить» в карточке матча и подгрузка свежих данных при открытии.

Футбол (Flashscore): все доступные сейчас части матча одним проходом — состав (официальный или вероятный),
отсутствующие, форма, бомбардиры, коэффициенты; после матча — сводная статистика и статистика игроков.
Остальные виды спорта (API-Sports): только коэффициенты — суточная квота мала.

Защита источника и квоты: ручное обновление матча не чаще раза в минуту; при открытии карточки (auto) —
только если данным больше 10 минут; API-Sports — не чаще раза в 10 минут на матч.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Match, SyncRun, utcnow

log = logging.getLogger("sportiq.match_refresh")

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
        return _result(False, "Обновление данных сейчас выключено.")
    fm = fs.linked_fm(db, match)
    if fm is None:
        return _result(False, "Для этого матча обновлять нечего.")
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
        return _result(False, "Не удалось обновить — попробуйте позже.", source="Flashscore")
    return _result(True, "Обновлено.", source="Flashscore", parts=list(parts),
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
        return _result(False, "Коэффициенты обновлялись меньше 10 минут назад.",
                       updatedAt=_iso(last.finished_at or last.started_at))
    if auto:
        return _result(False, "Автообновление при открытии для этого вида спорта не выполняется.")
    client = ApiSportsClient(match.sport, settings.api_sports_key, reserve=settings.api_sports_reserve,
                             initial_remaining=known_remaining(db, match.sport))
    try:
        run = fetch_match_odds(db, client, match)
    finally:
        client.close()
    if run.status != "ok":
        return _result(False, "Не удалось обновить — попробуйте позже.", source="API-Sports")
    m = db.get(Match, match.id)
    m.payload = {**m.payload, "oddsHistory": odds_history(db, m)}
    db.commit()
    return _result(True, "Коэффициенты обновлены.", source="API-Sports", parts=["odds"],
                   requests=run.requests_made, updatedAt=_iso(now))


def refresh_odds(db: Session, settings: Settings, match: Match, now: datetime | None = None) -> dict[str, Any]:
    """Только коэффициенты матча (1xBet, Winline, Olimpbet) — для кнопки «Обновить» на вкладке «Экспрессы».
    Не чаще раза в минуту на матч: в пределах минуты котировки считаются свежими."""
    from app.services import flashscore_sync as fs
    from app.services.flashscore_network import fetch_match_parts

    now = now or utcnow()
    if match.is_demo:
        return _result(False, "Демонстрационные данные не обновляются.")
    if not (settings.flashscore_for(match.sport) and settings.flashscore_network_allowed):
        return _refresh_api_sports(db, settings, match, False, now)
    fm = fs.linked_fm(db, match)
    if fm is None:
        return _result(False, "Для этого матча обновлять нечего.")
    last = _last_run(db, ("flashscore_net_odds_manual",), match.id)
    if last is not None and now - _utc(last.started_at) < MANUAL_COOLDOWN:
        return _result(False, "Коэффициенты обновлялись меньше минуты назад.", updatedAt=_iso(last.started_at))
    run = fetch_match_parts(db, settings, fm, ("odds",), kind="odds_manual", interval_sec=MANUAL_INTERVAL_SEC, now=now)
    if run.status != "ok":
        return _result(False, "Не удалось обновить — попробуйте позже.")
    return _result(True, "Коэффициенты обновлены.", requests=run.requests_made, updatedAt=_iso(now))


def refresh_for_build(db: Session, settings: Settings, now: datetime | None = None):
    """Функция для сборки в два прохода: заново запрашивает коэффициенты матчей лучших пар перед публикацией.
    Возвращает число обновлённых матчей."""
    def run(matches: list[Match]) -> int:
        n = 0
        for m in matches:
            try:
                if refresh_odds(db, settings, m, now).get("refreshed"):
                    n += 1
            except Exception as exc:  # noqa: BLE001 — сбой одного матча не мешает остальным
                log.warning("обновление кэфов %s перед сборкой: %s", m.id, exc)
        return n
    return run


def prefetch_missing_books(db: Session, settings: Settings, now: datetime | None = None):
    """Функция для сборки: дозапрос контор, которых не хватает матчу до правила числа контор (express.short_of_books).
    Olimpbet — 1 запрос на матч (~1 МБ; фоновый цикл Flashscore его не запрашивает), Winline — один запрос на все
    матчи. Не больше express_prefetch_max матчей за сборку; суточные лимиты контор соблюдаются их клиентами.
    Возвращает число матчей, по которым запрос прошёл (13.12.2026, отчёт Codex)."""
    from app.services import olimpbet_sync, winline_sync
    from app.services.express import book_key
    from app.services.odds import latest_quotes

    def run(matches: list[Match]) -> int:
        at = now or utcnow()
        matches = matches[: max(0, int(getattr(settings, "express_prefetch_max", 60)))]
        books = {m.id: {book_key(q.bookmaker) for q in latest_quotes(db, m.id)} for m in matches}
        done: set[str] = set()
        no_winline = [m.id for m in matches if "Winline" not in books[m.id]]
        if no_winline:
            try:
                wl = winline_sync.refresh_odds(db, settings, no_winline, now=at)
                if wl is not None and wl.status == "ok":
                    done.update(no_winline)
            except Exception as exc:  # noqa: BLE001 — сбой одной конторы не мешает другой
                log.warning("Winline перед сборкой: %s", exc)
        no_olimp = [m.id for m in matches if "Olimpbet" not in books[m.id]]
        client = olimpbet_sync.make_client(db, settings, max_requests=len(no_olimp)) if no_olimp else None
        if client is not None:
            try:
                for mid in no_olimp:
                    try:
                        ol = olimpbet_sync.refresh_match_odds(db, settings, mid, at, client=client)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("Olimpbet %s перед сборкой: %s", mid, exc)
                        continue
                    if ol is not None and ol.status == "ok":
                        done.add(mid)
                    if client.requests >= client.max_requests:
                        break
            finally:
                client.close()
        return len(done)
    return run
