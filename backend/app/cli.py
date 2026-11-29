"""Служебные команды.

  python -m app.cli seed-catalog            # каталог соревнований (раздел 4 ТЗ)
  python -m app.cli seed-demo               # демо-набор, даты сдвигаются к сегодня
  python -m app.cli quota                   # остаток запросов (по журналу; --live тратит 1 запрос)
  python -m app.cli coverage [--refresh]    # матрица покрытия → docs/coverage.md
  python -m app.cli sync [--date D] [--sport S]   # расписание и счёт за дату UTC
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
    sync.add_argument("--sport", choices=sorted(HOSTS), action="append")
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
            for sport in args.sport or sorted(HOSTS):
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


if __name__ == "__main__":
    main()
