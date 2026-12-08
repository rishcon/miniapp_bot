"""Мнения экспертов (этап 2 ТЗ, раздел 7): сбор прогнозов с открытых сайтов, привязка к матчам SPORTIQ,
расчёт итогов, сводка в карточке матча и доводы «за/против» для описания экспресса.

На выбор исхода не влияет: сначала накапливается проверка точности (`stats`, CLI `experts-stats`). Большинство
авторов на этих сайтах — любители с отрицательным ROI (08.12.2026: stavka.tv — 149 из 150 «капперы»,
bookmaker-ratings — 65 из 75 «новички»), поэтому «большинство за» само по себе ничего не доказывает.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExpertTip, Match, SyncRun, utcnow
from app.providers.experts import PROVIDER, ExpertsBlocked, ExpertsBudget, ExpertsClient, Tip, parse_pick

log = logging.getLogger(__name__)
SPORTS = ("football", "hockey", "basketball", "volleyball", "tennis")
AHEAD = timedelta(hours=72)  # прогнозы на матчи не дальше 3 суток
BEHIND = timedelta(hours=3)  # и не начавшиеся больше 3 ч назад (опубликованные перед самым началом)
TEXT_LIMIT = 4000
CARD_TIPS = 12


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def requests_today(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.coalesce(func.sum(SyncRun.requests_made), 0)).where(
        SyncRun.provider == PROVIDER, SyncRun.started_at >= start)) or 0)


# --- сбор ---------------------------------------------------------------------------------------------------


def _keep(tip: Tip, now: datetime) -> bool:
    return (tip.start is not None and now - BEHIND <= tip.start <= now + AHEAD
            and (tip.sport is None or tip.sport in SPORTS) and bool(tip.pick_raw))


def _upsert(db: Session, tip: Tip, now: datetime) -> bool:
    """True — новый прогноз."""
    row = db.scalar(select(ExpertTip).where(ExpertTip.site == tip.site, ExpertTip.external_id == tip.external_id))
    sel = tip.selection if tip.selection is not None else parse_pick(tip.pick_raw, tip.home, tip.away, tip.sport, tip.market_raw)
    fields = dict(sport=tip.sport, home=tip.home[:200], away=tip.away[:200], tournament=(tip.tournament or "")[:200],
                  start_time=tip.start, author=(tip.author or "")[:120], author_role=(tip.author_role or "")[:40],
                  author_stats=tip.author_stats or {}, pick_raw=tip.pick_raw[:300], selection=sel, odds=tip.odds,
                  text=(tip.text or "")[:TEXT_LIMIT], url=(tip.url or "")[:500], published_at=tip.published_at)
    if row is None:
        db.add(ExpertTip(site=tip.site, external_id=tip.external_id[:160], created_at=now, updated_at=now, **fields))
        return True
    changed = any(getattr(row, k) != v for k, v in fields.items() if k not in ("start_time", "published_at"))
    if row.start_time != tip.start and tip.start is not None and row.match_id is None:
        changed = True
    if changed:
        if row.selection != sel and row.result != "pending":
            row.result, row.settled_at = "pending", None  # ставка изменилась — рассчитать заново
        for k, v in fields.items():
            setattr(row, k, v)
        row.updated_at = now
    return False


def collect(db: Session, settings: Settings, now: datetime | None = None, client: ExpertsClient | None = None) -> SyncRun:
    """Цикл: прогнозы со всех сайтов → expert_tips, привязка к матчам, расчёт, сводки в карточках."""
    now = now or utcnow()
    run = SyncRun(provider=PROVIDER, sport="all", kind="experts_cycle", params={}, requests_made=0)
    db.add(run)
    db.commit()
    left = settings.experts_daily_request_limit - requests_today(db, now)
    if client is None and left <= 0:
        run.status, run.error, run.finished_at = "skipped", "исчерпан суточный лимит запросов", utcnow()
        db.commit()
        return run
    own = client is None
    client = client or ExpertsClient(interval_sec=settings.experts_request_interval_sec, max_requests=min(left, 60))
    sites: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str]] = set()
    try:
        for site, pages in settings.experts_site_pages.items():
            info = sites.setdefault(site, {"fetched": 0, "kept": 0, "new": 0})
            try:
                for tip in client.fetch(site, now, pages):
                    info["fetched"] += 1
                    if not _keep(tip, now):
                        continue
                    if (tip.site, tip.external_id) in seen:  # лента сдвинулась между страницами — тот же прогноз
                        continue
                    seen.add((tip.site, tip.external_id))
                    info["kept"] += 1
                    info["new"] += int(_upsert(db, tip, now))
                db.commit()
            except ExpertsBudget:
                info["error"] = "лимит запросов цикла"
                break
            except (ExpertsBlocked, httpx.HTTPError, ValueError, KeyError, SQLAlchemyError) as exc:  # сайт недоступен/сменил формат
                log.warning("Эксперты %s: %s", site, exc)
                info["error"] = str(exc)[:200]
                db.rollback()
        db.commit()
        linked = link(db, now)
        settled = settle(db, now)
        cards = refresh_cards(db, now)
        run.status = "ok" if any("error" not in v for v in sites.values()) else "error"
        run.details = {"sites": sites, "linked": linked, "settled": settled, "cards": cards}
        run.items_received = sum(v["fetched"] for v in sites.values())
        run.items_saved = sum(v["kept"] for v in sites.values())
        run.error = "; ".join(f"{k}: {v['error']}" for k, v in sites.items() if v.get("error"))[:500] or None
    finally:
        run.requests_made = client.requests
        if own:
            client.close()
    run.finished_at = utcnow()
    _source_status(db, run)
    db.commit()
    return run


def _source_status(db: Session, run: SyncRun) -> None:
    from app.models import DataSource

    src = db.get(DataSource, PROVIDER) or DataSource(id=PROVIDER, name="Мнения экспертов", scope="", status="offline")
    db.add(src)
    sites = (run.details or {}).get("sites") or {}
    ok = [k for k, v in sites.items() if "error" not in v]
    src.status = "online" if run.status == "ok" and len(ok) == len(sites) else ("degraded" if ok else "offline")
    src.scope = f"Прогнозы экспертов и капперов: сайтов {len(ok)} из {len(sites)}; на выбор исхода не влияют"
    if ok:
        src.last_sync = run.finished_at


# --- привязка к матчам -------------------------------------------------------------------------------------------


def link(db: Session, now: datetime | None = None) -> int:
    """Непривязанные прогнозы → матчи SPORTIQ (время ±3 ч и обе команды; затем то же время ±15 мин и одна команда точно)."""
    from app.services.olimpbet_sync import find_match

    now = now or utcnow()
    rows = db.scalars(select(ExpertTip).where(ExpertTip.match_id.is_(None), ExpertTip.start_time >= now - timedelta(hours=12),
                                              ExpertTip.start_time <= now + AHEAD)).all()
    done = 0
    cache: dict[tuple, str | None] = {}
    for tip in rows:
        start = _utc(tip.start_time)
        key = (tip.sport, start, tip.home, tip.away)
        if key not in cache:
            found = None
            for sport in ([tip.sport] if tip.sport else SPORTS):
                for loose in (False, True):
                    found = find_match(db, sport, start, tip.home, tip.away, loose=loose)
                    if found is not None:
                        break
                if found is not None:
                    break
            cache[key] = None if found is None or found[1] else found[0].id  # обратный порядок команд — не берём
        if cache[key]:
            tip.match_id = cache[key]
            done += 1
    db.commit()
    return done


# --- расчёт --------------------------------------------------------------------------------------------------------


def tip_result(match: Match, sel: dict[str, Any] | None, db: Session | None = None) -> str:
    """won | lost | refund | void | pending."""
    from app.services.lifecycle import _score, leg_result

    if match.status == "cancelled":
        return "void"
    if match.status != "finished":
        return "pending"
    if not sel:
        return "void"
    if sel["market"] in ("win", "total", "handicap", "individual_total"):
        status, _ = leg_result(match, {"status": "active", "selection": sel}, db)
        return {"cancelled": "void"}.get(status, status)
    score = _score(match, sel["period"])
    if score is None:
        return "pending"
    h, a = score
    if sel["market"] == "double":
        ok = {"home_draw": h >= a, "draw_away": a >= h, "home_away": h != a}.get(sel["side"])
        return "void" if ok is None else ("won" if ok else "lost")
    if sel["market"] == "btts":
        both = h > 0 and a > 0
        return "won" if both == (sel["side"] == "yes") else "lost"
    return "void"


def settle(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    rows = db.execute(select(ExpertTip, Match).join(Match, Match.id == ExpertTip.match_id).where(
        ExpertTip.result == "pending", Match.status.in_(("finished", "cancelled")))).all()
    done = 0
    for tip, match in rows:
        res = tip_result(match, tip.selection, db)
        if res != "pending":
            tip.result, tip.settled_at = res, now
            done += 1
    db.commit()
    return done


# --- сводка в карточке ---------------------------------------------------------------------------------------------


def direction(sel: dict[str, Any] | None) -> str | None:
    """На чью сторону ставка: home | away | draw | over | under (для сравнения прогнозов одного матча)."""
    if not sel:
        return None
    market, side = sel.get("market"), sel.get("side")
    if market in ("win", "handicap"):
        return side if side in ("home", "away", "draw") else None
    if market == "double":
        return {"home_draw": "home", "draw_away": "away"}.get(side)
    if market == "total":
        return side if side in ("over", "under") else None
    if market == "individual_total" and side:
        team, dirn = side.split("_")
        return team if dirn == "over" else ("away" if team == "home" else "home")
    return None


FAMILY = {"home": ("home", "away", "draw"), "away": ("home", "away", "draw"), "draw": ("home", "away", "draw"),
          "over": ("over", "under"), "under": ("over", "under")}


def pick_text(sel: dict[str, Any] | None, raw: str, home: str, away: str, sport: str | None) -> str:
    from app.services.express import outcome_text

    if not sel:
        return raw
    line = Decimal(sel["line"]) if sel.get("line") not in (None, "") else None
    if sel["market"] == "double":
        return {"home_draw": f"{home} не проиграет", "draw_away": f"{away} не проиграет",
                "home_away": "Без ничьей"}.get(sel["side"], raw)
    if sel["market"] == "btts":
        return "Обе забьют — да" if sel["side"] == "yes" else "Обе забьют — нет"
    try:
        return outcome_text(sel["market"], sel["period"], sel["side"], line, home, away, sport or "")
    except (KeyError, ValueError, AssertionError):
        return raw


def author_line(tip: ExpertTip) -> str:
    st = tip.author_stats or {}
    parts = []
    if st.get("wins") is not None and st.get("losses") is not None:
        parts.append(f"{st['wins']}–{st.get('returns', 0)}–{st['losses']}")
    if st.get("roi") is not None:
        parts.append(f"ROI {st['roi']:+.1f}%".replace(".", ","))
    if st.get("monthProfitPct") is not None:
        parts.append(f"за месяц {st['monthProfitPct']:+.0f}%")
    return " · ".join(parts)


def snippet(text: str, limit: int = 240) -> str:
    """Начало текста по границе предложения."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: end + 1] if end > limit * 0.4 else cut.rsplit(" ", 1)[0] + "…").strip()


