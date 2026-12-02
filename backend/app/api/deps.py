from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import User
from app.security import SessionError, ephemeral_secret, read_session

_DEV_SECRET = ephemeral_secret()


def session_secret(settings: Settings) -> str:
    return settings.session_secret or _DEV_SECRET


def include_demo(settings: Settings) -> bool:
    """Демо-данные видны только в dev/demo. В prod они не смешиваются с реальными."""
    return settings.env in ("dev", "demo")


def api_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthorized", "Требуется авторизация")
    try:
        claims = read_session(header[len("Bearer "):], session_secret(settings))
    except SessionError as exc:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthorized", str(exc)) from exc

    user = db.get(User, claims["uid"])
    if user is None or user.telegram_id != claims["tid"]:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthorized", "Сессия недействительна")
    # Доступ проверяется на каждом запросе: удалённый из списка ID теряет доступ сразу.
    from app.services.access import has_access

    if not has_access(db, settings, user.telegram_id) and not (
        settings.dev_auth_enabled and user.telegram_id == settings.dev_auth_user_id
    ):
        raise api_error(status.HTTP_403_FORBIDDEN, "forbidden", "Доступ закрыт")
    return user


def get_admin_user(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> User:
    from app.services.access import is_admin

    if not is_admin(settings, user.telegram_id):
        raise api_error(status.HTTP_403_FORBIDDEN, "forbidden", "Только для администратора")
    return user


@dataclass(eq=False)  # хешируется по объекту: FastAPI кеширует зависимости по ключу
class RateLimiter:
    """Простой лимит запросов в памяти процесса (на один web-процесс)."""

    limit: int
    window_sec: float

    def __post_init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        key = request.client.host if request.client else "unknown"
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > self.window_sec:
            hits.popleft()
        if len(hits) >= self.limit:
            retry = int(self.window_sec - (now - hits[0])) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"code": "rate_limited", "message": "Слишком много запросов"},
                headers={"Retry-After": str(retry)},
            )
        hits.append(now)

    def reset(self) -> None:
        self._hits.clear()


auth_rate_limit = RateLimiter(limit=20, window_sec=60)
