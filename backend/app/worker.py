"""Фоновый процесс: python -m app.worker

Каждую минуту:
  • синхронизация расписания и счёта (раз в games_sync_interval_min, сегодня и завтра UTC);
  • сборка экспрессов в моменты build_local_times (коэффициенты — только для кандидатов,
    в пределах odds_budget_per_sport);
  • повторная проверка событий за recheck_minutes до начала;
  • расчёт результатов завершённых матчей.
Состояние берётся из БД (sync_runs, версии отчётов), поэтому перезапуск не создаёт
повторных отчётов и уведомлений.
"""

from __future__ import annotations

import json
import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import Competition, ExpressReport, Match, SyncRun, utcnow
from app.providers.api_sports import HOSTS, ApiSportsClient
from app.ai.explainer import explain_pending
from app.services.express import build_expresses
from app.services.gameday import game_day, game_day_iso
from app.services.lifecycle import notify_built, notify_lineups, notify_match_events, run_rechecks, settle
from app.services.monitoring import alert_no_express, check_ai, check_results, check_sources
from app.services.match_context import odds_history
from app.services.odds import fetch_match_odds, is_fresh, last_fetch_time
from app.services.seed import seed_catalog
from app.services.sync import known_remaining, sync_games_by_date

logger = logging.getLogger("sportiq.worker")

# Приоритет турниров при расходе квоты на коэффициенты (меньше — раньше)
TOP_COMPETITIONS = [
    "fb-uefa-champions-league", "fb-eng-premier-league", "fb-esp-la-liga", "fb-ita-serie-a", "fb-ger-bundesliga",
    "fb-fra-ligue-1", "fb-rus-premier-league", "fb-uefa-europa-league", "hk-khl", "hk-nhl", "bk-nba",
    "bk-euroleague-men", "vb-rus-superleague-men", "vb-ita-top-men", "vb-pol-top-men",
]


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def make_clients(settings: Settings) -> dict[str, ApiSportsClient]:
    if not settings.api_sports_key:
        return {}
    with SessionLocal() as db:
        return {
            sport: ApiSportsClient(sport, settings.api_sports_key, reserve=settings.api_sports_reserve,
                                   initial_remaining=known_remaining(db, sport))
            for sport in HOSTS
            if settings.api_sports_enabled_for(sport)  # футбол — только Flashscore (откат: FOOTBALL_API_SPORTS_ENABLED)
        }


def make_tennis_client(settings: Settings):
    if not settings.tennis_api_key:
        return None
    from app.providers.tennis import TennisApiClient
    from app.services.tennis_sync import known_tennis_remaining, record_tennis_quota_checkpoint

    with SessionLocal() as db:
        remaining = known_tennis_remaining(db)
    return TennisApiClient(
        settings.tennis_api_key,
        host=settings.tennis_api_host,
        daily_limit=settings.tennis_api_daily_limit,
        reserve=settings.tennis_api_reserve,
        initial_remaining=remaining,
        on_quota_update=record_tennis_quota_checkpoint,
    )


def _last_run(db, kind: str, sport: str | None = None, **params: str) -> SyncRun | None:
    stmt = select(SyncRun).where(SyncRun.kind == kind)
    if sport:
        stmt = stmt.where(SyncRun.sport == sport)
    for key, value in params.items():
        stmt = stmt.where(SyncRun.params[key].as_string() == value)
    return db.scalar(stmt.order_by(SyncRun.id.desc()).limit(1))


def sync_if_due(clients: dict[str, ApiSportsClient], settings: Settings, now: datetime) -> None:
    with SessionLocal() as db:
        for sport, client in clients.items():
            last = _last_run(db, "games_by_date", sport)
            if last and now - _utc(last.started_at) < timedelta(minutes=settings.games_sync_interval_min):
                continue
            for day in (now.date(), (now + timedelta(days=1)).date()):
                sync_games_by_date(db, client, day, settings.timezone_default)


def _priority(comp_id: str, kind: str | None) -> int:
    if comp_id in TOP_COMPETITIONS:
        return TOP_COMPETITIONS.index(comp_id)
    return 100 + (0 if kind in ("league", "international_club") else 1)


