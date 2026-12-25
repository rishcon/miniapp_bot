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


def warning_lines(leg: dict[str, Any]) -> list[str]:
    """Серьёзные новости против ставки, найденные ИИ (событие не снимается — решает человек)."""
    pc = leg.get("precheck") or {}
    if pc.get("verdict") != "veto":
        return []
    from app.services.lifecycle import AGAINST_BET, news_lines

    sel = leg.get("selection") or {}
    news = [x for x in news_lines(pc.get("findings") or [], set(),
                                  {"home": leg.get("participantA") or "", "away": leg.get("participantB") or ""},
                                  sel.get("market"), sel.get("side"), leg.get("sport"))
            if x.startswith(AGAINST_BET)]
    return ["❗ <b>ИИ нашёл серьёзные новости против этой ставки</b> — решите, ставить ли её."] + [e(x) for x in news]


def total_line(payload: dict[str, Any], old_total: Any = None) -> str:
    now = odds(payload.get("totalOdds"))
    shown = f"{odds(old_total)} → {now}" if old_total is not None and odds(old_total) != now else now
    bk = book(payload.get("bookmaker"))
    return f"Общий кэф <b>{shown}</b>" + (f" — {e(bk)}" if bk else "")


def built(report: Any, payload: dict[str, Any], tz: str, recheck_at: str | None) -> str:
    head = (f"🔁 <b>{e(report.title)}</b> на {day(report.date)} — пересобран по новым правилам "
            "(учтены мнения экспертов). Прежний вариант больше не действует.") if len(getattr(report, "versions", None) or []) > 1 \
        else f"🆕 <b>{e(report.title)}</b> на {day(report.date)}"
    lines = [head, total_line(payload), ""]
    for n, leg in enumerate(payload.get("legs") or [], start=1):
        lines += leg_block(n, leg, tz) + warning_lines(leg) + [""]
    if recheck_at:
        lines.append(f"Проверка всех событий перед матчами — в {hm(recheck_at, tz)}.")
    lines.append(REFRESH_TIP)
    return "\n".join(lines)


def _moved(old: Any, new: Any) -> str | None:
    """«вырос» / «снизился» / None, если кэф тот же."""
    if old is None or odds(old) == odds(new) or odds(old) == "—" or odds(new) == "—":
        return None
    return "вырос" if float(new) > float(old) else "снизился"


def _nums(ns: list[int]) -> str:
    return ("событие " if len(ns) == 1 else "события ") + ", ".join(map(str, ns))


