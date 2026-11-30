import time

import pytest

from app.security import (
    InitDataError,
    SessionError,
    issue_session,
    read_session,
    validate_init_data,
)
from tests.conftest import make_init_data

TOKEN = "123456:TEST-TOKEN"


def test_valid_init_data() -> None:
    user = validate_init_data(make_init_data(111, token=TOKEN), TOKEN, max_age_sec=3600)
    assert user.id == 111
    assert user.username == "tester"


def test_tampered_init_data_rejected() -> None:
    data = make_init_data(111, token=TOKEN).replace("111", "999")
    with pytest.raises(InitDataError, match="Подпись"):
        validate_init_data(data, TOKEN, max_age_sec=3600)


def test_other_bot_token_rejected() -> None:
    with pytest.raises(InitDataError, match="Подпись"):
        validate_init_data(make_init_data(111, token="999:OTHER"), TOKEN, max_age_sec=3600)


def test_expired_and_future_auth_date_rejected() -> None:
    old = make_init_data(111, auth_date=int(time.time()) - 7200, token=TOKEN)
    with pytest.raises(InitDataError, match="устарела"):
        validate_init_data(old, TOKEN, max_age_sec=3600)
    future = make_init_data(111, auth_date=int(time.time()) + 3600, token=TOKEN)
    with pytest.raises(InitDataError, match="будущем"):
        validate_init_data(future, TOKEN, max_age_sec=3600)


def test_missing_hash_rejected() -> None:
    with pytest.raises(InitDataError):
        validate_init_data("auth_date=1&user=%7B%7D", TOKEN, max_age_sec=3600)


def test_session_roundtrip_tamper_and_expiry() -> None:
    token, _ = issue_session(1, 111, "s" * 40, ttl_sec=60)
    assert read_session(token, "s" * 40)["tid"] == 111
    with pytest.raises(SessionError):
        read_session(token, "other-secret" * 4)
    body, sig = token.split(".")
    with pytest.raises(SessionError):
        read_session(body[:-2] + "AA." + sig, "s" * 40)
    expired, _ = issue_session(1, 111, "s" * 40, ttl_sec=-1)
    with pytest.raises(SessionError, match="истекла"):
        read_session(expired, "s" * 40)


def test_small_clock_skew_tolerated() -> None:
    # Часы сервера отстают на 76 с от Telegram — вход должен проходить
    data = make_init_data(111, auth_date=int(time.time()) + 76, token=TOKEN)
    validate_init_data(data, TOKEN, max_age_sec=3600)