def fetch_candidate_odds(clients: dict[str, ApiSportsClient], settings: Settings, local_date: str, now: datetime) -> int:
    """Коэффициенты для ближайших матчей дня, подходящих по времени, в пределах бюджета."""
    earliest = now + timedelta(hours=settings.express_min_lead_hours)
    fetched = 0
    with SessionLocal() as db:
        kinds = dict(db.execute(select(Competition.id, Competition.kind)).all())
        for sport, client in clients.items():
            matches = [
                m for m in db.scalars(select(Match).where(Match.date == local_date, Match.sport == sport,
                                                          Match.is_demo.is_(False), Match.status == "upcoming"))
                if _utc(m.start_time) >= earliest
            ]
            matches.sort(key=lambda m: (_priority(m.competition_id, kinds.get(m.competition_id)), m.start_time))
            budget = settings.odds_budget_per_sport
            for match in matches:
                if budget <= 0:
                    break
                if is_fresh(last_fetch_time(db, match.id), now, timedelta(hours=3)):
                    continue
                run = fetch_match_odds(db, client, match)
                budget -= run.requests_made
                fetched += 1
                if run.status == "skipped":  # квота в резерве — дальше не тратим
                    break
    return fetched + fetch_football_odds(settings, local_date, now)


DAILY_ODDS_MAX = 60  # запросов на вид спорта за суточный обход коэффициентов
DAILY_ODDS_KEEP = 25  # оставить на сборку экспрессов и повторные проверки этого дня
DAILY_ODDS_FRESH = timedelta(hours=12)


def daily_odds_step(clients: dict[str, ApiSportsClient], settings: Settings, now: datetime) -> int:
    """Раз в сутки: коэффициенты всех матчей «сегодня» и «завтра» (игровой день) по включённым турнирам —
    для вкладки «Коэффициенты» и «Матчи». Квота API-Sports мала (100/сутки на вид спорта), поэтому на сборку
    и повторные проверки остаётся запас, а матчи со свежими (12 ч) коэффициентами пропускаются."""
    if not _due("daily_odds_cycle", 24 * 60, now):
        return 0
    today = game_day(now, settings.timezone_default)
    days = (today.isoformat(), (today + timedelta(days=1)).isoformat())
    fetched = 0
    with SessionLocal() as db:
        kinds = dict(db.execute(select(Competition.id, Competition.kind)).all())
        enabled = set(db.scalars(select(Competition.id).where(Competition.enabled.is_(True))))
        for sport, client in clients.items():
            left = (client.remaining_today if client.remaining_today is not None else 100) - client.reserve - DAILY_ODDS_KEEP
            budget = min(DAILY_ODDS_MAX, max(0, left))
            matches = [m for m in db.scalars(select(Match).where(Match.date.in_(days), Match.sport == sport,
                                                                 Match.is_demo.is_(False), Match.status == "upcoming"))
                       if m.competition_id in enabled and _utc(m.start_time) > now]
            matches.sort(key=lambda m: (m.date, _priority(m.competition_id, kinds.get(m.competition_id)), m.start_time))
            for match in matches:
                if budget <= 0:
                    break
                if is_fresh(last_fetch_time(db, match.id), now, DAILY_ODDS_FRESH):
                    continue
                run = fetch_match_odds(db, client, match)
                budget -= max(1, run.requests_made)
                fetched += 1
                if run.status == "skipped":
                    break
                m = db.get(Match, match.id)
                m.payload = {**m.payload, "oddsHistory": odds_history(db, m)}
                db.commit()
    logger.info("Суточный обход коэффициентов: %s матчей", fetched)
    return fetched


FOOTBALL_ODDS_PER_BUILD = 60  # запросов Flashscore на одну сборку (футбол и хоккей) (один запрос — все рынки трёх букмекеров)


