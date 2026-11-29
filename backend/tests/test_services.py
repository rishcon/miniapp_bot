from collections import Counter

import pytest

from app.config import Settings
from app.db import SessionLocal
from app.services.catalog_data import CATALOG
from app.services.history import summarize
from app.services.notifications import MAX_ATTEMPTS, enqueue, mark_failed, pending
from app.services.seed import shift_dates


def test_catalog_ids_unique_and_valid() -> None:
    ids = [row[0] for row in CATALOG]
    assert not [i for i, n in Counter(ids).items() if n > 1]
    for cid, sport, _name, _country, _code, gender, *_ in CATALOG:
        assert sport in {"football", "hockey", "volleyball", "basketball", "tennis"}
        assert gender in {"men", "women"}
        if sport in {"football", "hockey"}:
            assert gender == "men", cid  # футбол и хоккей — только мужчины
    assert not any("товарищ" in row[2].lower() for row in CATALOG)


def test_unconfirmed_catalog_items_disabled() -> None:
    disabled = {row[0] for row in CATALOG if not row[7]}
    assert {"vb-world-league-men", "tn-challenger", "fb-qualifiers"} <= disabled
    for row in CATALOG:
        if not row[7]:
            assert row[8], f"{row[0]}: у выключенного турнира должна быть причина"


def test_shift_dates() -> None:
    data = {"date": "2026-11-29", "t": "2026-11-29T13:00:00.000Z", "name": "2026", "n": [{"d": "2026-11-30"}]}
    out = shift_dates(data, 2)
    assert out == {"date": "2026-12-01", "t": "2026-12-01T13:00:00.000Z", "name": "2026", "n": [{"d": "2026-12-02"}]}


def test_summary_excludes_refunds_and_handles_empty() -> None:
    s = summarize({"won": 3, "lost": 1, "refund": 2, "cancelled": 1, "pending": 4})
    assert s["sampleSize"] == 4 and s["successPct"] == 75.0
    assert s["completed"] == 6 and s["total"] == 11
    assert summarize({})["successPct"] is None


def test_notification_enqueue_is_idempotent() -> None:
    with SessionLocal() as db:
        assert enqueue(db, key="recheck:exp-1:v2:111", telegram_id=111, text="Повторная проверка") is True
        assert enqueue(db, key="recheck:exp-1:v2:111", telegram_id=111, text="Повторная проверка") is False
        item = next(n for n in pending(db) if n.idempotency_key == "recheck:exp-1:v2:111")
        for _ in range(MAX_ATTEMPTS):
            mark_failed(db, item.id, "network")
        assert all(n.id != item.id for n in pending(db))


def test_runtime_validation_blocks_unsafe_prod() -> None:
    with pytest.raises(RuntimeError, match="BOT_TOKEN"):
        Settings(env="prod", bot_token="", session_secret="").validate_for_runtime()
    with pytest.raises(RuntimeError, match="ALLOWED"):
        Settings(env="prod", bot_token="t", session_secret="s" * 40, allowed_telegram_ids=[]).validate_for_runtime()
    Settings(env="prod", bot_token="t", session_secret="s" * 40, allowed_telegram_ids=[1]).validate_for_runtime()
