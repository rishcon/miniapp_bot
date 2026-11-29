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
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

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

    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed-catalog")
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
    sub.add_parser("recheck")
    sub.add_parser("settle")
    sub.add_parser("explain")
    sub.add_parser("ai-check")
    backfill = sub.add_parser("backfill")
    backfill.add_argument("--days", type=int, default=1)
    backfill.add_argument("--ahead", type=int, default=1)
    backfill.add_argument("--sport", choices=sorted(HOSTS), action="append")
    sub.add_parser("enrich")
    sub.add_parser("tennis-rankings")
    args = parser.parse_args()

    settings = get_settings()
    with SessionLocal() as db:
        if args.command == "seed-catalog":
            print(f"Каталог: {seed_catalog(db)} соревнований")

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
                    local_date = args.date or now.astimezone(ZoneInfo(settings.timezone_default)).date().isoformat()
                    fetched = fetch_candidate_odds(clients, settings, local_date, now)
                    reports = build_expresses(db, settings, local_date, now)
                    notify_built(db, settings, reports)
                    from app.ai.explainer import explain_pending

                    explain_pending(db, settings)
                    print(f"Коэффициенты получены для {fetched} матчей; экспрессов собрано: {len(reports)}")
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

            if not settings.openai_api_key:
                raise SystemExit("OPENAI_API_KEY не задан в backend/.env")
            client = make_client(settings)
            ids = sorted(m.id for m in client.models.list())
            print(f"Ключ принят. Доступно моделей: {len(ids)}")
            print(f"Модель из настроек {settings.openai_model}: {'доступна' if settings.openai_model in ids else 'НЕ найдена'}")
            print("Похожие:", ", ".join(i for i in ids if i.startswith(("gpt-5", "gpt-4.1", "o4", "o3")))[:600])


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


def _print_ai_log(db) -> None:  # noqa: ANN001
    from sqlalchemy import select

    from app.models import AiExplanation

    for row in db.scalars(select(AiExplanation).order_by(AiExplanation.id.desc()).limit(6)):
        print(f"  v{row.report_version_id} {row.status:8} {row.model} токены {row.input_tokens}/{row.output_tokens} "
              + ("; ".join(row.problems)[:200] if row.problems else ""))


if __name__ == "__main__":
    main()