def fetch_football_odds(settings: Settings, local_date: str, now: datetime) -> int:
    """Футбол и хоккей (Flashscore): свежие коэффициенты матчей дня, подходящих по времени, перед сборкой экспресса."""
    sports = [s for s in ("football", "hockey", "tennis", "basketball", "volleyball") if settings.flashscore_for(s)]
    if not sports:
        return 0
    from app.providers.flashscore.client import FlashscoreAccessNotPermitted
    from app.services import flashscore_sync as fs
    from app.services.flashscore_network import fetch_match_parts, make_client

    earliest = now + timedelta(hours=settings.express_min_lead_hours)
    fetched = 0
    with SessionLocal() as db:
        kinds = dict(db.execute(select(Competition.id, Competition.kind)).all())
        matches = [m for m in db.scalars(select(Match).where(Match.date == local_date, Match.sport.in_(sports),
                                                             Match.is_demo.is_(False), Match.status == "upcoming"))
                   if _utc(m.start_time) >= earliest]
        matches.sort(key=lambda m: (_priority(m.competition_id, kinds.get(m.competition_id)), m.start_time))
        try:
            client = make_client(db, settings, max_requests=FOOTBALL_ODDS_PER_BUILD)
        except FlashscoreAccessNotPermitted:
            return 0
        try:
            for match in matches:
                if is_fresh(last_fetch_time(db, match.id), now, timedelta(hours=3)):
                    continue
                fm = fs.linked_fm(db, match)
                if fm is None:
                    continue
                run = fetch_match_parts(db, settings, fm, ("odds",), kind="odds", client=client, now=now)
                fetched += 1
                if run.status != "ok":  # лимит или отказ источника — дальше не запрашиваем
                    break
        finally:
            client.close()
    return fetched


def build_if_due(clients: dict[str, ApiSportsClient], settings: Settings, now: datetime) -> None:
    tz = ZoneInfo(settings.timezone_default)
    local_now = now.astimezone(tz)
    local_date = game_day_iso(now, settings.timezone_default)  # игровой день 06:00–06:00
    for slot in settings.build_local_times:
        hh, mm = (int(x) for x in slot.split(":"))
        if (local_now.hour, local_now.minute) < (hh, mm):
            continue
        with SessionLocal() as db:
            if _last_run(db, "build", date=local_date, slot=slot):
                continue
            run = SyncRun(provider="sportiq", sport="all", kind="build", params={"date": local_date, "slot": slot})
            db.add(run)
            existing = db.scalar(
                select(func.count()).select_from(ExpressReport)
                .where(ExpressReport.date == local_date, ExpressReport.is_demo.is_(False),
                       ExpressReport.id.not_like("my-%"))  # свои экспрессы пользователя мест бота не занимают
            ) or 0
            if existing >= settings.express_max_per_day:
                # Места заняты — квоту на коэффициенты не тратим
                run.status, run.finished_at, run.error = "skipped", utcnow(), "Экспрессы на дату уже собраны"
                db.commit()
                continue
            db.commit()
        fetched = fetch_candidate_odds(clients, settings, local_date, now)
        with SessionLocal() as db:
            stats: dict[str, Any] = {}
            from app.services.match_refresh import prefetch_missing_books, refresh_for_build

            reports = build_expresses(db, settings, local_date, now, stats=stats, refresh=refresh_for_build(db, settings, now),
                                      prefetch=prefetch_missing_books(db, settings, now))
            notify_built(db, settings, reports)
            bot_reports = db.scalar(select(func.count()).select_from(ExpressReport).where(
                ExpressReport.date == local_date, ExpressReport.is_demo.is_(False),
                ExpressReport.id.not_like("my-%"))) or 0
            if bot_reports == 0 and slot == settings.build_local_times[-1]:
                alert_no_express(db, settings, local_date, stats.get("matches", 0), stats.get("candidates", 0))
            run = db.get(SyncRun, run.id)
            run.status, run.finished_at = "ok", utcnow()
            run.items_received, run.items_saved = fetched, len(reports)
            # журнал попытки: правила, число матчей и кандидатов на каждом шаге, дозапросы, найденные пары и теневые
            # варианты — и для пустых сборок (13.12.2026, отчёт Codex: раньше сохранялся только список отчётов)
            run.details = {"reports": [r.id for r in reports], "stats": json.loads(json.dumps(stats, default=str))}
            db.commit()
        logger.info("build %s %s: коэффициенты для %s матчей, экспрессов %s", local_date, slot, fetched, len(reports))