def rechecked(report: Any, old: dict[str, Any], new: dict[str, Any], tz: str, news: dict[str, list[str]],
              extra: list[str], replace: tuple[dict[str, Any], bool] | None = None) -> str:
    """Итог проверки перед матчами. Сначала одной строкой — что изменилось (или «ничего»), затем по каждому
    событию: ставка, кэф «было → стало», что нового; у события без перемен — «Без изменений». old — отчёт
    на момент сборки. replace — (сомнительное событие, есть ли варианты замены): подсказка о кнопке «Заменить»."""
    old_legs = {l["matchId"]: l for l in old.get("legs") or []}
    blocks: list[list[str]] = []
    cancelled, moved, against, pro, serious, experts = [], [], [], [], [], []
    for n, leg in enumerate(new.get("legs") or [], start=1):
        was = old_legs.get(leg["matchId"]) or {}
        block = leg_block(n, leg, tz, was.get("odds"))
        notes: list[str] = []
        status = leg.get("status")
        if status == "cancelled":
            cancelled.append(n)
            notes.append(f"⛔ Снято: {e(leg.get('changeReason') or 'котировка недоступна')}")
        elif status == "awaiting_recheck":
            notes.append("⏳ Проверить не удалось — повторю позже.")
        if (d := _moved(was.get("odds"), leg.get("odds"))) and status != "cancelled":
            moved.append(n)
            block[-1] += f" ({d})"
        if status == "confirmed":
            notes.append("✅ Вышел официальный состав.")
        for item in news.get(leg["matchId"]) or []:
            if item.startswith("Важно:"):
                serious.append(n)
                notes.append(f"❗ {e(item)}")
            elif item.startswith("Эксперты:"):
                experts.append(n)
                notes.append(f"❗ {e(item)}")
            elif item.startswith("В пользу ставки:"):
                pro.append(n)
                notes.append(f"➕ {e(item)}")
            else:
                against.append(n)
                notes.append(f"➖ {e(item)}")
        if not notes and n not in moved:
            notes.append("✅ Без изменений.")
        blocks.append(block + notes)

    parts = []
    if cancelled:
        parts.append("снято " + _nums(cancelled))
    if moved:
        parts.append("изменился кэф со сборки — " + _nums(moved))
    if against:
        parts.append("новости против ставки — " + _nums(sorted(set(against))))
    if pro:
        parts.append("новости в пользу ставки — " + _nums(sorted(set(pro))))
    if experts:
        parts.append("эксперты против — " + _nums(experts))
    if new.get("status") == "cancelled":
        summary = "⛔ Экспресс отменён."
    elif not parts:
        summary = "Итог: ничего важного не изменилось, экспресс в силе."
    else:
        summary = "Итог: " + "; ".join(parts) + "."
    lines = [f"🔄 <b>{e(report.title)} — проверка перед матчами</b>", e(summary)]
    if serious:
        lines.append(f"❗ <b>Серьёзные новости против ставки — {_nums(sorted(set(serious)))}.</b> Решите, оставлять ли.")
    if replace is not None:
        leg, has_options = replace
        first = min(l["startTimeIso"] for l in new["legs"])
        lines.append(f"🔁 Можно заменить «{e(teams(leg))}» до {hm(first, tz)} — кнопка ниже." if has_options
                     else f"Подходящей замены для «{e(teams(leg))}» сейчас нет.")
    total = total_line(new, old.get("totalOdds"))
    if (d := _moved(old.get("totalOdds"), new.get("totalOdds"))):
        total += f" ({d})"
    lines += [total, ""]
    for block in blocks:
        lines += block + [""]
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


def leg_corrected(report: Any, leg: dict[str, Any], status: str, score: str) -> str:
    """Официальный итог разошёлся с досрочным (отменённый гол, исправленный счёт)."""
    return "\n".join([
        f"⚠️ <b>Исправление:</b> {e(teams(leg))}" + (f" <b>{e(score)}</b>" if score else ""),
        f"{bet_line(leg)} ({e(report.title)})",
        f"Счёт по ходу матча изменили. Официальный итог: {RESULT_MARK.get(status, '•')} {RESULT_WORD.get(status, status).lower()}.",
    ])


def leg_result(report: Any, leg: dict[str, Any], status: str, score: str, early: bool = False) -> str:
    return "\n".join([
        f"{RESULT_MARK[status]} <b>{RESULT_WORD[status]}</b> — {e(teams(leg))}" + (f" <b>{e(score)}</b>" if score else ""),
        f"{bet_line(leg)} ({e(report.title)})",
        *(["Матч ещё идёт, но на ставку это уже не повлияет."] if early else []),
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


def replaced(report: Any, payload: dict[str, Any], old_leg: dict[str, Any], new_match_id: str, tz: str) -> str:
    """Событие экспресса заменено в приложении («⋯» → «Заменить»)."""
    lines = [f"🔄 <b>{e(report.title)}</b> на {day(report.date)} — событие заменено в приложении",
             total_line(payload), "",
             f"Убрали: {e(teams(old_leg))} — {e(old_leg.get('outcomeText'))} · кэф {odds(old_leg.get('odds'))}", ""]
    for n, leg in enumerate(payload.get("legs") or [], start=1):
        block = leg_block(n, leg, tz)
        if leg.get("matchId") == new_match_id:
            block[0] += " 🆕"
        lines += block + [""]
    lines.append(REFRESH_TIP)
    return "\n".join(lines)
