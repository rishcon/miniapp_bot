"""Мнения экспертов (этап 2 ТЗ, раздел 7): сбор прогнозов с открытых сайтов, привязка к матчам SPORTIQ,
расчёт итогов, сводка в карточке матча и доводы «за/против» для описания экспресса.

На выбор исхода не влияет: сначала накапливается проверка точности (`stats`, CLI `experts-stats`). Большинство
авторов на этих сайтах — любители с отрицательным ROI (08.12.2026: stavka.tv — 149 из 150 «капперы»,
bookmaker-ratings — 65 из 75 «новички»), поэтому «большинство за» само по себе ничего не доказывает.
"""

from __future__ import annotations

import json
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


def observed_sites() -> frozenset[str]:
    """Сайты только для наблюдения (EXPERTS_OBSERVE_SITES): в отбор и вывод ИИ по мнениям не идут."""
    from app.config import get_settings

    return get_settings().observe_sites


def author_key(t: ExpertTip) -> tuple:
    """Кто голосует: сайт + автор (без имени — каждый прогноз сам по себе)."""
    return (t.match_id, t.site, re.sub(r"\s+", " ", (t.author or "").strip().lower()) or t.external_id)


def unique_tips(tips: list[ExpertTip]) -> list[ExpertTip]:
    """Одна и та же ставка автора на матч (сайты отдают её с разных страниц под разными ID, 10.12.2026:
    388 повторов) считается один раз. Порядок сохраняется, остаётся первый."""
    seen: set[tuple] = set()
    out = []
    for t in tips:
        pick = json.dumps(t.selection, sort_keys=True) if t.selection else re.sub(r"\s+", " ", (t.pick_raw or "").lower())
        key = (*author_key(t), pick)
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def author_vote(rels: list[str]) -> str | None:
    """Один автор — один голос на матч (11.12.2026): несколько ставок автора об одном («больше 2.5» и
    «больше 3») — один голос; ставки и «за», и «против» нашей — нейтрально."""
    rels = [r for r in rels if r is not None]
    if not rels:
        return None
    if "for" in rels and "against" not in rels:
        return "for"
    if "against" in rels and "for" not in rels:
        return "against"
    return "neutral"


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
    src.scope = f"Прогнозы экспертов и капперов: сайтов {len(ok)} из {len(sites)}; учитываются при отборе"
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
            if found is None and _LATIN.search(f"{tip.home}{tip.away}"):
                found = _latin_match(db, tip.sport, start, tip.home, tip.away)
            cache[key] = None if found is None or found[1] else found[0].id  # обратный порядок команд — не берём
        if cache[key]:
            tip.match_id = cache[key]
            done += 1
    db.commit()
    return done


_LATIN = re.compile(r"[A-Za-z]{3}")