def _due(kind: str, minutes: int, now: datetime) -> bool:
    """Шаг выполняется не чаще раза в minutes (по журналу sync_runs — переживает перезапуск)."""
    with SessionLocal() as db:
        last = _last_run(db, kind)
        if last and now - _utc(last.started_at) < timedelta(minutes=minutes):
            return False
        db.add(SyncRun(provider="sportiq", sport="all", kind=kind, params={}, status="ok", finished_at=now))
        db.commit()
    return True


def context_step(settings: Settings, now: datetime) -> None:
    """Новости (RSS раз в час), погода (раз в 10 минут), сведения из новостей для экспрессов."""
    from app.providers.open_meteo import OpenMeteoClient
    from app.services.news import collect_feeds, refresh_express_news
    from app.services.weather import refresh_weather

    if _due("rss_cycle", 60, now):
        with SessionLocal() as db:
            collect_feeds(db)
    if _due("weather_cycle", 10, now):
        with SessionLocal() as db, OpenMeteoClient() as weather:
            refresh_weather(db, weather, now)
    if _due("news_cycle", 60, now):
        with SessionLocal() as db:
            refresh_express_news(db, settings, now)


def schedule_ahead(clients: dict[str, ApiSportsClient], settings: Settings, now: datetime) -> None:
    """Раз в сутки — вчерашний день (итоговые счета поздних матчей, накопление формы команд).
    Бесплатный тариф отдаёт матчи только за вчера, сегодня и завтра (проверено 29.11.2026),
    поэтому история и календарь копятся постепенно."""
    if not _due("schedule_cycle", 24 * 60, now):
        return
    with SessionLocal() as db:
        for client in clients.values():
            sync_games_by_date(db, client, (now - timedelta(days=1)).date(), settings.timezone_default)


def google_sports_step(settings: Settings, now: datetime) -> None:
    """Google Sports (SerpApi): таблицы, матчи, при запасе квоты — лидеры и резервный поиск.
    Без ключа или при SERPAPI_ENABLED=false — пропуск; ошибки не останавливают остальные шаги."""
    if not (settings.serpapi_enabled and settings.serpapi_key):
        return
    if not _due("serp_cycle", settings.serpapi_sync_interval_min, now):
        return
    from app.providers.serpapi import SerpApiClient
    from app.services.google_sports_sync import budget, run_sync

    with SessionLocal() as db, SerpApiClient(settings.serpapi_key) as client:
        b = budget(db, settings, now)
        if not b.allowed:
            logger.info("Google Sports: пропуск — %s", b.reason)
            return
        rich = b.month_used < (settings.serpapi_monthly_limit - settings.serpapi_monthly_reserve) // 3
        report = run_sync(db, settings, client, max_requests=2, include_stats=rich)
        logger.info("Google Sports: запросов %s; %s", report.requests, "; ".join(report.lines[-4:]))


def flashscore_step(settings: Settings, now: datetime) -> None:
    """Flashscore: только импорт новых HAR-файлов из FLASHSCORE_HAR_DIR (без сети, без массовой загрузки).
    Файл импортируется один раз (по SHA-256); ошибки не останавливают остальные шаги."""
    if not settings.flashscore_enabled:
        return
    folder = Path(settings.flashscore_har_dir)
    if not folder.is_dir() or not _due("flashscore_cycle", settings.flashscore_import_interval_min, now):
        return
    from app.services.flashscore_sync import import_new_files

    with SessionLocal() as db:
        done = import_new_files(db, folder)
    if done:
        logger.info("Flashscore: импортировано файлов %s", len(done))


_net_thread: threading.Thread | None = None


