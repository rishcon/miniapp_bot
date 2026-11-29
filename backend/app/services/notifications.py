"""Очередь уведомлений (notification_outbox).

Постановка идемпотентна: повторный вызов с тем же ключом не создаёт второе
сообщение (например, после перезапуска планировщика). Отправку выполняет бот.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import NotificationOutbox, utcnow

MAX_ATTEMPTS = 5


def enqueue(db: Session, *, key: str, telegram_id: int, text: str, deep_link: str | None = None) -> bool:
    """True — поставлено; False — уже было с таким ключом."""
    if db.scalar(select(NotificationOutbox.id).where(NotificationOutbox.idempotency_key == key)):
        return False
    db.add(NotificationOutbox(idempotency_key=key, telegram_id=telegram_id, text=text, deep_link=deep_link))
    try:
        db.commit()
    except IntegrityError:  # гонка двух процессов
        db.rollback()
        return False
    return True


def pending(db: Session, limit: int = 20) -> list[NotificationOutbox]:
    stmt = (
        select(NotificationOutbox)
        .where(NotificationOutbox.status == "pending", NotificationOutbox.attempts < MAX_ATTEMPTS)
        .order_by(NotificationOutbox.id)
        .limit(limit)
    )
    return list(db.scalars(stmt))


def mark_sent(db: Session, item_id: int) -> None:
    item = db.get(NotificationOutbox, item_id)
    if item:
        item.status, item.sent_at, item.last_error = "sent", utcnow(), None
        db.commit()


def mark_failed(db: Session, item_id: int, error: str) -> None:
    """Ошибка доставки регистрируется и не блокирует остальную очередь."""
    item = db.get(NotificationOutbox, item_id)
    if item:
        item.attempts += 1
        item.last_error = error[:500]
        if item.attempts >= MAX_ATTEMPTS:
            item.status = "failed"
        db.commit()
