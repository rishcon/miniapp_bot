"""Служебные команды.

  python -m app.cli seed-catalog            # каталог соревнований (раздел 4 ТЗ)
  python -m app.cli seed-demo               # демо-набор, даты сдвигаются к сегодня
  python -m app.cli quota                   # остаток запросов (по журналу; --live тратит 1 запрос)
  python -m app.cli coverage [--refresh]    # матрица покрытия → docs/coverage.md
  python -m app.cli sync [--date D] [--sport S]   # расписание и счёт за дату UTC
  python -m app.cli build [--date D]        # коэффициенты кандидатов + сборка экспрессов на местную дату
  python -m app.cli recheck                 # повторная проверка событий, у которых наступило окно
  python -m app.cli settle                  # результаты завершённых матчей → история
  python -m app.cli explain                 # ИИ-объяснения последних версий экспрессов (OpenAI)
  python -m app.cli ai-check                # проверить ключ OpenAI и доступность модели (без генерации)
  python -m app.cli backfill --days 1 --ahead 1    # даты вне сегодня (бесплатно — только вчера и завтра)
  python -m app.cli enrich                  # статистика и контекст карточек ближайших матчей
  python -m app.cli serp-check              # ключ и остаток квоты SerpApi (бесплатно, без поиска)
  python -m app.cli serp-discover --competition ID [--name "La Liga"]   # kgmid турнира через Wikidata
  python -m app.cli serp-standings --competition ID [--season KGMID] [--dry-run] [--force]
  python -m app.cli serp-sync [--max-requests N] [--sport S] [--competition ID] [--stats] [--no-search] [--dry-run]
  python -m app.cli serp-coverage           # отчёт → docs/coverage-google.md
  python -m app.cli serp-review             # неоднозначные соответствия kgmid (ручная проверка)
  python -m app.cli serp-link --type team --ref hockey:373 --kgmid /m/0c17df   # подтвердить вручную
  python -m app.cli flashscore-inspect --file ../research/flashscore/Football/матч.har   # категории в HAR
  python -m app.cli flashscore-import --file F.har [--competition ID] [--season 2026/2027] [--dry-run] [--force]
  python -m app.cli flashscore-coverage      # отчёт → docs/coverage-flashscore.md
  python -m app.cli flashscore-review        # неоднозначные соответствия (турниры, матчи, команды)
  python -m app.cli flashscore-link --type team --ref team:12 --provider api-sports --external football:42
  python -m app.cli flashscore-export --out ../exports [--format csv|parquet] [--as-of 2026-11-29T16:30]
  python -m app.cli flashscore-sync [--competition ID] [--max-requests N] [--no-history]   # только при наличии права
  python -m app.cli flashscore-status        # источники футбола, разрешение, отказы, найденные турниры
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services.gameday import game_day_iso
from app.config import get_settings
from app.db import SessionLocal
from app.providers.api_sports import HOSTS, ApiSportsClient
from app.providers.base import ProviderError
from app.services.coverage import coverage_rows, refresh_coverage, render_markdown
from app.services.seed import seed_catalog, seed_demo
from app.services.sync import known_remaining, sync_games_by_date

DOCS = Path(__file__).resolve().parents[2] / "docs"


def _client(sport: str) -> ApiSportsClient:
    settings = get_settings()
    if not settings.api_sports_enabled_for(sport):
        raise SystemExit(f"API-Sports отключён для «{sport}»: источник футбольных данных — Flashscore "
                         "(для отката задайте FOOTBALL_API_SPORTS_ENABLED=true в backend/.env)")
    with SessionLocal() as db:
        remaining = known_remaining(db, sport)
    return ApiSportsClient(sport, settings.api_sports_key, reserve=settings.api_sports_reserve, initial_remaining=remaining)


def _tennis_client():
    from app.providers.tennis import TennisApiClient
    from app.services.tennis_sync import known_tennis_remaining, record_tennis_quota_checkpoint

    settings = get_settings()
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


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # URL запросов SerpApi содержат api_key
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed-catalog")
    sub.add_parser("regroup-dates", help="Пересчитать даты матчей по игровому дню (06:00–06:00)")
    sub.add_parser("seed-demo")
    quota = sub.add_parser("quota")
    quota.add_argument("--live", action="store_true", help="спросить /status (расходует 1 запрос)")
    cov = sub.add_parser("coverage")
    cov.add_argument("--refresh", action="store_true", help="запросить /leagues (1 запрос на вид спорта)")
    sync = sub.add_parser("sync")
    sync.add_argument("--date", type=date.fromisoformat, default=None, help="дата UTC, по умолчанию сегодня")
    sync.add_argument("--sport", choices=sorted([*HOSTS, "tennis"]), action="append")
    build = sub.add_parser("build")
    build.add_argument("--date", default=None, help="местная дата YYYY-MM-DD, по умолчанию сегодня")
    build.add_argument("--replace", action="store_true",
                       help="пересобрать экспрессы бота на дату по текущим правилам (новая версия, прежняя сохраняется)")
    build.add_argument("--fresh", action="store_true", help="новый поиск новостей ИИ для кандидатов, мимо кеша 6 ч")
    build.add_argument("--only", help="пересобрать только этот экспресс (например exp-2026-12-08-2)")
    sub.add_parser("recheck")
    sub.add_parser("settle")
    sub.add_parser("explain")
    sub.add_parser("ai-check")
    backfill = sub.add_parser("backfill")
    backfill.add_argument("--days", type=int, default=1)
    backfill.add_argument("--ahead", type=int, default=1)
    backfill.add_argument("--sport", choices=sorted(HOSTS), action="append")
    sub.add_parser("enrich")
    mf = sub.add_parser("model-filter-eval", help="model-v1 как фильтр market-v1: итоги «согласна / против»")
    mf.add_argument("--since", required=True)
    me = sub.add_parser("model-eval", help="model-v1 против рынка на сыгранных матчах (обучение/проверка по времени)")
    me.add_argument("--since", required=True, help="YYYY-MM-DD")
    me.add_argument("--variant", default="latest", choices=["latest", "opening"])
    me.add_argument("--out", default=None)
    ml = sub.add_parser("model-lab", help="эксперимент: рынок / model-v1 / статистика на одинаковых исходах (на отбор не влияет)")
    ml.add_argument("--since", required=True, help="YYYY-MM-DD")
    ml.add_argument("--train-end", required=True, help="начало проверочной выборки, YYYY-MM-DD")
    ml.add_argument("--test-start", required=True, help="начало тестовой выборки, YYYY-MM-DD")
    ml.add_argument("--until", default=None)
    ml.add_argument("--out", default=None)
    sub.add_parser("experts-sync", help="мнения экспертов: сайты, YouTube, ставки из роликов, выводы ИИ, итоги, сводки")
    sub.add_parser("telegram-login", help="разовый вход в Telegram для чтения каналов (телефон и код — в терминале)")
    sub.add_parser("telegram-check", help="доступ аккаунта к каждому каналу TELEGRAM_CHANNELS")
    sub.add_parser("telegram-sync", help="посты каналов → ставки (ИИ, в т. ч. купоны-картинки) → мнения экспертов")
    es = sub.add_parser("experts-stats", help="точность прогнозов экспертов по сайтам и авторам")
    es.add_argument("--since", required=True, help="YYYY-MM-DD")
    es.add_argument("--min-tips", type=int, default=5)
    pa = sub.add_parser("precheck-audit", help="учёт ИИ-проверки кандидатов: итоги и сдвиг коэффициентов")
    pa.add_argument("--out", default=None, help="JSON-файл с подробностями")
    sub.add_parser("tennis-rankings")
    sub.add_parser("serp-check")
    sd = sub.add_parser("serp-discover")
    sd.add_argument("--competition", action="append", help="ID турнира каталога; без аргумента — приоритетные")
    sd.add_argument("--name", help="название для поиска в Wikidata (по умолчанию — из API-Sports)")
    ss = sub.add_parser("serp-standings")
    ss.add_argument("--competition", required=True)
    ss.add_argument("--season", help="season_kgmid")
    ss.add_argument("--games", action="store_true", help="также матчи турнира")
    ss.add_argument("--stats", action="store_true", help="также лидеры турнира")
    ss.add_argument("--force", action="store_true", help="игнорировать кеш (квота всё равно проверяется)")
    ss.add_argument("--dry-run", action="store_true")
    sy = sub.add_parser("serp-sync")
    sy.add_argument("--max-requests", type=int, default=None)
    sy.add_argument("--sport", choices=["football", "basketball", "hockey"])
    sy.add_argument("--competition", action="append")
    sy.add_argument("--stats", action="store_true")
    sy.add_argument("--no-search", action="store_true")
    sy.add_argument("--dry-run", action="store_true")
    sub.add_parser("serp-coverage")
    sub.add_parser("serp-review")
    sl = sub.add_parser("serp-link")
    sl.add_argument("--type", required=True, choices=["competition", "team", "match", "season", "player"])
    sl.add_argument("--ref", required=True, help="ID турнира / «спорт:ID команды API-Sports» / ID матча")
    sl.add_argument("--kgmid", required=True)
    sl.add_argument("--name")
    fi = sub.add_parser("flashscore-inspect")
    fi.add_argument("--file", required=True)
    fim = sub.add_parser("flashscore-import")
    fim.add_argument("--file", action="append", required=True, help="HAR-файл (можно несколько --file)")
    fim.add_argument("--competition", help="импортировать списки матчей только этого турнира каталога")
    fim.add_argument("--season", help="сезоны только с этим названием, например 2026/2027")
    fim.add_argument("--dry-run", action="store_true")
    fim.add_argument("--force", action="store_true", help="обработать заново уже импортированные ответы")
    sub.add_parser("flashscore-coverage")
    sub.add_parser("flashscore-review")
    fl = sub.add_parser("flashscore-link")
    fl.add_argument("--type", required=True, choices=["competition", "competition_page", "team", "match", "player"])
    fl.add_argument("--ref", required=True, help="внутренняя ссылка: ID турнира / team:<id> / ID матча / player:<id>")
    fl.add_argument("--provider", default="flashscore", choices=["flashscore", "api-sports"])
    fl.add_argument("--external", required=True, help="внешний ID (для api-sports команд — football:<id>)")
    fl.add_argument("--reject", action="store_true", help="отклонить соответствие")
    fsy = sub.add_parser("flashscore-sync", help="сетевой цикл (только при наличии права на использование данных)")
    fsy.add_argument("--competition", action="append", help="ID турнира каталога (можно несколько)")
    fsy.add_argument("--max-requests", type=int, default=None)
    fsy.add_argument("--no-history", action="store_true")
    sub.add_parser("flashscore-status")
    ft = sub.add_parser("flashscore-fill-tables", help="полный сезон со страниц команд для лиг с неполной таблицей")
    ft.add_argument("--max-leagues", type=int, default=50)
    fbo = sub.add_parser("flashscore-backfill-odds", help="коэффициенты и их итоги у сыгранных матчей (для бэктеста)")
    fbo.add_argument("--since", required=True, help="дата начала, YYYY-MM-DD")
    fbo.add_argument("--until", default=None, help="дата конца (не включая), YYYY-MM-DD")
    fbo.add_argument("--max-requests", type=int, default=3000)
    fbo.add_argument("--reserve", type=int, default=1500, help="запросов суточного лимита оставить штатному циклу")
    bt = sub.add_parser("flashscore-backtest", help="оценка market-v1 на сыгранных матчах (коэффициенты Flashscore)")
    bt.add_argument("--since", required=True)
    bt.add_argument("--until", default=None)
    bt.add_argument("--out", default=None, help="JSON-файл с результатом")
    sub.add_parser("flashscore-fix-halves", help="разовая правка счёта по таймам, сохранённого до 30.11.2026")
    fu = sub.add_parser("flashscore-unblock", help="снять отметку отказа ресурса (после проверки причины)")
    fu.add_argument("--resource", required=True, choices=["page", "graphql"])
    fe = sub.add_parser("flashscore-export")
    fe.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "exports"))
    fe.add_argument("--format", choices=["csv", "parquet"], default="csv")
    fe.add_argument("--as-of", help="признаки команд на момент времени (ISO, UTC) для матчей до этого момента")
    args = parser.parse_args()

    settings = get_settings()
    with SessionLocal() as db:
        if args.command == "seed-catalog":
            print(f"Каталог: {seed_catalog(db)} соревнований")

        elif args.command == "regroup-dates":
            from app.services.gameday import regroup_match_dates

            print(f"Даты матчей пересчитаны по игровому дню: {regroup_match_dates(db, settings.timezone_default)}")

        elif args.command == "seed-demo":
            if settings.env == "prod":
                raise SystemExit("Демо-данные не загружаются при ENV=prod")
            seed_catalog(db)
            today = datetime.now(ZoneInfo(settings.timezone_default)).date()
            print(f"Демо-набор на {today}: {seed_demo(db, today)}")

        elif args.command == "quota":
            for sport in HOSTS:
                if args.live:
                    with _client(sport) as c:
                        c.status()
                        print(f"{sport:11} осталось {c.remaining_today} (по /status)")
                else:
                    left = known_remaining(db, sport)
                    print(f"{sport:11} осталось {left if left is not None else 'неизвестно'} (по журналу за сутки UTC)")
            from app.services.tennis_sync import known_tennis_remaining

            t_left = known_tennis_remaining(db)
            print(f"{'tennis':11} осталось {t_left if t_left is not None else 'неизвестно'} (tennis-api, журнал за сутки UTC)")

        elif args.command == "coverage":
            seed_catalog(db)
            if args.refresh:
                for sport in HOSTS:
                    try:
                        with _client(sport) as c:
                            print(f"{sport:11} обновлено турниров: {refresh_coverage(db, c)}, остаток {c.remaining_today}")
                    except ProviderError as exc:
                        print(f"{sport:11} ошибка: {exc}")
            DOCS.mkdir(exist_ok=True)
            out = DOCS / "coverage.md"
            out.write_text(render_markdown(coverage_rows(db)), encoding="utf-8")
            print(f"Отчёт: {out}")

        elif args.command == "sync":
            seed_catalog(db)
            day = args.date or datetime.now(ZoneInfo("UTC")).date()
            selected = args.sport or [*sorted(HOSTS), *(["tennis"] if settings.tennis_api_key else [])]
            for sport in selected:
                if sport == "tennis":
                    from app.services.tennis_sync import sync_tennis_results, sync_tennis_upcoming

                    try:
                        with _tennis_client() as tc:
                            if args.date and args.date < datetime.now(ZoneInfo("UTC")).date():
                                run = sync_tennis_results(db, tc, day, settings.timezone_default)
                            else:
                                run = sync_tennis_upcoming(db, tc, settings)
                    except ProviderError as exc:
                        print(f"{sport:11} ошибка: {exc}")
                        continue
                    print(
                        f"{sport:11} {run.status:8} получено {run.items_received}, сохранено {run.items_saved}, "
                        f"запросов {run.requests_made}, остаток {run.quota_remaining}"
                        + (f" — {run.error}" if run.error else "")
                    )
                    continue
                try:
                    with _client(sport) as c:
                        run = sync_games_by_date(db, c, day)
                except ProviderError as exc:
                    print(f"{sport:11} ошибка: {exc}")
                    continue
                print(
                    f"{sport:11} {run.status:8} получено {run.items_received}, сохранено {run.items_saved}, "
                    f"запросов {run.requests_made}, остаток {run.quota_remaining}"
                    + (f" — {run.error}" if run.error else "")
                )


        elif args.command in ("build", "recheck", "settle"):
            from app.services.express import build_expresses
            from app.services.lifecycle import notify_built, run_rechecks, settle
            from app.worker import fetch_candidate_odds, make_clients

            clients = make_clients(settings)
            now = datetime.now(ZoneInfo("UTC"))
            try:
                if args.command == "build":
                    local_date = args.date or game_day_iso(now, settings.timezone_default)
                    fetched = fetch_candidate_odds(clients, settings, local_date, now)
                    from app.services.match_refresh import prefetch_missing_books, refresh_for_build

                    stats: dict = {}
                    reports = build_expresses(db, settings, local_date, now, replace=getattr(args, "replace", False) or bool(getattr(args, "only", None)),
                                              only=getattr(args, "only", None), fresh=getattr(args, "fresh", False),
                                              refresh=refresh_for_build(db, settings, now),
                                              prefetch=prefetch_missing_books(db, settings, now), stats=stats)
                    notify_built(db, settings, reports)
                    from app.ai.explainer import explain_pending

                    explain_pending(db, settings)
                    print(f"Коэффициенты получены для {fetched} матчей; экспрессов собрано: {len(reports)}")
                    print(f"  матчей {stats.get('matches', 0)}, кандидатов {stats.get('candidates', 0)}; не хватало конторы "
                          f"{stats.get('shortOfBooks', 0)}, дозапрошено {stats.get('prefetched', 0)}, "
                          f"осталось без конторы {stats.get('stillShort', 0)}")
                    for r in reports:
                        p = r.versions[-1].payload
                        print(f"  {r.title} · кэф {p['totalOdds']:.2f} · {p['status']}")
                        for leg in p["legs"]:
                            print(f"    {leg['startTimeIso']} {leg['participantA']} — {leg['participantB']}: "
                                  f"{leg['outcomeText']} @ {leg['odds']:.2f} (рынок ~{leg['market']['probabilityPct']}%, "
                                  f"букмекеров {leg['market']['bookmakers']})")
                    if not reports:
                        print("  Подходящих событий нет — экспресс не формируется.")
                elif args.command == "recheck":
                    print(f"Проверено событий: {run_rechecks(db, clients, settings, now)}")
                else:
                    print(f"Обновлено записей истории: {settle(db, settings)}")
            finally:
                for c in clients.values():
                    c.close()


        elif args.command == "explain":
            from app.ai.explainer import explain_pending

            print(f"Объяснено версий: {explain_pending(db, settings)}")
            _print_ai_log(db)

        elif args.command == "ai-check":
            from app.ai.explainer import make_client

            if not settings.ai_key:
                raise SystemExit(f"Ключ {settings.ai_name} не задан в backend/.env (OPENAI_API_KEY или OPENROUTER_API_KEY)")
            client = make_client(settings)
            ids = sorted(m.id for m in client.models.list())
            print(f"Ключ принят. Доступно моделей: {len(ids)}")
            print(f"Модель из настроек {settings.ai_model}: {'доступна' if settings.ai_model in ids else 'НЕ найдена'}")
            print("Похожие:", ", ".join(i for i in ids if i.startswith(("gpt-5", "gpt-4.1", "o4", "o3", "openai/", "deepseek/")))[:600])


        elif args.command == "backfill":
            from datetime import timedelta

            today = datetime.now(ZoneInfo("UTC")).date()
            days = [today - timedelta(days=d) for d in range(args.days, 0, -1)] + [today + timedelta(days=d) for d in range(1, args.ahead + 1)]
            for sport in args.sport or sorted(HOSTS):
                saved = 0
                with _client(sport) as c:
                    for day in days:
                        run = sync_games_by_date(db, c, day, settings.timezone_default)
                        saved += run.items_saved
                        if run.status in ("skipped", "error"):
                            print(f"{sport:11} остановлено на {day}: {run.error}")
                            break
                    print(f"{sport:11} сохранено матчей {saved}, остаток квоты {c.remaining_today}")

        elif args.command == "enrich":
            from app.providers.open_meteo import OpenMeteoClient
            from app.services.match_context import enrich_upcoming
            from app.services.tennis_sync import enrich_tennis_upcoming
            from app.worker import make_clients, make_tennis_client

            clients = make_clients(settings)
            tc = make_tennis_client(settings)
            try:
                with OpenMeteoClient() as geo:
                    count = enrich_upcoming(db, clients, geo)
                    t_count = enrich_tennis_upcoming(db, tc, settings)
                print(f"Обновлено карточек: {count} (API-Sports) + {t_count} (теннис)")
            finally:
                for c in clients.values():
                    c.close()
                if tc is not None:
                    tc.close()

        elif args.command == "tennis-rankings":
            from app.services.tennis_sync import sync_tennis_rankings

            with _tennis_client() as tc:
                print(f"Обновлено записей рейтинга: {sync_tennis_rankings(db, tc, settings, force=True)}")


        elif args.command == "model-filter-eval":
            import json as _json

            from app.services.model_eval import filter_report

            print(_json.dumps(filter_report(db, date.fromisoformat(args.since)), ensure_ascii=False, indent=1))

        elif args.command == "model-eval":
            import json as _json

            from app.services.model_eval import evaluate

            res = evaluate(db, date.fromisoformat(args.since), args.variant)
            for name, v in res.get("sports", {}).items():
                print(name, _json.dumps({k: v[k] for k in ("train", "test", "logloss", "marketV1") if k in v}, ensure_ascii=False))
            if args.out:
                Path(args.out).write_text(_json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

        elif args.command == "model-lab":
            import json as _json

            from app.services.model_lab import run as lab_run

            res = lab_run(db, date.fromisoformat(args.since), date.fromisoformat(args.train_end),
                          date.fromisoformat(args.test_start), date.fromisoformat(args.until) if args.until else None)
            for name, v in res["sports"].items():
                if "same" not in v:
                    print(name, v["rows"], v.get("note", ""))
                    continue
                print(name, _json.dumps({k: {"logloss": m["logloss"], "vsMarket": m.get("vsMarket")}
                                         for k, m in v["same"]["metrics"].items()}, ensure_ascii=False))
            if args.out:
                Path(args.out).write_text(_json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

        elif args.command == "experts-sync":
            from app.services.expert_ai import run_cycle

            for k, v in run_cycle(db, settings).items():
                print(f"{k}: {v}")

        elif args.command == "telegram-login":
            from app.providers.telegram import login

            if not settings.telegram_api_id or not settings.telegram_api_hash:
                raise SystemExit("Сначала впишите TELEGRAM_API_ID и TELEGRAM_API_HASH в backend/.env")
            name = login(settings.telegram_api_id, settings.telegram_api_hash, settings.telegram_session_file)
            print(f"Вход выполнен: {name}. Файл сессии: {settings.telegram_session_file}")

        elif args.command == "telegram-check":
            from app.providers.telegram import TelegramAuthError, check, parse_refs

            try:
                result = check(settings.telegram_api_id, settings.telegram_api_hash,
                               settings.telegram_session_file, parse_refs(settings.telegram_channels))
            except TelegramAuthError as exc:
                raise SystemExit(str(exc)) from None
            for ref, status in result.items():
                print(f"{ref}: {status}")

        elif args.command == "telegram-sync":
            from app.services import experts, telegram_experts

            for k, v in telegram_experts.run(db, settings).items():
                print(f"{k}: {v}")
            experts.settle(db)
            print("cards:", experts.refresh_cards(db))

        elif args.command == "experts-stats":
            from datetime import datetime as _dt, timezone as _tz

            from app.services.experts import stats

            res = stats(db, _dt.fromisoformat(args.since).replace(tzinfo=_tz.utc), args.min_tips)

            def _fmt(v: dict) -> str:
                hit = "—" if v["hitPct"] is None else f"{v['hitPct']:.0f}%"
                roi = "—" if v["roiPct"] is None else f"{v['roiPct']:+.1f}%"
                return f"{v['tips']} прогнозов, прошло {hit}, средний кэф {v['avgOdds'] or '—'}, итог на ставку {roi}"

            print(f"Всего с {res['since']}: {_fmt(res['total'])}")
            for site, v in res["sites"].items():
                print(f"  {site}: {_fmt(v)}")
            print("Авторы:")
            for v in res["authors"][:30]:
                print(f"  {v['site']} · {v['author']}: {_fmt(v)}")

        elif args.command == "precheck-audit":
            import json as _json

            from app.services.precheck_audit import run_audit

            res = run_audit(db)
            print(f"Проверок: {res['total']}")
            for v in res["summary"].values():
                rate = "—" if v["rate"] is None else f"{v['rate'] * 100:.0f}%"
                exp = "—" if v["expected"] is None else f"{v['expected'] * 100:.0f}%"
                move = "—" if v["avgMove"] is None else f"{v['avgMove'] * 100:+.1f}%"
                print(f"  {v['label']}: {v['checks']} проверок, рассчитано {v['settled']}, прошло {rate} "
                      f"(рынок {exp}); сдвиг кэфа до начала {move} (упал {v['shortened']}, вырос {v['drifted']})")
            if args.out:
                Path(args.out).write_text(_json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

        elif args.command.startswith("serp-"):
            _serp(db, settings, args)

        elif args.command.startswith("flashscore-"):
            _flashscore(db, args)


def _serp_client(settings):  # noqa: ANN001, ANN202
    from app.providers.serpapi import SerpApiClient

    if not settings.serpapi_key:
        raise SystemExit("SERPAPI_KEY не задан в backend/.env")
    return SerpApiClient(settings.serpapi_key)


def _serp(db, settings, args) -> None:  # noqa: ANN001
    from app.models import Competition
    from app.providers.wikidata import WikidataClient
    from app.services import google_sports_sync as gs

    if args.command == "serp-check":
        with _serp_client(settings) as c:
            info = gs.refresh_account(db, c, force=True) or {}
        b = gs.budget(db, settings)
        print(f"Ключ принят. План: {info.get('plan_name')}, осталось {info.get('plan_searches_left')} из {info.get('searches_per_month')}, "
              f"обновление {info.get('plan_renewal_date')}")
        print(f"Учёт SPORTIQ: сегодня {b.today_used}/{settings.serpapi_daily_limit}, месяц {b.month_used}/"
              f"{settings.serpapi_monthly_limit} (резерв {settings.serpapi_monthly_reserve}). Можно запрашивать: "
              f"{'да' if b.allowed else 'нет — ' + b.reason}. SERPAPI_ENABLED={settings.serpapi_enabled}")

    elif args.command == "serp-discover":
        ids = args.competition or [c.id for _, c in gs.priority_competitions(db)]
        with WikidataClient() as w:
            for cid in ids:
                comp = db.get(Competition, cid)
                if comp is None:
                    print(f"{cid}: нет в каталоге"); continue
                link = gs.discover_competition(db, comp, w, args.name)
                cands = ", ".join(f"{c['label']}={c['kgmid']}" for c in link.evidence.get("candidates", [])[:3])
                print(f"{cid}: {link.external_id or '—'} [{link.status}] запрос «{link.evidence.get('query')}»; кандидаты: {cands}")

    elif args.command == "serp-standings":
        comp = db.get(Competition, args.competition)
        if comp is None:
            raise SystemExit("нет такого турнира в каталоге")
        if not gs.competition_kgmid(db, comp):
            with WikidataClient() as w:
                link = gs.discover_competition(db, comp, w)
            print(f"kgmid: {link.external_id} [{link.status}]")
        client = None if args.dry_run else _serp_client(settings)
        try:
            if client is not None:
                gs.refresh_account(db, client)
            snap, got = gs.refresh_standings(db, client, comp, settings, force=args.force, dry_run=args.dry_run, season_kgmid=args.season)
            print(f"Таблица: {got.origin}" + (f" — {got.reason}" if got.reason else ""))
            if snap:
                for g in snap.groups:
                    print(f"  {g['name'] or 'Таблица'} (сезон {snap.season_name}):")
                    for r in g["rows"][:30]:
                        print(f"   {r['position']!s:>2}. {r['participant']!s:<24} И{r['played']} В{r['wins']} Н{r['draws'] if r['draws'] is not None else '-'} "
                              f"П{r['losses']} {r['goalsFor']}:{r['goalsAgainst']} О{r['points']}")
            if args.games:
                n, got = gs.refresh_games(db, client, comp, settings, force=args.force, dry_run=args.dry_run)
                print(f"Матчи: {got.origin}, {n}" + (f" — {got.reason}" if got.reason else ""))
            if args.stats:
                st, got = gs.refresh_stats(db, client, comp, settings, force=args.force, dry_run=args.dry_run)
                print(f"Лидеры: {got.origin}" + (f" — {got.reason}" if got.reason else "") + (f": {[g['category'] for g in st.data]}" if st else ""))
        finally:
            if client is not None:
                client.close()

    elif args.command == "serp-sync":
        client = None if args.dry_run else _serp_client(settings)
        try:
            report = gs.run_sync(db, settings, client, max_requests=args.max_requests, dry_run=args.dry_run,
                                 competition_ids=args.competition, sport=args.sport, include_stats=args.stats,
                                 search_fallback=not args.no_search)
        finally:
            if client is not None:
                client.close()
        print(chr(10).join(report.lines) or "Нечего обновлять")
        print(f"Платных запросов в прогоне: {report.requests}")

    elif args.command == "serp-review":
        from sqlalchemy import select

        from app.models import ExternalEntityLink

        rows = db.scalars(select(ExternalEntityLink).where(ExternalEntityLink.status.in_(("ambiguous", "error")))
                          .order_by(ExternalEntityLink.entity_type, ExternalEntityLink.sport)).all()
        print(f"На ручную проверку: {len(rows)}")
        for r in rows:
            comp = r.evidence.get("competition") or (r.internal_ref if r.entity_type == "competition" else "")
            ours = gs.our_teams(db, comp) if r.entity_type == "team" and comp else {}
            hint = ", ".join(f"{r.sport}:{tid}={name}" for tid, name in sorted(ours.items(), key=lambda x: x[1]))[:300]
            print(f"- {r.entity_type} {r.name} kgmid={r.external_id} ({comp}) правило={r.evidence.get('rule')}"
                  + (f"\n    наши команды: {hint}" if hint else ""))

    elif args.command == "serp-link":
        from sqlalchemy import select

        from app.models import ExternalEntityLink

        if args.type == "team":
            stale = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.entity_type == "team",
                                                              ExternalEntityLink.internal_ref.like("%:unmatched:" + args.kgmid)))
            if stale is not None:
                db.delete(stale)
        row = gs._link(db, args.type, args.ref, args.kgmid, args.name, None, "confirmed", {"rule": "manual"})
        db.commit()
        print(f"Подтверждено вручную: {row.entity_type} {row.internal_ref} → {row.external_id}")

    elif args.command == "serp-coverage":
        out = DOCS / "coverage-google.md"
        DOCS.mkdir(exist_ok=True)
        out.write_text(gs.render_coverage(db, settings), encoding="utf-8")
        print(f"Отчёт: {out}")


def _flashscore(db, args) -> None:  # noqa: ANN001, C901
    import json

    from app.services import entity_matching as em
    from app.services import flashscore_sync as fs

    if args.command == "flashscore-inspect":
        for cat, info in fs.inspect_har(args.file).items():
            refs = ", ".join(info["refs"][:5])
            print(f"{cat:22} ответов {info['count']:3}  {info['bytes']:>9} байт  {refs}")

    elif args.command == "flashscore-import":
        for f in args.file:
            report = fs.import_har(db, f, dry_run=args.dry_run, force=args.force, competition=args.competition,
                                   season=args.season)
            print(f"{Path(f).name}: ответов {report['documents']}, обработано {report['processed']}, "
                  f"без изменений {report['unchanged']}, пропущено {report['ignored']}")
            print("  " + json.dumps(report["counts"], ensure_ascii=False))
            print(f"  связи с матчами SPORTIQ: {report['links']}; карточек обновлено: {report.get('cardsUpdated', 0)}"
                  + (" (dry-run: изменения отменены)" if args.dry_run else ""))
            for e in report["errors"]:
                print("  ! " + e)

    elif args.command == "flashscore-coverage":
        out = DOCS / "coverage-flashscore.md"
        DOCS.mkdir(exist_ok=True)
        out.write_text(fs.render_coverage(db), encoding="utf-8")
        print(f"Отчёт: {out}")

    elif args.command == "flashscore-review":
        rows = em.review_queue(db)
        if not rows:
            print("Неоднозначных соответствий нет.")
        for r in rows:
            print(f"[{r.status}] {r.provider} {r.entity_type} {r.internal_ref} → {r.external_id} «{r.name or ''}» "
                  f"{json.dumps(r.evidence, ensure_ascii=False)[:300]}")

    elif args.command == "flashscore-link":
        row = em.set_link(db, args.provider, args.type, args.ref, args.external, "rejected" if args.reject else "manual",
                          evidence={"rule": "manual"})
        if args.reject:
            row.status = "rejected"
        db.commit()
        print(f"{row.status}: {row.provider} {row.entity_type} {row.internal_ref} → {row.external_id}")
        if not args.reject:
            fs.link_fixtures(db)
            print(f"Карточек обновлено: {fs.refresh_cards(db)}")
            db.commit()

    elif args.command == "flashscore-sync":
        from app.config import get_settings as _gs
        from app.providers.flashscore.client import FlashscoreAccessNotPermitted
        from app.services.flashscore_network import run_cycle

        try:
            rep = run_cycle(db, _gs(), competition_ids=args.competition, history=not args.no_history,
                            max_requests=args.max_requests)
        except FlashscoreAccessNotPermitted as exc:
            raise SystemExit(str(exc)) from None
        print(f"Запросов: {rep.requests}; {json.dumps(rep.counts, ensure_ascii=False)}")
        for line in rep.lines[-15:]:
            print("  " + line)
        for b in rep.blocked:
            print("  ! отказ: " + b)

    elif args.command == "flashscore-backfill-odds":
        from app.config import get_settings as _gs
        from app.services.flashscore_network import backfill_history_odds

        def _d(v: str | None) -> datetime | None:
            return datetime.fromisoformat(v).replace(tzinfo=timezone.utc) if v else None

        run = backfill_history_odds(db, _gs(), _d(args.since), until=_d(args.until), max_requests=args.max_requests,
                                    reserve=args.reserve)
        print(f"{run.status}: запросов {run.requests_made}; {json.dumps(run.details, ensure_ascii=False)} {run.error or ''}")

    elif args.command == "flashscore-backtest":
        from app.services.backtest import run_backtest

        res = run_backtest(db, datetime.fromisoformat(args.since).date(),
                           datetime.fromisoformat(args.until).date() if args.until else None)
        print(json.dumps(res["summary"], ensure_ascii=False, indent=1))
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    elif args.command == "flashscore-fill-tables":
        from app.config import get_settings as _gs
        from app.services.flashscore_network import fill_tables_step

        for row in fill_tables_step(db, _gs(), max_leagues=args.max_leagues):
            print(json.dumps(row, ensure_ascii=False))

    elif args.command == "flashscore-status":
        from app.config import get_settings as _gs
        from app.services.flashscore_network import blocked_resources, page_link, requests_today

        s = _gs()
        print(f"Футбол: провайдер {s.football_provider}; API-Sports для футбола: {'вкл' if s.api_sports_enabled_for('football') else 'выкл'}; "
              f"SerpApi для футбола: {'вкл' if s.serpapi_enabled_for('football') else 'выкл'}")
        print(f"Сетевой сбор Flashscore: {'разрешён' if s.flashscore_network_allowed else 'ВЫКЛЮЧЕН (нет FLASHSCORE_NETWORK_ENABLED/FLASHSCORE_USAGE_PERMISSION)'}; "
              f"запросов сегодня {requests_today(db)}/{s.flashscore_daily_request_limit}; заблокированы: {sorted(blocked_resources(db)) or 'нет'}")
        from app.models import Competition
        for comp in db.query(Competition).filter(Competition.sport == "football").order_by(Competition.id):
            link = page_link(db, comp.id)
            print(f"  {comp.id:28} {(link.external_id if link else '—'):45} {link.status if link else ''}")

    elif args.command == "flashscore-fix-halves":
        print(fs.fix_half_scores(db))

    elif args.command == "flashscore-unblock":
        from app.models import SyncRun
        for run in db.query(SyncRun).filter(SyncRun.kind == "flashscore_blocked"):
            if (run.params or {}).get("resource") == args.resource:
                run.details = {**(run.details or {}), "cleared": True}
        db.commit()
        print(f"Отметка отказа для «{args.resource}» снята")

    elif args.command == "flashscore-export":
        from datetime import datetime as dt

        from app.services.football_export import export_all

        as_of = dt.fromisoformat(args.as_of) if args.as_of else None
        for name, path, n in export_all(db, Path(args.out), fmt=args.format, as_of=as_of):
            print(f"{name:20} {n:7} строк → {path}")


def _print_ai_log(db) -> None:  # noqa: ANN001
    from sqlalchemy import select

    from app.models import AiExplanation

    for row in db.scalars(select(AiExplanation).order_by(AiExplanation.id.desc()).limit(6)):
        print(f"  v{row.report_version_id} {row.status:8} {row.model} токены {row.input_tokens}/{row.output_tokens} "
              + ("; ".join(row.problems)[:200] if row.problems else ""))


if __name__ == "__main__":
    main()