def flashscore_network_step(settings: Settings, now: datetime) -> None:
    """Футбол: сетевой сбор Flashscore. Без подтверждённого права на использование данных — не выполняется,
    источник показывается как недоступный (данные футбола не подменяются другими поставщиками)."""
    from app.services.flashscore_network import run_cycle, update_source_status

    with SessionLocal() as db:
        if not settings.flashscore_network_allowed:
            if _due("flashscore_status", 60, now):
                update_source_status(db, settings)
            return
    global _net_thread
    if _net_thread is not None and _net_thread.is_alive():
        return  # прошлый цикл ещё идёт
    with SessionLocal() as db:
        if not _due("flashscore_net", settings.flashscore_sync_interval_min, now):
            return

    def run() -> None:
        try:
            with SessionLocal() as db:
                report = run_cycle(db, settings, now)
            logger.info("Flashscore: запросов %s; %s", report.requests, report.counts)
        except Exception:  # noqa: BLE001
            logger.exception("Цикл Flashscore завершился ошибкой")
        history_backfill(settings)  # в том же потоке: Flashscore не опрашивается двумя потоками сразу
        try:  # полный сезон со страниц команд — для лиг с неполной расчётной таблицей (по одной за цикл)
            from app.services.flashscore_network import fill_tables_step

            with SessionLocal() as db:
                filled = fill_tables_step(db, settings)
            if filled:
                logger.info("Таблицы: догружен сезон %s", filled)
        except Exception:  # noqa: BLE001
            logger.exception("Догрузка сезона со страниц команд завершилась ошибкой")

    # Цикл идёт ~15 минут: в отдельном потоке, чтобы не задерживать повторные проверки, расчёт и уведомления
    _net_thread = threading.Thread(target=run, name="flashscore-net", daemon=True)
    _net_thread.start()


def history_backfill(settings: Settings) -> None:
    """История коэффициентов для проверки модели: на остаток суточного лимита Flashscore (резерв штатной работе),
    не больше MODEL_HISTORY_REQUESTS_PER_CYCLE за цикл; от новых матчей к старым до MODEL_HISTORY_SINCE."""
    if not settings.model_history_since:
        return
    from app.services.flashscore_network import backfill_history_odds

    try:
        since = datetime.fromisoformat(settings.model_history_since).replace(tzinfo=timezone.utc)
        with SessionLocal() as db:
            run = backfill_history_odds(db, settings, since, max_requests=settings.model_history_requests_per_cycle,
                                        reserve=settings.model_history_reserve)
        if run.requests_made:
            logger.info("История коэффициентов: %s запросов, %s", run.requests_made, run.details)
    except Exception:  # noqa: BLE001
        logger.exception("Догрузка истории коэффициентов завершилась ошибкой")


def model_step(now: datetime) -> None:
    """Вероятности model-v1 в карточках предстоящих матчей (режим наблюдения) — раз в час."""
    if not _due("model_v1_cycle", 60, now):
        return
    from app.services.model_v1 import refresh_card_predictions

    with SessionLocal() as db:
        n = refresh_card_predictions(db)
    logger.info("model-v1: обновлено карточек %s", n)


def flashscore_prematch_step(settings: Settings, now: datetime) -> None:
    """Футбол, ближайшие 2,5 часа: официальный состав (каждые 10 минут до публикации) и коэффициенты.
    Без матчей в окне запросов нет."""
    if not settings.flashscore_network_allowed or not _due("flashscore_prematch_cycle", 5, now):
        return
    from app.services.flashscore_network import run_prematch_cycle

    with SessionLocal() as db:
        done = run_prematch_cycle(db, settings, now)
    if done:
        logger.info("Flashscore: предматчевых обновлений %s", done)


def olimpbet_step(settings: Settings, now: datetime) -> None:
    """Привязка матчей Olimpbet к карточкам (список на 48 ч, 1 запрос на вид спорта) — раз в час.
    Коэффициенты Olimpbet обновляются вместе с коэффициентами Flashscore (fetch_match_parts)."""
    if not settings.olimpbet_enabled or not _due("olimpbet_link_cycle", settings.olimpbet_link_interval_min, now):
        return
    from app.services.olimpbet_sync import link_events

    with SessionLocal() as db:
        run = link_events(db, settings, now)
    logger.info("Olimpbet: привязка %s, %s", run.status, (run.details or {}).get("counts"))


