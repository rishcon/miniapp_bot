import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# Окружение задаётся до импорта приложения: engine создаётся при импорте app.db
_TMP = Path(tempfile.mkdtemp(prefix="sportiq-test-"))
os.environ.update(
    {
        "ENV": "dev",
        "DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
        "BOT_TOKEN": "123456:TEST-TOKEN",
        "ALLOWED_TELEGRAM_IDS": "111,222",
        "SESSION_SECRET": "x" * 40,
        "DEV_AUTH_USER_ID": "",
        # тесты не зависят от локального backend/.env разработчика
        "PUBLIC_ACCESS": "false",
        "FLASHSCORE_NETWORK_ENABLED": "false",
        "FLASHSCORE_USAGE_PERMISSION": "",
        "FOOTBALL_API_SPORTS_ENABLED": "false",
        "FOOTBALL_SERPAPI_ENABLED": "false",
        # никаких реальных платных вызовов из тестов: ключи из backend/.env не используются
        "OPENAI_API_KEY": "",
        "OPENROUTER_API_KEY": "",
        "AI_PROVIDER": "openai",
        "SERPAPI_KEY": "",
        "THE_ODDS_API": "",
        "TENNIS_API_KEY": "",
        "API_SPORTS_KEY": "",
        "MEDIA_DIR": (_TMP / "media").as_posix(),
        "OLIMPBET_ENABLED": "false",
        "WINLINE_ENABLED": "false",
        "EXPERTS_ENABLED": "false",
        "YOUTUBE_ENABLED": "false",
        "TELEGRAM_ENABLED": "false",
        "TELEGRAM_API_ID": "",
        "TELEGRAM_API_HASH": "",
        "MODEL_HISTORY_SINCE": "",
        # правила отбора в тестах закреплены (тестовые кэфы под них): смена формата экспресса бота их не трогает
        "EXPRESS_LEG_MIN_ODDS": "1.40",
        "EXPRESS_LEG_MAX_ODDS": "2.10",
        "EXPRESS_MIN_TOTAL_ODDS": "2.5",
        "EXPRESS_BUILD_MIN_TOTAL_ODDS": "2.6",
        "EXPRESS_FALLBACK_MIN_TOTAL_ODDS": "0",  # запасной порог проверяется отдельно (test_express_format)
        "EXPRESS_LEG_COUNTS": "2,3",
        "EXPRESS_SKIP_WEAK_SEGMENTS": "false",
        "EXPRESS_STATS_FILTER": "false",
        "EXPRESS_SLOT_MIN_TOTALS": "",  # пороги по номеру экспресса проверяются отдельно (test_express_format)
        "EXPRESS_BLOCK_STALE_QUOTES": "false",  # возраст цены проверяется отдельно (test_express_format)
        "EXPRESS_FOOTBALL_RECAL_SLOPE": "0",  # поправка футбола проверяется отдельно (test_express_format)
        "EXPRESS_MAX_PER_DAY": "2",  # с 21.12.2026 у бота один экспресс; тесты собраны под два
        "EXPRESS_DEPRIORITIZED_SPORTS": "",  # «футбол в последнюю очередь» проверяется отдельно (test_express_format)
        "EXPRESS_EXPERTS_ENABLED": "false",  # учёт мнений экспертов проверяется отдельно (test_express_experts)
        "ODDS_ALLOWED_BOOKMAKERS": "*",  # тестовые данные — с разными конторами  # никаких сетевых запросов к Olimpbet из тестов
    }
)

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api.deps import auth_rate_limit  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.security import sign_init_data  # noqa: E402
from app.services.seed import seed_demo  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
TODAY = datetime.now(ZoneInfo("Asia/Almaty")).date()


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["database_url"] = os.environ["DATABASE_URL"]
    command.upgrade(cfg, "head")  # миграции на чистой БД
    with SessionLocal() as db:
        from app.services.seed import seed_catalog

        seed_catalog(db)
        seed_demo(db, TODAY)


@pytest.fixture(autouse=True)
def _reset_rate_limit() -> None:
    auth_rate_limit.reset()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def make_init_data(user_id: int, auth_date: int | None = None, token: str | None = None) -> str:
    fields = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAH-test",
        "user": json.dumps({"id": user_id, "first_name": "Test", "username": "tester"}, separators=(",", ":")),
    }
    return sign_init_data(fields, token or get_settings().bot_token)


@pytest.fixture()
def auth_headers(client: TestClient) -> dict[str, str]:
    res = client.post("/api/v1/auth/telegram", json={"initData": make_init_data(111)})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}