def _latin_match(db: Session, sport: str | None, start: datetime, home: str, away: str) -> tuple[Match, bool] | None:
    """Английские названия (BetMatchPoint, англоязычные каналы): сравнение с латинскими адресами команд Flashscore
    (`teams.slug`, «manchester-united»). Время ±3 ч, обе команды, только единственный кандидат."""
    from app.models.football import FootballMatch, Team
    from app.services.entity_matching import names_compatible

    cands = db.scalars(select(Match).where(Match.is_demo.is_(False), Match.start_time >= start - timedelta(hours=3),
                                           Match.start_time <= start + timedelta(hours=3),
                                           *([Match.sport == sport] if sport else []))).all()
    found = []
    for m in cands:
        ext = m.id.split("-", 2)[2] if m.id.startswith("fs-") and m.id.count("-") >= 2 else None
        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == ext)) if ext else None
        if fm is None:
            continue
        names = []
        for tid in (fm.home_team_id, fm.away_team_id):
            t = db.get(Team, tid) if tid else None
            names.append([x for x in ((t.slug or "").replace("-", " ") if t else "", t.name if t else "") if x])
        def ok(x: str, opts: list[str]) -> bool:
            return any(names_compatible(x, o) for o in opts)
        if ok(home, names[0]) and ok(away, names[1]):
            found.append((m, False))
        elif ok(home, names[1]) and ok(away, names[0]):
            found.append((m, True))
    return found[0] if len(found) == 1 else None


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
    tips = unique_tips([t for t in rows if t.site != "ai"])
    if not tips:
        return None
    p = match.payload or {}
    home, away = p.get("participantA") or tips[0].home, p.get("participantB") or tips[0].away
    # один автор — один голос за направление («больше 2.5» и «больше 3» одного автора — один голос «тотал больше»)
    voted = {(author_key(t), direction(t.selection)) for t in tips}
    counts = Counter(d for _a, d in voted if d)
    labels = {"home": f"За {home}", "away": f"За {away}", "draw": "Ничья", "over": "Тотал больше", "under": "Тотал меньше"}
    groups = [{"key": k, "label": labels[k], "count": n} for k, n in counts.most_common()]
    ordered = sorted(tips, key=_rank, reverse=True)
    out = [{"author": t.author or "Автор", "role": t.author_role, "stats": author_line(t),
            "pick": pick_text(t.selection, t.pick_raw, home, away, match.sport),
            "odds": float(t.odds) if t.odds is not None else None, "direction": direction(t.selection),
            "selection": t.selection, "text": snippet(t.text, 600), "url": t.url, "result": t.result,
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


# --- учёт при отборе событий экспресса --------------------------------------------------------------------------------


_INF = float("inf")


def outcome_set(sel: dict[str, Any] | None) -> tuple[str, float, float] | None:
    """При каком исходе ставка проходит: (вид, lo, hi) — целое x (разница «хозяева − гости» или сумма) с lo < x < hi.
    Индивидуальный тотал — голы своей команды (вид it_home / it_away), «обе забьют» — 1 (да) или 0 (нет)."""
    if not sel:
        return None
    market, side = sel.get("market"), sel.get("side")
    line = float(sel["line"]) if sel.get("line") not in (None, "") else None
    if market == "win":
        return {"home": ("margin", 0, _INF), "away": ("margin", -_INF, 0), "draw": ("margin", -1, 1)}.get(side)
    if market == "double":
        return {"home_draw": ("margin", -1, _INF), "draw_away": ("margin", -_INF, 1), "home_away": None}.get(side)
    if market == "handicap" and line is not None:
        return ("margin", -line, _INF) if side == "home" else (("margin", -_INF, line) if side == "away" else None)
    if market == "total" and line is not None:
        return ("total", line, _INF) if side == "over" else (("total", -_INF, line) if side == "under" else None)
    if market == "individual_total" and line is not None and side and "_" in side:
        team, dirn = side.split("_", 1)
        return (f"it_{team}", line, _INF) if dirn == "over" else (f"it_{team}", -_INF, line)
    if market == "btts":
        return {"yes": ("btts", 0.5, _INF), "no": ("btts", -_INF, 0.5)}.get(side)
    return None


def _ints(lo: float, hi: float) -> tuple[float, float]:
    import math

    return (math.floor(lo) + 1 if lo != -_INF else -_INF), (math.ceil(hi) - 1 if hi != _INF else _INF)


def relation(expert: dict[str, Any] | None, ours: dict[str, Any] | None) -> str | None:
    """for — если прогноз эксперта проходит, проходит и наша ставка; against — обе пройти не могут;
    neutral — совместимы, но одна не следует из другой; None — про другое (тотал против исхода и т. п.)."""
    a, b = outcome_set(expert), outcome_set(ours)
    if a is None or b is None or a[0] != b[0]:
        return None
    a_min, a_max = _ints(a[1], a[2])
    b_min, b_max = _ints(b[1], b[2])
    if a_max < b_min or b_max < a_min:
        return "against"
    if b_min <= a_min and a_max <= b_max:
        return "for"
    return "neutral"


def expert_picks(db: Session, match_id: str, min_opinions: int = 3) -> list[dict[str, Any]]:
    """Исходы, выбранные экспертами: вывод ИИ по мнениям и исход с наибольшим числом голосов (≥ min_opinions)."""
    skip = observed_sites()
    rows = [t for t in db.scalars(select(ExpertTip).where(ExpertTip.match_id == match_id))
            if t.selection and t.site not in skip]  # JSON null
    picks = [t.selection for t in rows if t.site == "ai"]
    votes = Counter(json.dumps(t.selection, sort_keys=True) for t in unique_tips([t for t in rows if t.site != "ai"]))
    if votes:
        top, n = votes.most_common(1)[0]
        if n >= min_opinions:
            picks.append(json.loads(top))
    seen, out = set(), []
    for p in picks:
        k = json.dumps(p, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def stances_for(db: Session, picks: dict[Any, tuple[str, dict[str, Any]]], min_opinions: int = 3) -> dict[Any, dict[str, Any]]:
    """Мнения экспертов об исходах-кандидатах {matchId: selection}: for | against | neutral (с учётом линий).
    Против — большинство мнений о том же (исход/фора или тотал) несовместимо с нашей ставкой, либо вывод ИИ
    (уверенность средняя/высокая) несовместим, когда большинства «за» нет. За — большинство или вывод ИИ за.
    Нет мнений о том же — матча в ответе нет (отбор как раньше)."""
    if not picks:
        return {}
    skip = observed_sites()
    rows = [t for t in db.scalars(select(ExpertTip).where(ExpertTip.match_id.in_({mid for mid, _ in picks.values()})))
            if t.site not in skip]
    out: dict[Any, dict[str, Any]] = {}
    for key, (mid, sel) in picks.items():
        by_author: dict[tuple, list[str]] = {}
        for t in unique_tips([t for t in rows if t.match_id == mid and t.site != "ai"]):
            by_author.setdefault(author_key(t), []).append(relation(t.selection, sel))
        rel = [v for rels in by_author.values() if (v := author_vote(rels)) is not None]
        total, support, against = len(rel), rel.count("for"), rel.count("against")
        majority = None
        if total >= min_opinions:
            majority = "for" if support * 2 > total else ("against" if against * 2 > total else None)
        ai = next((t for t in rows if t.match_id == mid and t.site == "ai"), None)
        ai_rel = relation(ai.selection, sel) if ai is not None else None
        ai_stance = "for" if ai_rel == "for" else (
            "against" if ai_rel == "against" and (ai.extra or {}).get("confidence") in ("medium", "high") else None)
        if not total and ai_stance is None:
            continue
        if majority == "against" or (ai_stance == "against" and majority != "for"):
            stance = "against"
        elif majority == "for" or ai_stance == "for":
            stance = "for"
        else:
            stance = "neutral"
        parts = [f"мнений о том же {total}: за {support}, против {against}"] if total else []
        if ai is not None and ai_rel is not None:
            parts.append(f"вывод ИИ по мнениям — {ai.pick_raw}")
        out[key] = {"stance": stance, "support": support, "against": against, "total": total,
                    "ai": ai.pick_raw if ai is not None and ai_rel is not None else None, "aiStance": ai_stance,
                    "text": "; ".join(parts)}
    return out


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
    aware = leg.get("experts") or {}  # подсчёт с учётом линии (stances_for): «больше 4.5» и «меньше 5.5» совместимы
    if aware.get("total", 0) >= 2:
        yes, no, n = aware.get("support", 0), aware.get("against", 0), aware["total"]
        points.append({"kind": "experts", "stance": "for" if yes * 2 > n else ("against" if no > yes else "neutral"),
                       "text": f"Эксперты: за ставку {yes}, против {no} из {n} прогнозов "
                               f"{'на тотал' if mine in ('over', 'under') else 'на исход матча'}"
                               + (" (остальные с ней совместимы)." if yes + no < n else ".")})
    elif total >= 2:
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
        # «против» — только прогноз, который не может пройти вместе с нашей ставкой (линии учитываются)
        tip = next((t for t in block.get("tips") or [] if t.get("direction") and want(t["direction"])
                    and (stance == "for" or not t.get("selection")
                         or relation(t["selection"], leg.get("selection")) == "against")
                    and len(t.get("text") or "") >= 80), None)
        if tip:
            points.append({"kind": "expert", "stance": stance, "url": tip.get("url") or "",
                           "text": f"Мнение эксперта ({tip['pick']}): «{snippet(tip['text'], 220)}»"})
    return points


# --- проверка точности -------------------------------------------------------------------------------------------------


def stats(db: Session, since: datetime, min_tips: int = 5) -> dict[str, Any]:
    """Точность по сайтам и авторам: проходимость, итог на ставку 1 по их кэфу, совпадение с рынком."""
    rows = unique_tips(list(db.scalars(select(ExpertTip).where(ExpertTip.result.in_(("won", "lost", "refund")),
                                                               ExpertTip.start_time >= since))))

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
