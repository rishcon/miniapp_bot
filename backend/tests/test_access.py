"""Доступ из приложения: администратор (.env) выдаёт и снимает доступ, посторонний запрашивает его через бота."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import get_settings
from app.db import SessionLocal
from app.models import AccessGrant
from app.services import access
from tests.conftest import make_init_data

GUEST = 333


def _clean() -> None:
    with SessionLocal() as db:
        db.execute(delete(AccessGrant))
        db.commit()


def _login(client: TestClient, telegram_id: int) -> int | dict[str, str]:
    res = client.post("/api/v1/auth/telegram", json={"initData": make_init_data(telegram_id)})
    return res.status_code if res.status_code != 200 else {"Authorization": f"Bearer {res.json()['token']}"}


def test_admin_grants_and_revokes_access(client: TestClient, auth_headers: dict[str, str]) -> None:
    _clean()
    assert _login(client, GUEST) == 403  # пока доступа нет

    res = client.post("/api/v1/access", json={"telegramId": GUEST, "name": "Гость"}, headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert [m["telegramId"] for m in body["members"]] == [GUEST] and body["members"][0]["name"] == "Гость"
    assert [a["telegramId"] for a in body["admins"]] == get_settings().allowed_telegram_ids

    guest = _login(client, GUEST)
    assert isinstance(guest, dict)
    assert client.get("/api/v1/catalog", headers=guest).status_code == 200
    assert client.get("/api/v1/access", headers=guest).status_code == 403  # управлять доступом может только администратор

    assert client.delete(f"/api/v1/access/{GUEST}", headers=auth_headers).status_code == 200
    assert client.get("/api/v1/catalog", headers=guest).status_code == 403  # снятие действует сразу, без выхода
    _clean()


def test_admin_cannot_be_removed_from_the_app(client: TestClient, auth_headers: dict[str, str]) -> None:
    admin = get_settings().allowed_telegram_ids[0]
    assert client.delete(f"/api/v1/access/{admin}", headers=auth_headers).status_code == 422
    assert client.post("/api/v1/access", json={"telegramId": admin}, headers=auth_headers).status_code == 422
    assert client.post("/api/v1/access", json={"telegramId": -5}, headers=auth_headers).status_code == 422


def test_bot_request_flow() -> None:
    _clean()
    settings = get_settings()
    with SessionLocal() as db:
        assert access.request(db, settings, GUEST, "Гость", "guest") is True  # администраторам — запрос
        assert access.request(db, settings, GUEST, "Гость", "guest") is False  # повторный /start не спамит
        assert not access.has_access(db, settings, GUEST)
        listing = access.listing(db, settings)
        assert [r["telegramId"] for r in listing["requests"]] == [GUEST] and listing["members"] == []

        access.deny(db, GUEST, settings.allowed_telegram_ids[0])
        assert access.request(db, settings, GUEST, "Гость", "guest") is False  # отклонённый не просит снова
        assert access.listing(db, settings)["requests"] == []

        access.grant(db, settings, GUEST, settings.allowed_telegram_ids[0])
        assert access.has_access(db, settings, GUEST) and GUEST in access.allowed_ids(db, settings)
        assert access.request(db, settings, GUEST, None, None) is False
    _clean()


def test_login_works_while_database_is_locked(client: TestClient) -> None:
    """Фоновая запись держит базу — вход всё равно проходит и не ждёт её освобождения."""
    import time

    from app.db import engine

    admin = get_settings().allowed_telegram_ids[0]
    assert isinstance(_login(client, admin), dict)  # пользователь уже есть
    # ожидание блокировки — в фоне после ответа; здесь оно сокращено, чтобы тест не длился 30 с
    from sqlalchemy import event

    def fast(conn, *_):  # noqa: ANN001, ANN202
        conn.execute("PRAGMA busy_timeout=200")

    event.listen(engine, "checkout", fast)
    lock = engine.raw_connection()
    try:
        lock.driver_connection.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        assert isinstance(_login(client, admin), dict)
        assert time.monotonic() - started < 5
    finally:
        lock.driver_connection.rollback()
        lock.close()
        event.remove(engine, "checkout", fast)
        engine.dispose()
