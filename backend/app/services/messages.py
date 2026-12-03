"""Тексты уведомлений бота (Telegram HTML): одна понятная структура во всех сообщениях.

Каждое событие экспресса выглядит одинаково:
    <b>1. Хозяева — Гости</b>
    Футбол · АПЛ · 23:00
    Ставка: Победа хозяев · кэф 1.85
Заголовок сообщения — что случилось (эмодзи + жирный), затем общий кэф и контора, затем события, внизу — что делать.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.services.share_card import MONTHS, where

LINEUP_SPORTS = {"football", "hockey"}  # у кого бывает официальный состав до начала
RESULT_MARK = {"won": "✅", "lost": "❌", "refund": "↩️", "cancelled": "⛔"}
RESULT_WORD = {"won": "Прошло", "lost": "Не прошло", "refund": "Возврат", "cancelled": "Отменено"}
REFRESH_TIP = "↻ Перед ставкой нажмите «Обновить» на вкладке «Экспрессы» — кэфы сверятся у 1xBet, Winline и Olimpbet."


def e(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def book(name: str | None) -> str:
    return (name or "").split(".")[0]


def odds(value: Any) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "—"


def day(iso_date: str) -> str:
    d = datetime.fromisoformat(iso_date[:10])
    return f"{d.day} {MONTHS[d.month - 1]}"


def hm(iso: str, tz: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo(tz)).strftime("%H:%M")


def teams(leg: dict[str, Any]) -> str:
    return f"{leg.get('participantA', '')} — {leg.get('participantB', '')}"


def bet_line(leg: dict[str, Any], old_odds: Any = None) -> str:
    """«Ставка: Фора Локомотив (−12.5) · кэф 1.55» (или «1.55 → 1.52», если кэф изменился)."""
    now = odds(leg.get("odds"))
    shown = f"{odds(old_odds)} → {now}" if old_odds is not None and odds(old_odds) != now else now
    return f"Ставка: {e(leg.get('outcomeText'))} · кэф <b>{shown}</b>"


def leg_block(n: int, leg: dict[str, Any], tz: str, old_odds: Any = None) -> list[str]:
    head = f"<b>{n}. {e(teams(leg))}</b>"
    meta = " · ".join(x for x in (where(leg), hm(leg["startTimeIso"], tz) if leg.get("startTimeIso") else "") if x)
    return [head, e(meta), bet_line(leg, old_odds)]


def total_line(payload: dict[str, Any], old_total: Any = None) -> str:
    now = odds(payload.get("totalOdds"))
    shown = f"{odds(old_total)} → {now}" if old_total is not None and odds(old_total) != now else now
    bk = book(payload.get("bookmaker"))
    return f"Общий кэф <b>{shown}</b>" + (f" — {e(bk)}" if bk else "")


def built(report: Any, payload: dict[str, Any], tz: str, recheck_at: str | None) -> str:
    lines = [f"🆕 <b>{e(report.title)}</b> на {day(report.date)}", total_line(payload), ""]
    for n, leg in enumerate(payload.get("legs") or [], start=1):
        lines += leg_block(n, leg, tz) + [""]
    if recheck_at:
        lines.append(f"Проверка всех событий перед матчами — в {hm(recheck_at, tz)}.")
    lines.append(REFRESH_TIP)
    return "\n".join(lines)


def rechecked(report: Any, old: dict[str, Any], new: dict[str, Any], tz: str, news: dict[str, list[str]],
              extra: list[str]) -> str:
    """Итог проверки перед матчами: по каждому событию — кэф (было → стало), состав, свежие новости."""
    old_legs = {l["matchId"]: l for l in old.get("legs") or []}
    lines = [f"🔄 <b>{e(report.title)} — проверка перед матчами</b>", total_line(new, old.get("totalOdds")), ""]
    for n, leg in enumerate(new.get("legs") or [], start=1):
        was = old_legs.get(leg["matchId"]) or {}
        lines += leg_block(n, leg, tz, was.get("odds"))
        status = leg.get("status")
        if status == "cancelled":
            lines.append(f"⛔ Снято: {e(leg.get('changeReason') or 'котировка недоступна')}")
        elif status == "awaiting_recheck":
            lines.append("⏳ Проверить не удалось — повторю позже.")
        elif status == "confirmed":
            lines.append("✅ Официальный состав вышел.")
        elif leg.get("sport") in LINEUP_SPORTS and leg.get("recheckedAt"):
            lines.append("⏳ Официальный состав ещё не объявлен.")
        for item in news.get(leg["matchId"]) or []:
            mark = "➕" if item.startswith("За:") else "⚠️"
            lines.append(f"{mark} {e(item)}")
        lines.append("")
    for x in extra:
        lines.append(f"ℹ️ {e(x)}")
    if new.get("status") != "cancelled":
        lines.append(REFRESH_TIP)
    return "\n".join(lines).strip()


def lineup(report: Any, leg: dict[str, Any], tz: str, absent: list[str]) -> str:
    lines = ["📋 <b>Вышел официальный состав</b>", f"<b>{e(teams(leg))}</b>",
             e(" · ".join(x for x in (where(leg), f"начало {hm(leg['startTimeIso'], tz)}") if x)),
             f"{bet_line(leg)} ({e(report.title)})"]
    if absent:
        lines.append("Не сыграют: " + e(", ".join(absent[:6])) + ("…" if len(absent) > 6 else ""))
    return "\n".join(lines)


def started(leg: dict[str, Any], refs: list[tuple[Any, dict[str, Any]]]) -> str:
    lines = [f"▶️ <b>Начался матч: {e(teams(leg))}</b>", e(where(leg))]
    for report, lg in refs:
        lines.append(f"{bet_line(lg)} ({e(report.title)})")
    return "\n".join(lines)


def leg_result(report: Any, leg: dict[str, Any], status: str, score: str) -> str:
    return "\n".join([
        f"{RESULT_MARK[status]} <b>{RESULT_WORD[status]}</b> — {e(teams(leg))}" + (f" <b>{e(score)}</b>" if score else ""),
        f"{bet_line(leg)} ({e(report.title)})",
    ])


def express_result(report: Any, payload: dict[str, Any], status: str, legs: list[tuple[dict[str, Any], str, str]]) -> str:
    """legs — (событие, статус, счёт)."""
    head = {"won": f"🎉 <b>{e(report.title)} прошёл!</b>", "lost": f"❌ <b>{e(report.title)} не прошёл</b>",
            "refund": f"↩️ <b>{e(report.title)} — возврат</b>"}[status]
    lines = [head, f"{day(report.date)} · {total_line(payload)}", ""]
    for leg, st, score in legs:
        lines.append(f"{RESULT_MARK.get(st, '•')} {e(teams(leg))}" + (f" <b>{e(score)}</b>" if score else "")
                     + f" — {e(leg.get('outcomeText'))}")
    return "\n".join(lines)