def _rank(tip: ExpertTip) -> tuple:
    expert = tip.author_role in ("expert", "redaction", "forecaster")
    has_text = len(tip.text or "") >= 120
    return (expert, has_text, _utc(tip.published_at) or datetime.min.replace(tzinfo=timezone.utc))


def summary(db: Session, match: Match) -> dict[str, Any] | None:
    rows = db.scalars(select(ExpertTip).where(ExpertTip.match_id == match.id)).all()
    ai = next((t for t in rows if t.site == "ai"), None)
    tips = [t for t in rows if t.site != "ai"]
    if not tips:
        return None
    p = match.payload or {}
    home, away = p.get("participantA") or tips[0].home, p.get("participantB") or tips[0].away
    counts = Counter(d for t in tips if (d := direction(t.selection)))
    labels = {"home": f"За {home}", "away": f"За {away}", "draw": "Ничья", "over": "Тотал больше", "under": "Тотал меньше"}
    groups = [{"key": k, "label": labels[k], "count": n} for k, n in counts.most_common()]
    ordered = sorted(tips, key=_rank, reverse=True)
    out = [{"author": t.author or "Автор", "role": t.author_role, "stats": author_line(t),
            "pick": pick_text(t.selection, t.pick_raw, home, away, match.sport),
            "odds": float(t.odds) if t.odds is not None else None, "direction": direction(t.selection),
            "text": snippet(t.text, 600), "url": t.url, "result": t.result,
            "publishedAt": _utc(t.published_at).isoformat() if t.published_at else None} for t in ordered[:CARD_TIPS]]
    block: dict[str, Any] = {"count": len(tips), "sites": len({t.site for t in tips}), "groups": groups, "tips": out,
                             "updatedAt": utcnow().isoformat()}
    if ai is not None:
        ex = ai.extra or {}
        block["ai"] = {"pick": pick_text(ai.selection, ai.pick_raw, home, away, match.sport), "direction": direction(ai.selection),
                       "summary": ai.text, "confidence": ex.get("confidence"), "for": ex.get("for") or [],
                       "against": ex.get("against") or [], "votes": ex.get("votes"), "result": ai.result,
                       "updatedAt": _utc(ai.updated_at).isoformat() if ai.updated_at else None}
    return block


