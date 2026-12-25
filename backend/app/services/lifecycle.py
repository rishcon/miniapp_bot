"""Жизненный цикл экспресса (раздел 6 ТЗ): повторная проверка, расчёт, история, уведомления.

Статус готовности и факт изменения хранятся раздельно. Подтверждённым событие
становится только при подтверждённом составе; если состав недоступен (нет
источника или не опубликован), событие остаётся предварительным с пояснением.
Каждая проверка сохраняет новую версию отчёта; предыдущие не перезаписываются.
"""

from __future__ import annotations

import copy
import re
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExpressReport, HistoryEvent, HistoryExpress, Match, NotificationOutbox, User, UserSettings, utcnow
from app.providers.api_sports import ApiSportsClient
from app.providers.base import ProviderError, QuotaExceeded
from app.services import messages, notifications
from app.services.express import (
    _iso,
    _leg_offers,
    _utc,
    best_total,
    book_key,
    bookmaker_totals,
    express_payload,
    save_version,
    total_odds,
    update_match_prediction,
)
from app.services.odds import fetch_match_odds, latest_quotes, source_label

logger = logging.getLogger("sportiq.lifecycle")

READINESS_ORDER = ["cancelled", "insufficient_data", "pending_analysis", "awaiting_recheck", "preliminary"]
MAX_RECHECK_ATTEMPTS = 3


def express_status(legs: list[dict[str, Any]]) -> tuple[str, bool]:
    """Готовность экспресса = наименее готовое событие; изменение — отдельно (как во frontend)."""
    status = "confirmed"
    for candidate in READINESS_ORDER:
        if any(leg["status"] == candidate for leg in legs):
            status = candidate
            break
    if not legs:
        status = "insufficient_data"
    return status, any(leg.get("isChanged") for leg in legs)


