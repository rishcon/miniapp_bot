"""Служебные команды.

  python -m app.cli seed-catalog   # каталог соревнований (раздел 4 ТЗ)
  python -m app.cli seed-demo      # демо-набор, даты сдвигаются к сегодня
"""

from __future__ import annotations

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.db import SessionLocal
from app.services.seed import seed_catalog, seed_demo


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed-catalog")
    sub.add_parser("seed-demo")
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


if __name__ == "__main__":
    main()