def winline_step(settings: Settings, now: datetime) -> None:
    """Winline.kz: привязка матчей раз в час (1 запрос на вид спорта), коэффициенты всех привязанных матчей
    ближайших 72 ч — раз в 10 минут одним запросом."""
    if not settings.winline_enabled:
        return
    from app.services.winline_sync import link_events, refresh_odds

    if _due("winline_link_cycle", settings.winline_link_interval_min, now):
        with SessionLocal() as db:
            run = link_events(db, settings, now)
        logger.info("Winline: привязка %s, %s", run.status, (run.details or {}).get("counts"))
    if _due("winline_odds_cycle", settings.winline_odds_interval_min, now):
        with SessionLocal() as db:
            run = refresh_odds(db, settings, now=now)
        if run is not None:
            logger.info("Winline: коэффициенты %s, %s", run.status, (run.details or {}).get("counts"))


_experts_thread: threading.Thread | None = None


def experts_step(settings: Settings, now: datetime) -> None:
    """Мнения экспертов раз в час: сайты (≈16 запросов), YouTube-ролики с субтитрами, ставки из роликов и выводы ИИ
    по матчам, итоги и сводки в карточках. В отдельном потоке — ИИ и YouTube занимают минуты."""
    global _experts_thread
    if not (settings.experts_enabled or settings.youtube_enabled or settings.telegram_enabled):
        return
    if _experts_thread is not None and _experts_thread.is_alive():
        return
    if not _due("experts_cycle", settings.experts_interval_min, now):
        return
    from app.services.expert_ai import run_cycle

    def run() -> None:
        logger.info("Эксперты: цикл начат")
        try:
            with SessionLocal() as db:
                report = run_cycle(db, settings, now)
            logger.info("Эксперты: %s", report)
        except BaseException as exc:  # noqa: BLE001 — SystemExit из сторонней библиотеки иначе молча завершает поток
            logger.exception("Цикл экспертов завершился ошибкой")
            try:  # не молча: 09–12.12 цикл падал каждый час трое суток, и этого никто не видел
                from app.services.monitoring import _send

                with SessionLocal() as db:
                    _send(db, settings, f"experts-crash:{now:%Y-%m-%d}",
                          f"⚠️ SPORTIQ: цикл мнений экспертов завершился ошибкой ({type(exc).__name__}: "
                          f"{str(exc)[:200]}). Прогнозы не рассчитываются, карточки не обновляются — смотрите "
                          "логи worker.")
                    db.commit()
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось отправить оповещение о сбое цикла экспертов")

    _experts_thread = threading.Thread(target=run, name="experts", daemon=True)
    _experts_thread.start()


def live_step(settings: Settings, now: datetime) -> None:
    """Живой счёт идущих матчей (Olimpbet) — раз в 3 минуты, только когда есть идущие привязанные матчи."""
    if not settings.olimpbet_enabled or not _due("olimpbet_live", 3, now):
        return
    from app.services.olimpbet_sync import live_scores

    with SessionLocal() as db:
        live_scores(db, settings, now)


def enrich_step(clients: dict[str, ApiSportsClient], now: datetime) -> None:
    """Статистика и контекст карточек ближайших матчей — раз в 30 минут."""
    from app.providers.open_meteo import OpenMeteoClient
    from app.services.match_context import enrich_upcoming

    if not _due("enrich_cycle", 30, now):
        return
    with SessionLocal() as db, OpenMeteoClient() as geo:
        enrich_upcoming(db, clients, geo, now)


def tennis_step(tennis_client, settings: Settings, now: datetime) -> None:  # noqa: ANN001
    """Синхронизация расписания, результатов, рейтингов и контекста тенниса."""
    if tennis_client is None:
        return
    from app.services.tennis_sync import (
        enrich_tennis_upcoming,
        sync_tennis_rankings,
        sync_tennis_results,
        sync_tennis_upcoming,
    )

    if _due("tennis_sync_cycle", settings.tennis_sync_interval_min, now):
        with SessionLocal() as db:
            sync_tennis_upcoming(db, tennis_client, settings)
    if _due("tennis_results_cycle", 24 * 60, now):
        with SessionLocal() as db:
            sync_tennis_results(db, tennis_client, (now - timedelta(days=1)).date(), settings.timezone_default)
    if _due("tennis_rankings_cycle", settings.tennis_rankings_ttl_hours * 60, now):
        with SessionLocal() as db:
            sync_tennis_rankings(db, tennis_client, settings)
    if _due("tennis_enrich_cycle", 60, now):
        with SessionLocal() as db:
            enrich_tennis_upcoming(db, tennis_client, settings, now, max_remote_matches=4)


