"""Статистика истории (раздел 6 ТЗ).

Процент успешных = успешные / (успешные + неуспешные) × 100%.
Возвраты, отменённые и ожидающие в знаменатель не входят.
Пустой знаменатель → процента нет (None), а не 0%.
"""

from __future__ import annotations

from typing import Any

STATUSES = ("pending", "won", "lost", "cancelled", "refund")


def summarize(counts: dict[str, int]) -> dict[str, Any]:
    won = counts.get("won", 0)
    lost = counts.get("lost", 0)
    refund = counts.get("refund", 0)
    decided = won + lost
    return {
        "total": sum(counts.get(s, 0) for s in STATUSES),
        "completed": won + lost + refund,
        "won": won,
        "lost": lost,
        "refund": refund,
        "cancelled": counts.get("cancelled", 0),
        "pending": counts.get("pending", 0),
        "sampleSize": decided,
        "successPct": round(won / decided * 100, 1) if decided else None,
    }
