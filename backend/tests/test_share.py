"""«Поделиться» экспрессом: картинка, публичная ссылка по подписи, окно Telegram «выберите чат», чат с ботом."""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from app.api.deps import session_secret
from app.config import get_settings
from app.services import share_card


def test_card_is_png_for_signed_in_user(client: TestClient, auth_headers: dict[str, str]) -> None:
    assert client.get("/api/v1/expresses/exp-1/card.png").status_code == 401  # без входа — нет
    res = client.get("/api/v1/expresses/exp-1/card.png", headers=auth_headers)
    assert res.status_code == 200 and res.headers["content-type"] == "image/png"
    img = Image.open(io.BytesIO(res.content))
    assert img.width == 1080 and img.height > 600


def test_public_card_only_with_valid_signature(client: TestClient) -> None:
    sig = share_card.share_sig("exp-1", session_secret(get_settings()))
    ok = client.get(f"/api/v1/share/exp-1/{sig}.jpg")
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg"  # Telegram берёт фото только в JPEG
    assert client.get("/api/v1/share/exp-1/0000deadbeef0000deadbeef.jpg").status_code == 404
    assert client.get(f"/api/v1/share/exp-2/{sig}.jpg").status_code == 404  # подпись одного экспресса не открывает другой
    assert client.get(f"/api/v1/share/exp-1/{sig}.gif").status_code == 404


def test_share_prepares_telegram_message_and_sends_to_bot_chat(client: TestClient, auth_headers: dict[str, str],
                                                               monkeypatch) -> None:  # noqa: ANN001
    calls: list[tuple[str, dict]] = []

    def fake_bot(token, method, **kw):  # noqa: ANN001, ANN202
        calls.append((method, kw))
        return {"id": "prep-1"} if method == "savePreparedInlineMessage" else {}

    monkeypatch.setattr(share_card, "_bot", fake_bot)
    share_card._bot_username.clear()
    res = client.post("/api/v1/expresses/exp-1/share?target=telegram", headers=auth_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["preparedMessageId"] == "prep-1" and ".jpg?v=" in body["photoUrl"] and "/api/v1/share/exp-1/" in body["photoUrl"]
    assert client.get(body["photoUrl"].split("/api/v1", 1)[1].join(["/api/v1", ""])).status_code == 200  # адрес с ?v= открывается
    prep = next(kw for m, kw in calls if m == "savePreparedInlineMessage")["data"]
    assert prep["user_id"] == "111" and '"type": "photo"' in prep["result"]
    assert "caption" not in prep["result"] and "reply_markup" not in prep["result"]  # только картинка
    assert '"photo_width": 1080' in prep["result"] and '"photo_height"' in prep["result"]
    assert "Футбол · Англия · Английская Премьер-лига" in body["text"] and "SPORTIQ" not in body["text"]

    res = client.post("/api/v1/expresses/exp-1/share?target=bot", headers=auth_headers)
    assert res.status_code == 200 and res.json()["sent"] is True
    send = next(kw for m, kw in calls if m == "sendPhoto")
    assert send["data"] == {"chat_id": "111"} and send["files"]["photo"][2] == "image/png"  # без подписи и кнопок


def test_share_error_is_reported(client: TestClient, auth_headers: dict[str, str], monkeypatch) -> None:  # noqa: ANN001
    def failing(token, method, **kw):  # noqa: ANN001, ANN202
        raise share_card.TelegramShareError("Bad Request: method not found")

    monkeypatch.setattr(share_card, "_bot", failing)
    share_card._bot_username.clear()
    res = client.post("/api/v1/expresses/exp-1/share", headers=auth_headers)
    assert res.status_code == 502 and res.json()["code"] == "share_error" and "method not found" in res.json()["message"]


def test_share_link_needs_no_bot(client: TestClient, auth_headers: dict[str, str], monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(share_card, "_bot", lambda *a, **k: (_ for _ in ()).throw(AssertionError("бот не нужен")))
    res = client.post("/api/v1/expresses/exp-1/share?target=link", headers=auth_headers)
    assert res.status_code == 200 and ".png?v=" in res.json()["pngUrl"] and "preparedMessageId" not in res.json()