def tick(settings: Settings, now: datetime | None = None) -> None:
    now = now or utcnow()
    clients = make_clients(settings)
    tennis_client = make_tennis_client(settings)
    try:
        for step, fn in (("sync", sync_if_due), ("build", build_if_due), ("daily_odds", daily_odds_step)):
            try:
                fn(clients, settings, now)
            except Exception:  # noqa: BLE001 — один сбой не останавливает остальные шаги
                logger.exception("Шаг %s завершился ошибкой", step)
        try:
            tennis_step(tennis_client, settings, now)
        except Exception:  # noqa: BLE001
            logger.exception("Шаг tennis завершился ошибкой")
        try:
            context_step(settings, now)
        except Exception:  # noqa: BLE001
            logger.exception("Шаг context (новости, погода) завершился ошибкой")
        for step, fn in (("schedule", lambda: schedule_ahead(clients, settings, now)),
                         ("google_sports", lambda: google_sports_step(settings, now)),
                         ("flashscore", lambda: flashscore_step(settings, now)),
                         ("flashscore_network", lambda: flashscore_network_step(settings, now)),
                         ("flashscore_prematch", lambda: flashscore_prematch_step(settings, now)),
                         ("olimpbet", lambda: olimpbet_step(settings, now)),
                         ("olimpbet_live", lambda: live_step(settings, now)),
                         ("winline", lambda: winline_step(settings, now)),
                         ("experts", lambda: experts_step(settings, now)),
                         ("model_v1", lambda: model_step(now)),
                         ("enrich", lambda: enrich_step(clients, now))):
            try:
                fn()
            except Exception:  # noqa: BLE001
                logger.exception("Шаг %s завершился ошибкой", step)
        with SessionLocal() as db:
            try:
                run_rechecks(db, clients, settings, now)
            except Exception:  # noqa: BLE001
                logger.exception("Шаг recheck завершился ошибкой")
                db.rollback()
            try:
                settle(db, settings)
            except Exception:  # noqa: BLE001
                logger.exception("Шаг settle завершился ошибкой")
                db.rollback()
            try:
                notify_match_events(db, settings, now)  # матч начался / завершён, экспресс решён
            except Exception:  # noqa: BLE001
                logger.exception("Шаг match_events завершился ошибкой")
                db.rollback()
            try:
                notify_lineups(db, settings, now)  # «вышел официальный состав» по событиям экспрессов
            except Exception:  # noqa: BLE001
                logger.exception("Шаг lineup_notify завершился ошибкой")
                db.rollback()
            try:
                if _due("source_monitor", 10, now):
                    check_sources(db, settings, now)  # оповещение о длительной недоступности источника
                    check_results(db, settings, now)  # событие экспресса без итога спустя 3 ч после окончания
                    check_ai(db, settings, now)  # ИИ не отвечает (нет средств на счёте OpenAI и т. п.)
            except Exception:  # noqa: BLE001
                logger.exception("Шаг source_monitor завершился ошибкой")
                db.rollback()
            try:
                explain_pending(db, settings)  # ИИ-объяснения новых версий; без ключа — пропуск
            except Exception:  # noqa: BLE001
                logger.exception("Шаг explain завершился ошибкой")
                db.rollback()
    finally:
        for client in clients.values():
            client.close()
        if tennis_client is not None:
            tennis_client.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    if not settings.api_sports_key and not settings.tennis_api_key:
        raise SystemExit("Не заданы ни API_SPORTS_KEY, ни TENNIS_API_KEY")
    with SessionLocal() as db:
        seed_catalog(db)
        from app.services.gameday import regroup_match_dates

        regroup_match_dates(db, settings.timezone_default)  # даты матчей — по игровому дню (06:00–06:00)
    stop = False

    def _stop(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    logger.info("worker запущен; сборка в %s (%s)", ", ".join(settings.build_local_times), settings.timezone_default)
    while not stop:
        started = time.monotonic()
        tick(settings)
        time.sleep(max(1.0, 60 - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