def _start(leg: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(leg["startTimeIso"].replace("Z", "+00:00"))


def _active_reports(db: Session) -> list[ExpressReport]:
    return list(db.scalars(select(ExpressReport).where(ExpressReport.is_demo.is_(False))))


# --- повторная проверка -------------------------------------------------------


def _recheck_leg(db: Session, client: ApiSportsClient, match: Match, leg: dict[str, Any], settings: Settings, now: datetime) -> tuple[dict[str, Any], str]:
    """Возвращает обновлённое событие и пояснение для этапа проверки."""
    leg = copy.deepcopy(leg)
    run = fetch_match_odds(db, client, match)
    if run.status != "ok":
        leg["recheckAttempts"] = leg.get("recheckAttempts", 0) + 1
        leg["status"] = "awaiting_recheck"
        return leg, f"Проверка не выполнена: {run.error or run.status}"
    leg, notes = _check_quote(db, match, leg, settings, now)
    if leg["status"] == "cancelled":
        return leg, leg["changeReason"]

    if match.sport == "football":
        try:
            lineup = client.lineups(match.payload["provider"]["externalId"])
        except (QuotaExceeded, ProviderError) as exc:
            lineup = {"confirmed": False, "error": str(exc)}
        if lineup.get("confirmed"):
            leg["status"] = "confirmed"
            leg["lineupConfirmedAt"] = _iso(now)
            notes.append("Официальные составы опубликованы.")
            _store_lineup(match, lineup, now)
        else:
            leg["status"] = "preliminary"
            notes.append("Официальный состав к моменту проверки не опубликован — подтверждения нет.")
    else:
        leg["status"] = "preliminary"
        notes.append("Составы для этого вида спорта недоступны у источника — подтверждения состава нет.")
    return leg, " ".join(notes) or "Коэффициент без существенных изменений."


def _offers(db: Session, match: Match, sel: dict[str, Any], settings: Settings,
            fresh_since: datetime | None = None) -> tuple[list[Any], Any]:
    """Котировки того же исхода (рынок, период, сторона, линия): у предпочтительных контор по убыванию
    и у конторы экспресса."""
    from app.services.odds import is_preferred

    line = Decimal(sel["line"]) if sel["line"] is not None else None
    same = [q for q in latest_quotes(db, match.id)
            if q.market == sel["market"] and q.period == sel["period"] and q.side == sel["side"] and q.line == line
            and (fresh_since is None or _utc(q.fetched_at) >= fresh_since)]
    offers = sorted((q for q in same if is_preferred(q.bookmaker, settings.odds_bookmakers)),
                    key=lambda q: q.value, reverse=True)
    own = next((q for q in same if book_key(q.bookmaker) == book_key(sel["bookmaker"])), None)
    return offers, own


MARKET_NOW_MAX_AGE = timedelta(hours=3)


def market_now(db: Session, match_id: str, sel: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Оценка рынка того же исхода по текущим кэфам: медиана контор без маржи, котировки не старше 3 ч, не меньше
    двух контор. Нет такой оценки — probabilityPct None (в обосновании остаётся оценка при выборе с датой).
    Оценка при выборе (leg.market) не меняется (13.12.2026, отчёт Codex: у 34 из 42 событий кэф менялся, а в
    обосновании оставалась прежняя вероятность — у «Лечче» 52,6% вместо ~49,7%)."""
    from app.services.odds import consensus

    line = Decimal(str(sel["line"])) if sel.get("line") not in (None, "") else None
    fresh = [q for q in latest_quotes(db, match_id) if now - _utc(q.fetched_at) <= MARKET_NOW_MAX_AGE]
    view = consensus(fresh).get((sel.get("market"), sel.get("period"), sel.get("side"), line))
    if view is None or view.bookmakers < 2:
        return {"probabilityPct": None, "at": _iso(now)}
    return {"bookmakers": view.bookmakers, "probabilityPct": round(view.median * 100, 1),
            "minPct": round(min(view.probs) * 100, 1), "maxPct": round(max(view.probs) * 100, 1), "at": _iso(now)}


def _compare_entries(quotes: list[Any]) -> list[dict[str, Any]]:
    return [{"bookmaker": q.bookmaker, "odds": float(q.value), "fetchedAt": _iso(_utc(q.fetched_at))} for q in quotes]


def _check_quote(db: Session, match: Match, leg: dict[str, Any], settings: Settings, now: datetime,
                 fresh_since: datetime | None = None) -> tuple[dict[str, Any], list[str]]:
    """Сверяет котировки события с последним ответом источника. Обновляет кэфы того же исхода у всех
    предпочтительных контор (oddsCompare) и кэф события у конторы экспресса. Исход снят у всех контор → отмена;
    сдвиг у конторы экспресса > порога → «изменён». Если у конторы экспресса исход снят, а у других есть —
    событие помечается bookmakerMissing; контору всего экспресса выбирает rebalance_bookmaker.
    fresh_since — котировки, полученные раньше, считаются не подтверждёнными сейчас (источник их не вернул)."""
    offers, own = _offers(db, match, leg["selection"], settings, fresh_since)
    sel = leg["selection"]
    leg["recheckedAt"] = _iso(now)
    leg.pop("bookmakerMissing", None)
    if not offers and own is None:
        leg["status"], leg["isChanged"] = "cancelled", True
        leg["changeReason"] = "Котировка снята букмекером к моменту проверки"
        return leg, [leg["changeReason"]]
    leg["oddsCompare"] = _compare_entries(offers or [own])
    leg["marketNow"] = market_now(db, match.id, sel, now)
    if own is None:
        leg["bookmakerMissing"] = True
        return leg, [f"У {book_key(sel['bookmaker'])} исход снят с линии"]
    notes = []
    old, new = Decimal(str(leg["odds"])), own.value
    if old and abs(new - old) / old > Decimal(str(settings.odds_change_threshold)):
        leg["isChanged"] = True
        leg["changeReason"] = f"Коэффициент изменился: {old:.2f} → {new:.2f}"
        notes.append(leg["changeReason"])
    leg["odds"] = float(new)
    leg["oddsQuote"] = {**leg["oddsQuote"], "fetchedAt": _iso(_utc(own.fetched_at))}
    return leg, notes


def rebalance_bookmaker(legs: list[dict[str, Any]], settings: Settings, now: datetime, cancel: bool = True) -> list[str]:
    """Контора всего экспресса после проверки: общий кэф у каждой конторы — только из её коэффициентов.
    Пока ни один матч не начался, экспресс переходит к конторе с наибольшим общим кэфом (или к той, у которой
    есть все события, если у текущей что-то снято). Если ни у одной конторы нет всей комбинации — события, снятые
    у текущей конторы, отменяются: кэфы разных контор не смешиваются."""
    active = [leg for leg in legs if leg["status"] != "cancelled"]
    for leg in active:
        leg.pop("bookmakerMissing", None)
    if not active:
        return []
    current = book_key((active[0].get("selection") or active[0]["oddsQuote"])["bookmaker"])
    totals = bookmaker_totals(legs, settings.odds_bookmakers, now)
    cur = next((t for t in totals if book_key(t["bookmaker"]) == current and t["available"]), None)
    top = best_total(totals, current)
    started = any(_start(leg) <= now for leg in legs)
    if top and not started and book_key(top["bookmaker"]) != current and (cur is None or top["total"] > cur["total"]):
        target = book_key(top["bookmaker"])
        for leg in active:
            odds, fetched, name = _leg_offers(leg)[target]
            old = Decimal(str(leg["odds"]))
            if old and abs(Decimal(str(odds)) - old) / old > Decimal(str(settings.odds_change_threshold)):
                leg["isChanged"] = True
                leg["changeReason"] = f"Коэффициент изменился: {old:.2f} → {odds:.2f}"
            leg["odds"] = odds
            leg["selection"] = {**(leg.get("selection") or {}), "bookmaker": name}
            leg["oddsQuote"] = {**leg["oddsQuote"], "bookmaker": name,
                                "fetchedAt": fetched or leg["oddsQuote"].get("fetchedAt")}
        was = f"{cur['total']:.2f}" if cur else "комбинация недоступна"
        return [f"Наибольший общий кэф теперь у {top['bookmaker']}: {top['total']:.2f} (у {current} — {was})."]
    if cur is not None:
        return []
    if not cancel:  # ручное обновление не отменяет события: решение — за повторной проверкой
        return [f"У {current} снят исход; ни у одной конторы нет всей комбинации."]
    notes = []
    for leg in active:
        if current not in _leg_offers(leg):
            leg["status"], leg["isChanged"] = "cancelled", True
            leg["changeReason"] = f"Котировка снята у {current}" + (
                "; ни у одной конторы нет всей комбинации" if not started else "")
            notes.append(f"{leg['participantA']} — {leg['participantB']}: {leg['changeReason']}.")
    return notes


def _recheck_leg_flashscore(db: Session, match: Match, leg: dict[str, Any], settings: Settings, now: datetime) -> tuple[dict[str, Any], str]:
    """Футбол и хоккей из Flashscore: актуальные коэффициенты и официальный состав (2 запроса)."""
    from app.services import flashscore_sync as fs
    from app.services.flashscore_network import fetch_match_parts

    leg = copy.deepcopy(leg)
    fm = fs.linked_fm(db, match)
    run = fetch_match_parts(db, settings, fm, ("lineups", "odds"), kind="recheck", interval_sec=1.0, now=now) if fm else None
    if run is None or run.status != "ok":
        leg["recheckAttempts"] = leg.get("recheckAttempts", 0) + 1
        leg["status"] = "awaiting_recheck"
        reason = "нет данных по матчу" if run is None else (run.error or run.status)
        return leg, f"Проверка не выполнена: {reason}"
    match = db.get(Match, match.id)
    leg, notes = _check_quote(db, match, leg, settings, now, fresh_since=now - timedelta(minutes=10))
    if leg["status"] == "cancelled":
        return leg, leg["changeReason"]
    if match.sport == "tennis":
        leg["status"] = "preliminary"
        notes.append("Коэффициент сверен; подтверждение состава к теннису не применяется.")
        return leg, " ".join(notes)
    lineups = fs.latest_lineups(db, db.get(type(fm), fm.id))
    official = [lineups.get(side) for side in ("home", "away")]
    if all(r is not None and r.status == "confirmed" and r.known_before_kickoff for r in official):
        leg["status"] = "confirmed"
        leg["lineupConfirmedAt"] = _iso(max(_utc(r.fetched_at) for r in official))
        notes.append("Официальные составы опубликованы.")
    else:
        leg["status"] = "preliminary"
        notes.append("Официальный состав к моменту проверки не опубликован — подтверждения нет.")
    return leg, " ".join(notes) or "Коэффициент без существенных изменений."


def _fresh_news(db: Session, settings: Settings, match: Match, leg: dict[str, Any], now: datetime) -> list[str]:
    """Свежий поиск новостей ИИ перед матчем (мимо кеша). Событие не снимается — только предупреждение.
    Без ИИ (нет ключа, лимит) остаётся утренняя проверка. Возвращает строки для сообщения."""
    from types import SimpleNamespace

    from app.services.pick_check import check_candidate, leg_precheck

    sel = leg.get("selection") or {}
    if not sel.get("market"):
        return []
    quote = SimpleNamespace(market=sel["market"], period=sel.get("period"), side=sel.get("side"), line=sel.get("line"))
    try:
        row = check_candidate(db, settings, match, quote, f"{leg['outcomeText']} ({leg.get('gamePeriod', '')})",
                              now=now, fresh=True)
    except Exception:  # noqa: BLE001 — сбой поиска не должен ломать повторную проверку
        logger.exception("Свежая проверка новостей %s не выполнена", match.id)
        return []
    if row.status != "ok":
        return []
    before = {f.get("statement") for f in ((leg.get("precheck") or {}).get("findings") or [])}
    leg["precheck"] = leg_precheck(row)
    lines = news_lines(leg["precheck"]["findings"], before,
                       {"home": leg.get("participantA") or "", "away": leg.get("participantB") or ""},
                       sel["market"], sel.get("side"), match.sport)
    if row.verdict == "veto":
        lines.append(f"{SERIOUS}серьёзные новости против ставки — решите, оставлять ли это событие.")
    return lines


DOUBT_MIN_AGAINST = 2  # столько мнений против (и больше, чем за) — уже повод предупредить; снятие при сборке строже


def build_base(versions: list[Any]) -> dict[str, Any]:
    """Отчёт, с которым сравнивается проверка перед матчем: первая версия с тем же составом событий — кэфы на момент
    сборки (или замены), а не после ручного обновления (25.12.2026: 1.86 → 1.75 показывалось как «почти не изменился»)."""
    def composition(payload: dict[str, Any]) -> list[str]:
        return sorted(repr([leg["matchId"], *((leg.get("selection") or {}).get(k) for k in ("market", "period", "side", "line"))])
                      for leg in payload["legs"])

    same = composition(versions[-1].payload)
    return next(v.payload for v in versions if composition(v.payload) == same)


def refresh_experts(db: Session, settings: Settings, legs: list[dict[str, Any]]) -> None:
    """Свежий подсчёт мнений экспертов о ставке (с учётом линий) — после сборки мнений обычно прибавляется."""
    if not getattr(settings, "express_experts_enabled", False):
        return
    from app.services.experts import stances_for

    picks = {i: (leg["matchId"], leg["selection"]) for i, leg in enumerate(legs)
             if (leg.get("selection") or {}).get("market") and leg.get("status") != "cancelled"}
    try:
        for i, stance in stances_for(db, picks, settings.express_experts_min_opinions).items():
            legs[i]["experts"] = stance
    except Exception:  # noqa: BLE001 — без свежих мнений остаётся прежний подсчёт
        logger.exception("Мнения экспертов перед матчем не обновлены")


def experts_against(leg: dict[str, Any]) -> str | None:
    """Текст предупреждения, если эксперты против ставки; None — не против."""
    ex = leg.get("experts") or {}
    against, support, total = ex.get("against", 0), ex.get("support", 0), ex.get("total", 0)
    if against >= DOUBT_MIN_AGAINST and against > support:
        return f"против ставки {against} из {total} прогнозов, за — {support}"
    if ex.get("stance") == "against":
        return f"вывод ИИ по мнениям экспертов против ставки: {ex['ai']}" if ex.get("ai") else "мнения против ставки"
    return None


def leg_doubt(leg: dict[str, Any]) -> bool:
    """Есть серьёзные сомнения: новости против (вердикт veto) или эксперты против. Событие не снимается."""
    return leg.get("status") != "cancelled" and (
        (leg.get("precheck") or {}).get("verdict") == "veto" or experts_against(leg) is not None)


def prematch_shadow(legs: list[dict[str, Any]], options: dict[str, Any] | None) -> dict[str, Any]:
    """Теневой учёт «убирать сомнительное событие перед матчем»: base — как было, variant — с лучшей заменой;
    пустой variant — замены нет или сомнительны все события, экспресс был бы пропущен. Экспресс не меняется."""
    def short(leg: dict[str, Any]) -> dict[str, Any]:
        sel = leg.get("selection") or {}
        market = leg.get("marketNow") or leg.get("market") or {}
        pct = market.get("probabilityPct")
        return {"matchId": leg["matchId"], "market": sel.get("market"), "period": sel.get("period"), "side": sel.get("side"),
                "line": sel.get("line"), "odds": leg["odds"], "sport": leg.get("sport"),
                "marketProbability": round(pct / 100, 4) if pct else None}

    base = [short(leg) for leg in legs]
    doubtful = {leg["matchId"] for leg in legs if leg_doubt(leg)}
    if not doubtful:
        return {"base": base, "variant": base}
    top = next(iter((options or {}).get("options") or []), None)
    if len(doubtful) > 1 or top is None:
        return {"base": base, "variant": []}
    mid, market, period, side, line = top["key"].split("|")
    kept = [leg for leg in base if leg["matchId"] not in doubtful]
    # весь экспресс — у одной конторы: кэф оставшихся событий — такой, чтобы сошёлся общий кэф варианта
    if len(kept) == 1:
        kept = [{**kept[0], "odds": round(top["total"] / top["odds"], 4)}]
    return {"base": base, "variant": kept + [{
        "matchId": mid, "market": market, "period": period, "side": side, "line": float(line) if line else None,
        "odds": top["odds"], "sport": top["sport"], "marketProbability": round(top["probabilityPct"] / 100, 4)}]}


def prematch_review(prev: dict[str, Any], leg: dict[str, Any], news_ok: bool, sport: str | None,
                    now: datetime) -> dict[str, Any]:
    """«Предматчевый анализ» события — плюсы и минусы ставки по итогам проверки за 30 минут до матча, текстом в
    приложении (не ссылками): кэф к матчу, состав, свежие новости об игроках (с командой и ролью в ставке),
    контекст, снятие котировки. Новости — все свежие (не давние) факты «за/против», а не только новые."""
    from app.ai.explainer import clean_text
    from app.services.pick_check import player_line

    pros: list[dict[str, str]] = []
    cons: list[dict[str, str]] = []
    info: list[str] = []
    if leg.get("status") == "cancelled":
        cons.append({"text": leg.get("changeReason") or "Котировка снята к моменту проверки"})
    try:
        old, new = float(prev.get("odds") or 0), float(leg.get("odds") or 0)
    except (TypeError, ValueError):
        old = new = 0.0
    if old and new and abs(new - old) / old >= 0.03:
        if new < old:
            pros.append({"text": f"Кэф со сборки снизился {old:.2f} → {new:.2f}: рынок сильнее верит в этот исход."})
        else:
            cons.append({"text": f"Кэф со сборки вырос {old:.2f} → {new:.2f}: рынок верит в исход меньше."})
    elif old and new:
        info.append(f"Кэф со сборки почти не изменился: {new:.2f}.")
    if leg.get("status") == "confirmed":
        info.append("Официальные составы опубликованы.")
    elif sport in ("football", "hockey", "basketball"):
        info.append("Официальный состав к моменту проверки ещё не опубликован.")
    sel = leg.get("selection") or {}
    names = {"home": leg.get("participantA") or "", "away": leg.get("participantB") or ""}
    pc = leg.get("precheck") or {}
    ex = leg.get("experts") or {}
    if against := experts_against(leg):
        cons.insert(0, {"text": f"Эксперты: {against}."})
    elif ex.get("stance") == "for":
        pros.append({"text": f"Эксперты: за ставку {ex.get('support', 0)} из {ex.get('total', 0)} прогнозов."
                     if ex.get("support") else "Вывод ИИ по мнениям экспертов — за эту ставку."})
    if pc.get("verdict") == "veto":
        cons.insert(0, {"text": "ИИ нашёл серьёзные новости против этой ставки — решите, оставлять ли событие."})
    for f in pc.get("findings") or []:
        if f.get("stale") or f.get("impact") not in ("for", "against"):
            continue
        text = player_line(f, names, sel.get("market"), sel.get("side"), sport)
        if text is None:
            text = clean_text(f.get("statement") or "").rstrip(".")
            if not text or _NOISE.search(text):
                continue
            who = names.get(f.get("team") or "")
            if who and who.lower() not in text.lower():
                text = f"{who}: {text}"
            if f.get("kind") == "context":
                text = f"Контекст: {text}"
        item = {"text": text + ".", "url": f.get("url") or ""}
        (pros if f["impact"] == "for" else cons).append(item)
    return {"checkedAt": _iso(now), "newsChecked": news_ok, "pros": pros[:6], "cons": cons[:6], "info": info,
            "doubt": leg_doubt(leg)}


NEWS_KINDS = {"injury", "suspension", "lineup", "rotation", "coach", "conflict"}
_NOISE = re.compile(r"протокол|опубликова\w* (?:состав|заявк)|матч-центр|https?://|\.ru\b|\.com\b", re.IGNORECASE)


FOR_BET, AGAINST_BET, SERIOUS, EXPERTS = "В пользу ставки: ", "Против ставки: ", "Важно: ", "Эксперты: "


def news_lines(findings: list[dict[str, Any]], known: set[Any], names: dict[str, str] | None = None,
               market: str | None = None, side: str | None = None, sport: str | None = None) -> list[str]:
    """Новые сведения для сообщения: только о людях (травмы, дисквалификации, вне заявки, тренер, ротация),
    без пересказа «опубликован протокол» и названий сайтов. Строка об игроке собирается из полей
    («Олимпия: Питерс — не сыграет (травма)»), чтобы были видны команда и имя; по одному факту в строке."""
    from app.ai.explainer import clean_text
    from app.services.pick_check import player_line

    names = names or {}
    out: dict[str, list[str]] = {"against": [], "for": []}
    for f in findings:
        if f["statement"] in known or f.get("stale") or f.get("impact") not in out or f.get("kind") not in NEWS_KINDS:
            continue
        if f.get("kind") in ("injury", "suspension", "lineup") and not f.get("player"):
            continue
        team = names.get(f.get("team") or "")
        line = player_line(f, names, market, side, sport)
        if line is not None:
            text = line
        else:
            text = clean_text(f["statement"]).rstrip(".")
            if not text or _NOISE.search(text):
                continue
            if len(text) > 140:
                text = text[:137].rstrip() + "…"
        if team and not text.startswith(team):
            text = f"{team}: {text}"
        out[f["impact"]].append(text)
    return [f"{AGAINST_BET}{t}." for t in out["against"][:3]] + [f"{FOR_BET}{t}." for t in out["for"][:2]]


def _store_lineup(match: Match, lineup: dict[str, Any], now: datetime) -> None:
    payload = dict(match.payload)
    teams = lineup["teams"]

    def players(team: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"name": n or "—", "role": pos or "", "status": "starting"} for n, pos in team["startXI"]]

    payload["lineups"] = {
        "sideAName": payload["participantA"], "sideBName": payload["participantB"],
        "formationOrFormat": " / ".join(t.get("formation") or "—" for t in teams),
        "confirmed": True, "confirmedAt": _iso(now), "source": "API-Sports",
        "sideAPlayers": players(teams[0]) if teams else [], "sideBPlayers": players(teams[1]) if len(teams) > 1 else [],
    }
    match.payload = payload


def run_rechecks(db: Session, clients: dict[str, ApiSportsClient], settings: Settings, now: datetime | None = None) -> int:
    """Проверяет события, у которых наступило окно «за N минут до начала»."""
    now = now or utcnow()
    window = timedelta(minutes=settings.recheck_minutes)
    done = 0
    adhoc: dict[str, ApiSportsClient | None] = {}
    try:
        done = _run_rechecks(db, clients, settings, now, window, adhoc)
    finally:
        for c in adhoc.values():
            if c is not None:
                c.close()
    return done


def _legacy_client(adhoc: dict[str, ApiSportsClient | None], sport: str, settings: Settings, db: Session) -> ApiSportsClient | None:
    from app.providers.api_sports import HOSTS
    from app.services.sync import known_remaining

    if sport not in adhoc:
        adhoc[sport] = (ApiSportsClient(sport, settings.api_sports_key, reserve=settings.api_sports_reserve,
                                        initial_remaining=known_remaining(db, sport))
                        if settings.api_sports_key and sport in HOSTS else None)
    return adhoc[sport]


def _run_rechecks(db: Session, clients: dict[str, ApiSportsClient], settings: Settings, now: datetime,
                  window: timedelta, adhoc: dict[str, ApiSportsClient | None]) -> int:
    done = 0
    for report in _active_reports(db):
        latest = report.versions[-1]
        payload = copy.deepcopy(latest.payload)
        changed_any, reasons, news = False, [], {}
        reviewed: dict[int, tuple[bool, str | None]] = {}  # номер события → (новости искали заново, вид спорта)
        # Весь экспресс проверяется один раз — за N минут до САМОГО РАННЕГО матча (к этому времени экспресс уже
        # поставлен, проверка позднего матча после начала первого бесполезна); начавшиеся матчи не трогаются
        first = min((_start(l) for l in payload["legs"]), default=None)
        if first is None or now < first - window:
            continue
        for i, leg in enumerate(payload["legs"]):
            start = _start(leg)
            if leg.get("recheckedAt") or not now < start:
                continue
            if leg.get("recheckAttempts", 0) >= MAX_RECHECK_ATTEMPTS:
                continue
            client = clients.get(leg["sport"])
            match = db.get(Match, leg["matchId"])
            if match is None:
                continue
            if client is None and (leg.get("oddsQuote") or {}).get("source") == "API-Sports":
                # событие отобрано по котировке API-Sports (до переключения вида спорта на Flashscore):
                # перепроверяется у того же поставщика — у Flashscore может не быть этого рынка
                # (хоккей «победа с учётом овертайма»), и событие было бы ошибочно снято
                client = _legacy_client(adhoc, leg["sport"], settings, db)
            if client is None and settings.flashscore_for(leg["sport"]):
                new_leg, note = _recheck_leg_flashscore(db, match, leg, settings, now)
            elif client is None:
                continue
            else:
                new_leg, note = _recheck_leg(db, client, match, leg, settings, now)
            checked_before = (new_leg.get("precheck") or {}).get("checkedAt")
            if new_leg.get("recheckedAt") and new_leg.get("status") != "cancelled" and settings.recheck_news:
                fresh = _fresh_news(db, settings, match, new_leg, now)
                if fresh:
                    note = f"{note} Перед матчем: {' '.join(fresh)}".strip()
                    news[leg["matchId"]] = fresh
            if new_leg.get("recheckedAt"):
                news_ok = (new_leg.get("precheck") or {}).get("checkedAt") != checked_before
                reviewed[i] = (news_ok, match.sport)
            payload["legs"][i] = new_leg
            for stage in payload["verificationStages"]:
                if stage["id"] == f"st-recheck-{leg['matchId']}":
                    stage["note"] = note
                    if new_leg.get("recheckedAt"):
                        stage["status"], stage["completedAt"] = "completed", _iso(now)
            if new_leg.get("recheckedAt"):
                update_match_prediction(db, match, new_leg, "recheck", now)
            changed_any = True
            reasons.append(f"{leg['participantA']} — {leg['participantB']}: {note}")
            done += 1
        if not changed_any:
            continue
        book_notes = rebalance_bookmaker(payload["legs"], settings, now)
        reasons += book_notes
        # анализ — после выбора конторы (кэф мог смениться) и со свежими мнениями; сравнение — с кэфами сборки
        base = build_base(report.versions)
        base_legs = {leg["matchId"]: leg for leg in base["legs"]}
        refresh_experts(db, settings, payload["legs"])
        for i, (news_ok, sport) in reviewed.items():
            leg = payload["legs"][i]
            leg["prematch"] = prematch_review(base_legs[leg["matchId"]], leg, news_ok, sport, now)
            if against := experts_against(leg):
                news.setdefault(leg["matchId"], []).append(f"{EXPERTS}{against}.")
        from app.services import rationale

        rationale.attach(db, payload["legs"])  # обоснование по свежим данным (кэфы, составы, форма)
        status_before = latest.status
        new_payload = express_payload(
            report.id, report.title, report.date, payload["legs"], now, payload["verificationStages"],
            payload["changeHistory"] + [{
                "id": f"{report.id}-v{latest.version + 1}", "changedAt": _iso(now), "title": "Повторная проверка",
                "reason": " ".join(reasons),
                "previousValue": f"Общий кэф {float(latest.total_odds):.2f} · {status_before}",
                "newValue": f"Общий кэф {float(total_odds([Decimal(str(l['odds'])) for l in payload['legs']])):.2f}",
            }],
            extra_limitations=_total_odds_warning(payload["legs"], settings, payload),
        )
        for key in CARRY_KEYS:
            if key in payload and key not in new_payload:
                new_payload[key] = payload[key]
        version = save_version(db, report, new_payload, now, " ".join(reasons))
        db.commit()
        doubts = [leg for i, leg in enumerate(payload["legs"]) if i in reviewed and leg_doubt(leg)]
        options = _replacement_options(db, settings, report.id, doubts[0]["matchId"], now) if doubts else None
        alive = [leg for leg in payload["legs"] if leg.get("status") != "cancelled"]
        if (not report.id.startswith("my-") and "prematchShadow" not in new_payload and len(alive) == len(payload["legs"])
                and all(leg.get("recheckedAt") for leg in alive)):
            new_payload = {**new_payload, "prematchShadow": prematch_shadow(alive, options)}
            version.payload = new_payload  # версия только что создана в этом же проходе
        has_options = bool((options or {}).get("options"))
        _notify(db, settings, f"recheck:{report.id}:v{version.version}", "recheckReady",
                messages.rechecked(report, base, new_payload, settings.timezone_default, news,
                                   book_notes + _total_odds_warning(payload["legs"], settings, payload),
                                   replace=(doubts[0], has_options) if options is not None else None),
                link=replace_link(settings.webapp_url, report.id, doubts[0]["matchId"]) if has_options else None)
    db.commit()
    return done


# Поля отчёта, которых нет в express_payload и которые переходят в новую версию
CARRY_KEYS = ("rejectedCandidates", "custom", "aiExplanation", "buildMinTotal", "shadow", "replacedMatchIds",
              "prematchShadow")


def _replacement_options(db: Session, settings: Settings, report_id: str, match_id: str, now: datetime) -> dict[str, Any] | None:
    """Варианты замены сомнительного события; None — заменить уже нельзя (матч начался) или подбор не удался."""
    from app.services.replace_leg import ReplaceError, alternatives

    try:
        return alternatives(db, settings, report_id, match_id, now)
    except ReplaceError:
        return None
    except Exception:  # noqa: BLE001 — без вариантов сообщение уходит как раньше
        logger.exception("Варианты замены для %s не подобраны", report_id)
        return None


def replace_link(webapp_url: str, report_id: str, match_id: str) -> str:
    """Адрес приложения, который сразу открывает варианты замены события."""
    from urllib.parse import urlencode, urlsplit, urlunsplit

    parts = urlsplit(webapp_url)
    query = "&".join(q for q in (parts.query, urlencode({"replace": report_id, "leg": match_id})) if q)
    return urlunsplit(parts._replace(query=query))


def _total_odds_warning(legs: list[dict[str, Any]], settings: Settings, payload: dict[str, Any] | None = None) -> list[str]:
    """Общий кэф ниже минимума: у своего экспресса — свой минимум (minTotal, от 2.0), у бота — EXPRESS_MIN_TOTAL_ODDS;
    у экспресса бота, собранного по запасному порогу (2.50), — тот же запас ниже него (2.40)."""
    own = (((payload or {}).get("custom") or {}).get("params") or {}).get("minTotal")
    minimum = float(own) if own else settings.express_min_total_odds
    built = (payload or {}).get("buildMinTotal")
    main = max(settings.express_min_total_odds, settings.express_build_min_total_odds)
    if not own and built and float(built) < main:
        minimum = round(float(built) - (main - settings.express_min_total_odds), 2)
    total = total_odds([Decimal(str(leg["odds"])) for leg in legs if leg["status"] != "cancelled"])
    if total < Decimal(str(minimum)):
        return [f"После проверки общий коэффициент {total:.2f} ниже {minimum:.2f}."]
    return []


def refresh_express_odds(db: Session, settings: Settings, report: ExpressReport, now: datetime) -> tuple[bool, list[str]]:
    """Ручное обновление на вкладке «Экспрессы»: свежие кэфы трёх контор по событиям, которые ещё не начались,
    общий кэф у каждой конторы и переход всего экспресса к конторе с наибольшим (пока ни один матч не начался).
    Не отменяет события и не заменяет повторную проверку. Новая версия — только если кэфы или их время изменились."""
    latest = report.versions[-1]
    payload = copy.deepcopy(latest.payload)
    legs = payload["legs"]
    before = [(leg["odds"], (leg.get("oddsQuote") or {}).get("bookmaker"),
               sorted((e["bookmaker"], e["odds"]) for e in leg.get("oddsCompare") or [])) for leg in legs]
    touched = False
    for leg in legs:
        if leg["status"] == "cancelled" or _start(leg) <= now or "selection" not in leg:
            continue
        match = db.get(Match, leg["matchId"])
        if match is None:
            continue
        offers, own = _offers(db, match, leg["selection"], settings)
        if not offers and own is None:
            continue
        leg["oddsCompare"] = _compare_entries(offers or [own])
        leg["marketNow"] = market_now(db, match.id, leg["selection"], now)
        touched = True
        if own is None:
            leg["bookmakerMissing"] = True
            continue
        leg.pop("bookmakerMissing", None)
        leg["odds"] = float(own.value)
        leg["oddsQuote"] = {**leg["oddsQuote"], "fetchedAt": _iso(_utc(own.fetched_at))}
    if not touched:
        return False, []
    notes = rebalance_bookmaker(legs, settings, now, cancel=False)
    refresh_experts(db, settings, legs)
    from app.services import rationale

    rationale.attach(db, legs)
    after = [(leg["odds"], (leg.get("oddsQuote") or {}).get("bookmaker"),
              sorted((e["bookmaker"], e["odds"]) for e in leg.get("oddsCompare") or [])) for leg in legs]
    history = payload["changeHistory"]
    if after != before:
        history = history + [{
            "id": f"{report.id}-v{latest.version + 1}", "changedAt": _iso(now), "title": "Обновление коэффициентов",
            "reason": " ".join(notes) or "Коэффициенты обновлены вручную.",
            "previousValue": f"Общий кэф {float(latest.total_odds):.2f}",
            "newValue": f"Общий кэф {float(total_odds([Decimal(str(l['odds'])) for l in legs if l['status'] != 'cancelled'])):.2f}",
        }]
    new_payload = express_payload(report.id, report.title, report.date, legs, now, payload["verificationStages"], history,
                                  extra_limitations=_total_odds_warning(legs, settings, payload))
    for key in CARRY_KEYS:
        if key in payload and key not in new_payload:
            new_payload[key] = payload[key]
    save_version(db, report, new_payload, now, "Обновление коэффициентов" if after != before else None)
    for leg, was in zip(legs, before):
        if (leg["odds"], (leg.get("oddsQuote") or {}).get("bookmaker")) != was[:2] and (m := db.get(Match, leg["matchId"])):
            pred = dict(m.payload.get("prediction") or {})
            if pred.get("outcomeText") == leg["outcomeText"]:
                pred.update(odds=leg["odds"], bookmaker=leg["oddsQuote"]["bookmaker"])
                m.payload = {**m.payload, "prediction": pred}
    return after != before, notes


# --- расчёт результата ---------------------------------------------------------


def _score(match: Match, period: str) -> tuple[int, int] | None:
    p = match.payload
    periods = {x["label"]: x for x in p.get("periodScores") or []}
    if period == "regular_time":
        if match.sport == "football":
            ft = periods.get("Основное время")
            return (int(ft["home"]), int(ft["away"])) if ft else None
        if match.sport in ("hockey", "basketball"):
            labels = (("1-й период", "2-й период", "3-й период") if match.sport == "hockey"
                      else ("1-я четверть", "2-я четверть", "3-я четверть", "4-я четверть"))
            parts = [periods.get(k) for k in labels]
            if any(x is None or x["home"] is None for x in parts):
                return None
            return sum(int(x["home"]) for x in parts), sum(int(x["away"]) for x in parts)  # type: ignore[index]
    if period == "match_games":  # теннис: сумма геймов по сетам
        sets = [x for k, x in periods.items() if k.endswith("сет") and x["home"] is not None and x["away"] is not None]
        return (sum(int(x["home"]) for x in sets), sum(int(x["away"]) for x in sets)) if sets else None
    if period == "match_points":
        sets = [x for k, x in periods.items() if k.endswith("партия") and x["home"] is not None]
        return (sum(int(x["home"]) for x in sets), sum(int(x["away"]) for x in sets)) if sets else None
    if p.get("score") and ":" in p["score"]:
        h, a = p["score"].split(":", 1)
        return int(h), int(a)
    return None


def settle_selection(market: str, side: str, line: Decimal | None, home: int, away: int) -> str:
    def cmp(x: Decimal) -> str:
        return "won" if x > 0 else ("lost" if x < 0 else "refund")

    if market == "win":
        diff = home - away
        if side == "home":
            return "won" if diff > 0 else "lost"
        if side == "away":
            return "won" if diff < 0 else "lost"
        return "won" if diff == 0 else "lost"
    if market == "btts":
        return "won" if (home > 0 and away > 0) == (side == "yes") else "lost"
    assert line is not None
    if market == "total":
        return cmp(Decimal(home + away) - line) if side == "over" else cmp(line - Decimal(home + away))
    if market == "handicap":
        return cmp(Decimal(home) + line - away) if side == "home" else cmp(Decimal(away) + line - home)
    team, direction = side.split("_")
    value = Decimal(home if team == "home" else away)
    return cmp(value - line) if direction == "over" else cmp(line - value)


def _provider_settled(db: Session | None, match: Match, sel: dict[str, Any]) -> str | None:
    """Теннис: итог котировки — как рассчитал Flashscore (решение пользователя 01.12.2026; покрывает отказ)."""
    if db is None or match.sport != "tennis":
        return None
    from app.services import flashscore_sync as fs
    from app.services.flashscore_odds import provider_result

    fm = fs.linked_fm(db, match)
    return provider_result(db, fm, sel) if fm is not None else None


def _provider_result_any(db: Session | None, match: Match, sel: dict[str, Any]) -> str | None:
    if db is None:
        return None
    from app.services import flashscore_sync as fs
    from app.services.flashscore_odds import provider_result

    fm = fs.linked_fm(db, match)
    return provider_result(db, fm, sel) if fm is not None else None


def leg_result(match: Match, leg: dict[str, Any], db: Session | None = None) -> tuple[str, str]:
    """(статус результата, фактический счёт). pending — результат ещё не получен."""
    if leg["status"] == "cancelled" or match.status == "cancelled":
        return "cancelled", "Отменён"
    if match.status == "postponed":
        return "pending", "Перенесён"
    if match.status != "finished":
        return "pending", "—"
    sel = leg["selection"]
    settled = _provider_settled(db, match, sel)
    if settled is not None:
        return settled, (match.payload.get("score") or "—") + ""
    if match.sport == "tennis" and (match.payload.get("provider") or {}).get("resultType") not in (None, "", "completed"):
        return "pending", "Отказ/неявка — ждём расчёт источника"
    score = _score(match, sel["period"])
    if score is None:
        # нет данных для своего расчёта (например, очков по партиям) — итог, как рассчитала контора у источника
        settled = _provider_result_any(db, match, sel)
        if settled is not None:
            return settled, (match.payload.get("score") or "—") + ""
        return "pending", "Нет данных по периоду"
    line = Decimal(sel["line"]) if sel["line"] is not None else None
    return settle_selection(sel["market"], sel["side"], line, *score), f"{score[0]}:{score[1]}"


def express_result(statuses: list[str]) -> str:
    if any(s == "lost" for s in statuses):
        return "lost"
    if any(s == "pending" for s in statuses):
        return "pending"
    if all(s in ("refund", "cancelled") for s in statuses):
        return "refund"
    return "won"


def settle(db: Session, settings: Settings, now: datetime | None = None) -> int:
    """Фактический результат по завершённым матчам. Неуспешные не удаляются, прошлое не правится:
    запись дополняется только при переходе из «ожидается» в итоговый статус. Исключение — досрочный итог
    (early: матч ещё шёл, исход уже решён): после матча он сверяется с официальным и при расхождении исправляется."""
    from app.services.early_result import early_result

    now = now or utcnow()
    updated = 0
    for report in _active_reports(db):
        first, last = report.versions[0].payload, report.versions[-1].payload
        first_legs = {leg["matchId"]: leg for leg in first["legs"]}
        hist_legs, statuses = [], []
        for leg in last["legs"]:
            match = db.get(Match, leg["matchId"])
            if match is None:
                continue
            status, actual = leg_result(match, leg, db)
            event_id = f"he-{report.id}-{leg['matchId']}"
            row = db.get(HistoryEvent, event_id)
            early = False
            if status == "pending":
                if row is not None and (row.payload or {}).get("early"):
                    status, actual, early = row.status, row.payload["actualScore"], True  # уже решено, ждём официальный
                elif (found := early_result(match, leg["selection"], now)) is not None:
                    (status, actual), early = found, True
            statuses.append(status)
            initial = first_legs.get(leg["matchId"], leg)
            item = {
                "matchId": leg["matchId"], "sport": leg["sport"], "countryCode": leg.get("countryCode"),
                "competitionId": leg["competitionId"], "tournament": leg["tournament"], "country": leg.get("country"), "leagueLogoUrl": leg.get("leagueLogoUrl"),
                "participantA": leg["participantA"], "participantB": leg["participantB"],
                "participantALogoUrl": leg.get("participantALogoUrl"), "participantBLogoUrl": leg.get("participantBLogoUrl"),
                "outcomeText": leg["outcomeText"], "odds": leg["odds"], "actualScore": actual, "status": status,
                "startTimeIso": leg.get("startTimeIso"),
                "previousOutcomeText": initial["outcomeText"] if initial["outcomeText"] != leg["outcomeText"] else None,
                "previousOdds": initial["odds"] if initial["odds"] != leg["odds"] else None,
                "changeReason": leg.get("changeReason"),
                **({"early": True} if early else {}),
            }
            hist_legs.append(item)
            confirmed = row is not None and bool((row.payload or {}).get("early")) and not early
            if confirmed and row.status != status:
                logger.warning("Досрочный итог исправлен: %s %s → %s (%s)", event_id, row.status, status, actual)
                _notify(db, settings, f"leg-corrected:{report.id}:{leg['matchId']}", "matchFinished",
                        messages.leg_corrected(report, leg, status, actual))
            if row is None or confirmed or (row.status == "pending" and status != "pending"):
                data = {**item, "id": event_id, "date": report.date, "outcomeType": leg["outcomeType"],
                        "gamePeriod": leg["gamePeriod"], "isDemo": False,
                        "resultSource": source_label((match.payload.get("provider") or {}).get("name") or "api-sports")}
                if row is None:
                    db.add(HistoryEvent(id=event_id, date=report.date, sport=leg["sport"], status=status, is_demo=False, payload=data))
                else:
                    row.status, row.payload = status, data
                updated += 1
        # события, которых в последней версии нет (экспресс пересобран), — убрать из истории, пока не рассчитаны
        current = {f"he-{report.id}-{leg['matchId']}" for leg in last["legs"]}
        for stale in db.scalars(select(HistoryEvent).where(HistoryEvent.id.like(f"he-{report.id}-%"),
                                                           HistoryEvent.status == "pending")):
            if stale.id not in current:
                db.delete(stale)
                updated += 1
        overall = express_result(statuses)
        hid = f"hx-{report.id}"
        row = db.get(HistoryExpress, hid)
        data = {"id": hid, "title": report.title, "date": report.date, "totalOdds": last["totalOdds"],
                "bookmaker": last.get("bookmaker"), "bookmakerTotals": last.get("bookmakerTotals"), "status": overall,
                "note": f"Методика {last.get('method', '')}. Версий отчёта: {len(report.versions)}.", "legs": hist_legs, "isDemo": False,
                "custom": report.id.startswith("my-")}
        if row is None:
            db.add(HistoryExpress(id=hid, date=report.date, status=overall, is_demo=False, payload=data))
            updated += 1
        elif row.status == "pending":
            if overall != "pending" or row.payload != data:
                row.status, row.payload = overall, data
                updated += 1
        else:
            # Экспресс уже решён (обычно проигрыш по первому событию): события, рассчитанные позже, дописываются в
            # карточку — итог экспресса и прочие поля не меняются (13.12.2026: 39 рассчитанных событий в 28
            # карточках «Истории» оставались «ожидается», экран показывал их идущими)
            # Досрочный итог события, подтверждённый или исправленный после матча, тоже дописывается.
            done = {it["matchId"]: it for it in hist_legs if it["status"] != "pending"}
            legs_old = list(row.payload.get("legs") or [])
            changed = reopened = False
            for i, it in enumerate(legs_old):
                new = done.get(it.get("matchId"))
                if new is not None and (it.get("status") == "pending" or (it.get("early") and not new.get("early"))):
                    legs_old[i] = {**{k: v for k, v in it.items() if k != "early"}, "status": new["status"],
                                   "actualScore": new["actualScore"], **({"early": True} if new.get("early") else {})}
                    changed = True
                    reopened = reopened or (bool(it.get("early")) and it["status"] != new["status"])
            if changed:
                row.payload = {**row.payload, "legs": legs_old}
                if reopened:  # официальный итог события разошёлся с досрочным — пересчитать экспресс
                    row.status = express_result([it["status"] for it in legs_old])
                    row.payload = {**row.payload, "status": row.status}
                updated += 1
    db.commit()
    return updated


# --- уведомления ---------------------------------------------------------------


def _notify(db: Session, settings: Settings, key: str, flag: str, text: str, link: str | None = None) -> None:
    from app.services.access import allowed_ids

    allowed = allowed_ids(db, settings)
    for user in db.scalars(select(User)):
        if user.telegram_id not in allowed:
            continue
        prefs = (db.get(UserSettings, user.id).data if db.get(UserSettings, user.id) else {}).get("notifications", {})
        if prefs.get(flag, True):
            notifications.enqueue(db, key=f"{key}:{user.telegram_id}", telegram_id=user.telegram_id, text=text, deep_link=link or settings.webapp_url)


LINEUP_NOTIFY_WINDOW = timedelta(hours=3)


def notify_lineups(db: Session, settings: Settings, now: datetime | None = None) -> int:
    """Уведомление «вышел официальный состав» по событиям экспрессов (ТЗ, раздел 11; переключатель
    «lineupsConfirmed» в настройках). Один раз на событие: идемпотентный ключ outbox."""
    from zoneinfo import ZoneInfo

    from app.services import flashscore_sync as fs
    from app.services.flashscore_network import official_lineups

    now = now or utcnow()
    tz = ZoneInfo(settings.timezone_default)
    sent = 0
    for report in _active_reports(db):
        for leg in report.versions[-1].payload["legs"]:
            if leg.get("status") == "cancelled" or leg.get("sport") not in ("football", "hockey", "basketball"):
                continue
            start = _start(leg)
            if not (now < start <= now + LINEUP_NOTIFY_WINDOW):
                continue
            match = db.get(Match, leg["matchId"])
            fm = fs.linked_fm(db, match) if match is not None else None
            if fm is None or not official_lineups(db, fm):
                continue
            miss = (fm.details or {}).get("missing") or {}
            absent = [p.get("name") for side in ("home", "away") for p in miss.get(side, []) if p.get("group") == "missing"]
            text = messages.lineup(report, leg, settings.timezone_default, [a for a in absent if a])
            before = db.scalar(select(func.count()).select_from(NotificationOutbox))
            _notify(db, settings, f"lineup:{report.id}:{leg['matchId']}", "lineupsConfirmed", text)
            sent += (db.scalar(select(func.count()).select_from(NotificationOutbox)) or 0) - (before or 0)
    return sent


def notify_built(db: Session, settings: Settings, reports: list[ExpressReport]) -> None:
    for report in reports:
        p = report.versions[-1].payload
        first = min((_start(leg) for leg in p["legs"]), default=None)
        recheck_at = _iso(first - timedelta(minutes=settings.recheck_minutes)) if first else None
        # номер версии в базе уникален: экспресс, собранный на месте удалённого (тот же id), тоже оповещается
        key = f"prelim:{report.id}:r{report.versions[-1].id}"
        _notify(db, settings, key, "preliminaryReady",
                messages.built(report, p, settings.timezone_default, recheck_at))


EVENT_NOTIFY_WINDOW = timedelta(hours=12)  # старые матчи и экспрессы не оповещаются (в т. ч. при первом запуске)
RESULT_WORD = {"won": "✅ Прошло", "lost": "❌ Не прошло", "refund": "↩️ Возврат", "cancelled": "⛔ Отменено"}


def notify_match_events(db: Session, settings: Settings, now: datetime | None = None) -> int:
    """Матч из экспресса начался; матч завершён (итог события со счётом); экспресс решён целиком.
    Переключатели matchStarted / matchFinished / expressFinished. Один раз на событие (ключи outbox)."""
    from zoneinfo import ZoneInfo

    now = now or utcnow()
    tz = ZoneInfo(settings.timezone_default)
    before = db.scalar(select(func.count()).select_from(NotificationOutbox)) or 0
    started: dict[str, list[tuple[ExpressReport, dict[str, Any]]]] = {}
    for report in _active_reports(db):
        legs = report.versions[-1].payload["legs"]
        if not legs:
            continue
        for leg in legs:
            if leg.get("status") == "cancelled":
                continue
            start = _start(leg)
            if start <= now <= start + EVENT_NOTIFY_WINDOW:
                started.setdefault(leg["matchId"], []).append((report, leg))
                he = db.get(HistoryEvent, f"he-{report.id}-{leg['matchId']}")
                if he is not None and he.status in RESULT_WORD:
                    score = (he.payload or {}).get("actualScore") or ""
                    _notify(db, settings, f"leg-result:{report.id}:{leg['matchId']}", "matchFinished",
                            messages.leg_result(report, leg, he.status, score, bool((he.payload or {}).get("early"))))
        last_start = max(_start(leg) for leg in legs)
        hx = db.get(HistoryExpress, f"hx-{report.id}")
        if hx is not None and hx.status in ("won", "lost", "refund") and now - last_start <= EVENT_NOTIFY_WINDOW * 2:
            p = report.versions[-1].payload
            rows = []
            for leg in legs:
                he = db.get(HistoryEvent, f"he-{report.id}-{leg['matchId']}")
                rows.append((leg, he.status if he else leg.get("status", ""), ((he.payload or {}).get("actualScore") or "") if he else ""))
            # после исправления досрочного итога — новое сообщение (статус в ключе), старые ключи не меняются
            key = f"express-result:{report.id}"
            earlier = db.scalar(select(NotificationOutbox).where(NotificationOutbox.idempotency_key.like(f"leg-corrected:{report.id}:%")).limit(1))
            if earlier is not None:
                key = f"{key}:{hx.status}"
            _notify(db, settings, key, "expressFinished",
                    messages.express_result(report, p, hx.status, rows))
    for match_id, items in started.items():
        match = db.get(Match, match_id)
        if match is None:
            continue
        report, leg = items[0]
        start = _start(leg)
        if now - start > timedelta(minutes=30):
            continue  # о начале сообщаем только в первые 30 минут, а не задним числом
        _notify(db, settings, f"match-start:{match_id}", "matchStarted", messages.started(leg, items))
    db.commit()
    return (db.scalar(select(func.count()).select_from(NotificationOutbox)) or 0) - before