def refresh_cards(db: Session, now: datetime | None = None) -> int:
    """Сводка экспертов в карточках предстоящих и недавно сыгранных матчей."""
    now = now or utcnow()
    ids = db.scalars(select(ExpertTip.match_id).where(ExpertTip.match_id.is_not(None),
                                                      ExpertTip.start_time >= now - timedelta(hours=36)).distinct()).all()
    n = 0
    for mid in ids:
        m = db.get(Match, mid)
        if m is None:
            continue
        block = summary(db, m)
        old = (m.payload or {}).get("experts") or {}

        def bare(x: dict[str, Any]) -> dict[str, Any]:
            return {k: ({kk: vv for kk, vv in v.items() if kk != "updatedAt"} if isinstance(v, dict) else v)
                    for k, v in x.items() if k != "updatedAt"}

        if block and bare(old) != bare(block):
            m.payload = {**(m.payload or {}), "experts": block}
            n += 1
    db.commit()
    return n


# --- доводы для обоснования экспресса --------------------------------------------------------------------------------


def leg_points(card: dict[str, Any], leg: dict[str, Any]) -> list[dict[str, str]]:
    """«Эксперты: 4 из 6 прогнозов — за …» и по одной цитате за и против. Нет прогнозов — пусто."""
    block = card.get("experts") or {}
    mine = direction(leg.get("selection"))
    if not block or mine is None:
        return []
    counts = {g["key"]: g["count"] for g in block.get("groups") or []}
    family = FAMILY[mine]
    support = counts.get(mine, 0)
    total = sum(counts.get(k, 0) for k in family)
    points: list[dict[str, str]] = []
    if total >= 2:
        fallback = {"home": f"за {card.get('participantA') or 'хозяев'}", "away": f"за {card.get('participantB') or 'гостей'}",
                    "draw": "ничья", "over": "тотал больше", "under": "тотал меньше"}[mine]
        label = next((g["label"] for g in block["groups"] if g["key"] == mine), "") or fallback
        stance = "for" if support * 2 > total else ("against" if support * 2 < total else "neutral")
        points.append({"kind": "experts", "stance": stance,
                       "text": f"Эксперты: {support} из {total} прогнозов "
                               f"{'на тотал' if mine in ('over', 'under') else 'на исход матча'} — {label[0].lower() + label[1:]}."})
    ai = block.get("ai") or {}
    if ai.get("pick") and ai.get("direction"):
        d = ai["direction"]
        stance = "for" if d == mine else ("against" if d in family else "neutral")
        points.append({"kind": "experts_ai", "stance": stance,
                       "text": f"Вывод ИИ по мнениям экспертов: {ai['pick']}. {snippet(ai.get('summary') or '', 260)}".strip()})
    for want, stance in ((lambda d: d == mine, "for"), (lambda d: d in family and d != mine, "against")):
        tip = next((t for t in block.get("tips") or [] if t.get("direction") and want(t["direction"])
                    and len(t.get("text") or "") >= 80), None)
        if tip:
            points.append({"kind": "expert", "stance": stance, "url": tip.get("url") or "",
                           "text": f"Мнение эксперта ({tip['pick']}): «{snippet(tip['text'], 220)}»"})
    return points


