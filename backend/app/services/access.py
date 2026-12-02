"""Доступ к SPORTIQ.

Владельцы — ALLOWED_TELEGRAM_IDS в .env: они администраторы, их нельзя убрать из приложения.
Администратор выдаёт и снимает доступ другим Telegram ID в «Настройках» или кнопкой в боте
(посторонний пишет боту /start → администраторам приходит запрос «Дать доступ / Отклонить»).
Доступ проверяется на каждом запросе API, поэтому снятие действует сразу.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AccessGrant, User, utcnow

ACTIVE, PENDING, DENIED = "active", "pending", "denied"


class AccessError(ValueError):
    pass


def is_admin(settings: Settings, telegram_id: int | None) -> bool:
    return telegram_id is not None and telegram_id in settings.allowed_telegram_ids


def has_access(db: Session, settings: Settings, telegram_id: int | None) -> bool:
    if telegram_id is None:
        return False
    if is_admin(settings, telegram_id):
        return True
    row = db.get(AccessGrant, telegram_id)
    return row is not None and row.status == ACTIVE


def allowed_ids(db: Session, settings: Settings) -> set[int]:
    ids = set(settings.allowed_telegram_ids)
    ids.update(db.scalars(select(AccessGrant.telegram_id).where(AccessGrant.status == ACTIVE)))
    return ids


def grant(db: Session, settings: Settings, telegram_id: int, by: int | None, name: str | None = None) -> AccessGrant:
    if telegram_id <= 0:
        raise AccessError("Telegram ID — положительное число.")
    if is_admin(settings, telegram_id):
        raise AccessError("Это администратор — доступ у него уже есть.")
    row = db.get(AccessGrant, telegram_id)
    if row is None:
        row = AccessGrant(telegram_id=telegram_id, created_at=utcnow())
        db.add(row)
    row.status, row.added_by, row.updated_at = ACTIVE, by, utcnow()
    if name:
        row.name = name.strip()[:255]
    db.commit()
    return row


def revoke(db: Session, settings: Settings, telegram_id: int) -> None:
    if is_admin(settings, telegram_id):
        raise AccessError("Администратора можно убрать только в настройках сервера (.env).")
    row = db.get(AccessGrant, telegram_id)
    if row is None:
        raise AccessError("Такого доступа нет.")
    db.delete(row)
    db.commit()


def deny(db: Session, telegram_id: int, by: int | None) -> AccessGrant | None:
    row = db.get(AccessGrant, telegram_id)
    if row is None or row.status == ACTIVE:
        return row
    row.status, row.added_by, row.updated_at = DENIED, by, utcnow()
    db.commit()
    return row


def request(db: Session, settings: Settings, telegram_id: int, name: str | None, username: str | None) -> bool:
    """Запрос доступа из бота. True — новый запрос (администраторам нужно сообщить);
    повторный /start, уже отклонённый или уже выданный доступ — False."""
    if has_access(db, settings, telegram_id):
        return False
    row = db.get(AccessGrant, telegram_id)
    if row is not None:
        if row.status == PENDING:  # имя могло поменяться — обновляем, но администраторов не тревожим
            row.name, row.username = name or row.name, username or row.username
            db.commit()
        return False
    db.add(AccessGrant(telegram_id=telegram_id, status=PENDING, name=name, username=username,
                       created_at=utcnow(), updated_at=utcnow()))
    db.commit()
    return True


def _row(telegram_id: int, name: str | None, username: str | None, **extra: Any) -> dict[str, Any]:
    return {"telegramId": telegram_id, "name": name, "username": username, **extra}


def listing(db: Session, settings: Settings) -> dict[str, Any]:
    users = {u.telegram_id: u for u in db.scalars(select(User))}

    def who(tid: int, name: str | None = None, username: str | None = None) -> tuple[str | None, str | None]:
        u = users.get(tid)
        return (name or (u.first_name if u else None), username or (u.username if u else None))

    admins = [_row(tid, *who(tid), lastLoginAt=users[tid].last_login_at.isoformat() if tid in users and users[tid].last_login_at else None)
              for tid in settings.allowed_telegram_ids]
    rows = list(db.scalars(select(AccessGrant).order_by(AccessGrant.updated_at.desc())))
    members = [_row(r.telegram_id, *who(r.telegram_id, r.name, r.username), addedAt=r.updated_at.isoformat(),
                    lastLoginAt=users[r.telegram_id].last_login_at.isoformat()
                    if r.telegram_id in users and users[r.telegram_id].last_login_at else None)
               for r in rows if r.status == ACTIVE]
    requests = [_row(r.telegram_id, r.name, r.username, requestedAt=r.created_at.isoformat())
                for r in rows if r.status == PENDING]
    return {"admins": admins, "members": members, "requests": requests}