# --- проверка точности -------------------------------------------------------------------------------------------------


def stats(db: Session, since: datetime, min_tips: int = 5) -> dict[str, Any]:
    """Точность по сайтам и авторам: проходимость, итог на ставку 1 по их кэфу, совпадение с рынком."""
    rows = db.scalars(select(ExpertTip).where(ExpertTip.result.in_(("won", "lost", "refund")),
                                              ExpertTip.start_time >= since)).all()

    def agg(items: list[ExpertTip]) -> dict[str, Any]:
        won = sum(1 for t in items if t.result == "won")
        lost = sum(1 for t in items if t.result == "lost")
        priced = [t for t in items if t.odds is not None and t.result in ("won", "lost", "refund")]
        profit = sum((float(t.odds) - 1) if t.result == "won" else (-1 if t.result == "lost" else 0) for t in priced)
        return {"tips": len(items), "won": won, "lost": lost,
                "hitPct": round(100 * won / (won + lost), 1) if won + lost else None,
                "roiPct": round(100 * profit / len(priced), 1) if priced else None,
                "avgOdds": round(sum(float(t.odds) for t in priced) / len(priced), 2) if priced else None}

    by_site: dict[str, list[ExpertTip]] = {}
    by_author: dict[tuple[str, str], list[ExpertTip]] = {}
    for t in rows:
        by_site.setdefault(t.site, []).append(t)
        by_author.setdefault((t.site, t.author), []).append(t)
    authors = [{"site": s, "author": a, **agg(v)} for (s, a), v in by_author.items() if len(v) >= min_tips]
    authors.sort(key=lambda x: (x["roiPct"] is None, -(x["roiPct"] or 0)))
    return {"since": since.date().isoformat(), "total": agg(rows),
            "sites": {k: agg(v) for k, v in sorted(by_site.items())}, "authors": authors}
