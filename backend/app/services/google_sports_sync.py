"""Google Sports (SerpApi): турнирные таблицы, матчи, статистика лидеров.

Принципы:
  • Квота: бесплатный тариф — 250 поисков в месяц. Перед каждым платным запросом проверяются
    дневной лимит, месячный лимит с резервом и остаток по Account API (бесплатный вызов).
    Расход хранится в serpapi_requests (переживает перезапуск); billed считается консервативно.
  • Кеш: ответы хранятся в SQLite со сроком актуальности по типу данных. Нет квоты — отдаются
    последние сохранённые данные с пометкой «устарели», а не как актуальные.
  • Одна таблица/список матчей на турнир — для всех его матчей; отдельных запросов на команду нет.
  • kgmid турниров — из Wikidata (бесплатно), с проверкой страны и вида спорта; неоднозначное —
    на ручную проверку. Команды и матчи сопоставляются только внутри турнира (страна, вид спорта,
    пол заданы каталогом), матчи — ещё и по времени начала.
  • Подтверждённые результаты API-Sports не заменяются: расхождения фиксируются как conflict.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Competition,
    CompetitionStat,
    DataSource,
    ExternalEntityLink,
    ExternalGame,
    Match,
    ProviderMatchLink,
    SerpApiRequest,
    StandingsSnapshot,
    SyncRun,
    UserSettings,
    utcnow,
)
from app.providers.base import ProviderError
from app.providers.serpapi import SPORT_CODES, SerpApiClient, SerpApiError, public_params, sports_params
from app.providers.wikidata import COUNTRY_QIDS, SPORT_QIDS, WikidataClient

logger = logging.getLogger("sportiq.google_sports")

SOURCE = "google_sports"
PROVIDER = "google"
SOURCE_LABEL = "Google Sports (SerpApi)"
PENDING_TIMEOUT = timedelta(minutes=3)
ACCOUNT_MAX_AGE = timedelta(minutes=30)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def cache_key(params: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(public_params(params), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- бюджет ------------------------------------------------------------------------------


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def billed_since(db: Session, since: datetime) -> int:
    return db.scalar(select(func.count()).select_from(SerpApiRequest)
                     .where(SerpApiRequest.billed.is_(True), SerpApiRequest.created_at >= since)) or 0


def last_account(db: Session) -> SyncRun | None:
    return db.scalar(select(SyncRun).where(SyncRun.kind == "serp_account", SyncRun.status == "ok")
                     .order_by(SyncRun.id.desc()).limit(1))


def refresh_account(db: Session, client: SerpApiClient, force: bool = False) -> dict[str, Any] | None:
    """Остаток квоты по Account API (бесплатно), не чаще раза в 30 минут."""
    last = last_account(db)
    if last and not force and utcnow() - _utc(last.started_at) < ACCOUNT_MAX_AGE:
        return last.details
    run = SyncRun(provider="serpapi", sport="all", kind="serp_account", params={})
    db.add(run)
    try:
        info = client.account()
    except SerpApiError as exc:
        run.status, run.error = "error", str(exc)
        db.commit()
        return last.details if last else None
    run.status, run.details, run.finished_at = "ok", info, utcnow()
    run.quota_remaining = info.get("plan_searches_left")
    db.commit()
    return info


@dataclass
class Budget:
    allowed: bool
    reason: str
    today_used: int
    month_used: int
    account_left: int | None


def budget(db: Session, settings: Settings, now: datetime | None = None) -> Budget:
    now = now or utcnow()
    today = billed_since(db, now.replace(hour=0, minute=0, second=0, microsecond=0))
    month = billed_since(db, _month_start(now))
    acc = last_account(db)
    left = None
    if acc and acc.details:
        left = acc.details.get("total_searches_left", acc.details.get("plan_searches_left"))
        if left is not None:
            left -= billed_since(db, _utc(acc.started_at))  # расход после снимка
    if not settings.serpapi_enabled or not settings.serpapi_key:
        return Budget(False, "SerpApi отключён или нет ключа", today, month, left)
    if today >= settings.serpapi_daily_limit:
        return Budget(False, f"дневной лимит {settings.serpapi_daily_limit} исчерпан", today, month, left)
    if month >= settings.serpapi_monthly_limit - settings.serpapi_monthly_reserve:
        return Budget(False, f"месячный лимит с резервом исчерпан ({month})", today, month, left)
    if left is not None and left - 1 < settings.serpapi_monthly_reserve:
        return Budget(False, f"по Account API осталось {left}, резерв {settings.serpapi_monthly_reserve}", today, month, left)
    return Budget(True, "ok", today, month, left)


# --- запрос с кешем ------------------------------------------------------------------------


@dataclass
class Fetched:
    data: dict[str, Any] | None
    origin: str  # cache | fresh | stale | none
    fetched_at: datetime | None
    reason: str = ""
    request_id: int | None = None


def _latest_ok(db: Session, key: str) -> SerpApiRequest | None:
    return db.scalar(select(SerpApiRequest).where(SerpApiRequest.cache_key == key, SerpApiRequest.status.in_(("ok", "empty")))
                     .order_by(SerpApiRequest.id.desc()).limit(1))


def fetch(db: Session, client: SerpApiClient | None, settings: Settings, params: dict[str, Any], purpose: str,
          ttl: timedelta, *, force: bool = False, dry_run: bool = False) -> Fetched:
    """Кеш → квота → запрос. Без квоты возвращаются последние сохранённые данные (origin=stale)."""
    now = utcnow()
    key = cache_key(params)
    cached = _latest_ok(db, key)
    if cached and not force and _utc(cached.expires_at) and _utc(cached.expires_at) > now:
        return Fetched(cached.response, "cache", _utc(cached.created_at), request_id=cached.id)

    def stale(reason: str) -> Fetched:
        if cached:
            return Fetched(cached.response, "stale", _utc(cached.created_at), reason, cached.id)
        return Fetched(None, "none", None, reason)

    pending = db.scalar(select(SerpApiRequest).where(SerpApiRequest.cache_key == key, SerpApiRequest.status == "pending",
                                                     SerpApiRequest.created_at >= now - PENDING_TIMEOUT))
    if pending:
        return stale("такой же запрос уже выполняется")
    b = budget(db, settings, now)
    if not b.allowed:
        return stale(f"квота: {b.reason}")
    if dry_run or client is None:
        return stale("dry-run: запрос не отправлялся")

    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(blocking=False):
        return stale("такой же запрос уже выполняется")
    try:
        row = SerpApiRequest(cache_key=key, engine=params.get("engine", ""), purpose=purpose, params=public_params(params),
                             status="pending", billed=True)
        db.add(row)
        db.commit()
        try:
            body = client.search(params)
        except SerpApiError as exc:
            row.status, row.error, row.http_status, row.billed = "error", str(exc)[:500], exc.status_code, exc.billed
            empty = "hasn't returned any results" in str(exc)
            if empty:  # «нет результатов» — тоже знание: кешируем, чтобы не спрашивать снова
                row.status, row.response, row.expires_at = "empty", None, now + ttl
            db.commit()
            _touch_source(db, "degraded" if not empty else "online", str(exc) if not empty else None)
            return Fetched(None, "none", now, str(exc), row.id) if empty else stale(str(exc))
        row.status, row.response, row.http_status, row.expires_at = "ok", body, 200, now + ttl
        db.commit()
        _touch_source(db, "online", None)
        return Fetched(body, "fresh", now, request_id=row.id)
    finally:
        lock.release()


def _touch_source(db: Session, status: str, error: str | None) -> None:
    src = db.get(DataSource, "src-google-sports") or DataSource(id="src-google-sports", name=SOURCE_LABEL,
                                                             scope="Таблицы, матчи, лидеры турниров", status=status)
    src.status, src.last_sync, src.is_demo = status, utcnow(), False
    db.merge(src)
    db.commit()


# --- нормализация --------------------------------------------------------------------------


def _num(value: Any) -> int | None:
    try:
        return int(str(value).replace("+", "").replace("−", "-").strip())
    except (TypeError, ValueError):
        return None


FORM_MAP = {"win": "W", "loss": "L", "draw": "D", "tie": "D"}


def _rows(teams: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for i, t in enumerate(teams, start=1):
        stats = {s.get("short_title") or s.get("title"): s.get("value", s.get("values")) for s in t.get("stats") or []}
        form = stats.get("Last 5") or stats.get("L5")
        rank = _num(t.get("rank"))
        rows.append({
            # У части турниров (КХЛ) источник не даёт места — берётся порядок строк источника
            "position": rank if rank is not None else i, "positionFromOrder": rank is None,
            "participant": t.get("name"), "kgmid": t.get("kgmid"), "logoUrl": t.get("thumbnail"),
            "played": _num(stats.get("MP") or stats.get("GP")),
            "wins": _num(stats.get("W")), "draws": _num(stats.get("D")) if "D" in stats else None, "losses": _num(stats.get("L")),
            "overtimeLosses": _num(stats.get("OTL")) if "OTL" in stats else None,
            "goalsFor": _num(stats.get("GF") or stats.get("PF")), "goalsAgainst": _num(stats.get("GA") or stats.get("PA")),
            "diff": str(stats.get("GD") or stats.get("Diff") or stats.get("DIFF") or ""),
            "points": _num(stats.get("Pts") or stats.get("PTS")),
            "form": [FORM_MAP.get(str(x).lower(), "?") for x in form] if isinstance(form, list) else None,
            "note": t.get("league_movement"),
            "extra": {k: v for k, v in stats.items() if k not in ("MP", "GP", "W", "D", "L", "OTL", "GF", "GA", "GD", "Diff", "DIFF",
                                                                  "Pts", "PTS", "Last 5", "PF", "PA")},
        })
    return rows


def normalize_standings(body: dict[str, Any]) -> dict[str, Any] | None:
    st = ((body.get("league_results") or body.get("team_results") or {}).get("standings")) or {}
    groups_raw = st.get("groups") or []
    if not groups_raw:
        return None
    season = next((s for s in st.get("seasons") or [] if s.get("selected")), None)
    groups = []
    for gi, g in enumerate(groups_raw, start=1):
        if g.get("teams"):
            groups.append({"name": g.get("name") or (f"Группа {gi}" if len(groups_raw) > 1 else None), "rows": _rows(g["teams"])})
        for di, d in enumerate(g.get("divisions") or [], start=1):
            name = d.get("name") or g.get("name")
            label = f"{name} · {d['name']}" if g.get("name") and d.get("name") else (name or f"Группа {gi} · дивизион {di}")
            groups.append({"name": label, "rows": _rows(d.get("teams") or [])})
    groups = [g for g in groups if g["rows"]]
    if not groups:
        return None
    return {"seasonName": season.get("name") if season else None, "seasonKgmid": season.get("kgmid") if season else None,
            "seasons": [{"name": s.get("name"), "kgmid": s.get("kgmid")} for s in st.get("seasons") or []], "groups": groups}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def normalize_games(body: dict[str, Any]) -> list[dict[str, Any]]:
    res = body.get("league_results") or body.get("team_results") or {}
    groups = res.get("game_groups") or ([{"title": None, "games": res.get("games")}] if res.get("games") else [])
    out = []
    for g in groups:
        for game in g.get("games") or []:
            teams = game.get("teams") or []
            if len(teams) != 2 or not game.get("kgmid"):
                continue
            venue = game.get("venue") or {}
            out.append({
                "kgmid": game["kgmid"], "round": g.get("title"), "status": game.get("status") or "unknown",
                "statusOriginal": game.get("status_original"),
                "startTime": game.get("start_time") or game.get("start_date"),
                "venue": venue.get("name"), "venueLocation": venue.get("location"),
                "league": (game.get("league") or {}).get("name"),
                "teams": [{"name": t.get("name"), "shortName": t.get("short_name"), "kgmid": t.get("kgmid"),
                           "logoUrl": t.get("thumbnail"), "score": _num(t.get("score")), "scoreOriginal": t.get("score_original"),
                           "win": t.get("win")} for t in teams],
            })
    return out


def normalize_stats(body: dict[str, Any]) -> list[dict[str, Any]]:
    groups = (((body.get("league_results") or {}).get("stats") or {}).get("groups")) or []
    return [{
        "category": g.get("title"),
        "players": [{"rank": _num(p.get("rank")), "name": p.get("name"), "kgmid": p.get("kgmid"),
                     "team": (p.get("team") or {}).get("name"), "value": _num((p.get("stats") or [{}])[0].get("value"))
                     if p.get("stats") else None, "valueTitle": (p.get("stats") or [{}])[0].get("title") if p.get("stats") else None}
                    for p in g.get("players") or []],
    } for g in groups]


# --- сопоставление ---------------------------------------------------------------------------

_GENERIC = {"fc", "cf", "cd", "ud", "sd", "rcd", "sc", "ac", "afc", "club", "de", "del", "la", "el", "the", "fk", "sk", "hc",
            "bc", "calcio", "balompie", "sad", "cp"}


def norm_name(name: str | None) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return " ".join(w for w in re.split(r"[^a-z0-9]+", text) if w and w not in _GENERIC)


def match_team(candidates: dict[str, str], name: str | None, short_name: str | None = None) -> tuple[str | None, str, dict[str, Any]]:
    """candidates: наш ID команды → название (только команды этого турнира). Возвращает (ID, статус, доказательства).
    confirmed — точное совпадение полного или краткого названия (без диакритики и служебных слов);
    probable — всё наше название из 2+ слов входит в полное название Google, единственный такой кандидат,
               или очень высокая похожесть (≥0.9) с большим отрывом от второго;
    ambiguous — иначе (на ручную проверку). Одно общее слово (город) совпадением не считается."""
    keys = [k for k in {norm_name(name), norm_name(short_name)} if k]
    exact = [tid for tid, n in candidates.items() if norm_name(n) in keys]
    if len(exact) == 1:
        return exact[0], "confirmed", {"rule": "exact", "google": name}
    if len(exact) > 1:
        return None, "ambiguous", {"rule": "exact-multiple", "google": name, "candidates": exact}
    full_tokens = set(norm_name(name).split())
    contained = [tid for tid, n in candidates.items()
                 if len(norm_name(n).split()) >= 2 and set(norm_name(n).split()) <= full_tokens]
    if len(contained) == 1:
        return contained[0], "probable", {"rule": "all-our-words-in-google-name", "google": name}
    # Краткое имя Google — начало нашего названия («SKA» → «SKA St. Petersburg»), единственный такой кандидат
    prefixed = []
    for tid, n in candidates.items():
        ours = norm_name(n).split()
        for k in keys:
            kt = k.split()
            if kt and len(kt) < len(ours) and ours[:len(kt)] == kt:
                prefixed.append(tid)
                break
    if len(prefixed) == 1:
        return prefixed[0], "probable", {"rule": "google-name-is-prefix", "google": name}
    scored = sorted(((max((SequenceMatcher(None, norm_name(n), k).ratio() for k in keys), default=0), tid)
                     for tid, n in candidates.items()), reverse=True)
    if scored and scored[0][0] >= 0.9 and (len(scored) == 1 or scored[1][0] < 0.6):
        return scored[0][1], "probable", {"rule": "similar-unique", "google": name, "score": round(scored[0][0], 2)}
    return None, "ambiguous", {"rule": "no-unique-match", "google": name, "top": [(round(sc, 2), t) for sc, t in scored[:3]]}


def our_teams(db: Session, competition_id: str) -> dict[str, str]:
    """Команды турнира по нашим матчам (ID API-Sports → название)."""
    teams: dict[str, str] = {}
    for m in db.scalars(select(Match).where(Match.competition_id == competition_id, Match.is_demo.is_(False))):
        prov = m.payload.get("provider") or {}
        for side, key in (("homeId", "participantA"), ("awayId", "participantB")):
            if prov.get(side):
                teams[str(prov[side])] = m.payload[key]
    return teams


def _link(db: Session, entity_type: str, internal_ref: str, external_id: str | None, name: str | None, sport: str | None,
          status: str, evidence: dict[str, Any]) -> ExternalEntityLink:
    row = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == entity_type,
                                                     ExternalEntityLink.internal_ref == internal_ref))
    if row is None:
        row = ExternalEntityLink(provider=PROVIDER, entity_type=entity_type, internal_ref=internal_ref)
        db.add(row)
    if row.status == "confirmed" and row.evidence.get("rule") == "manual":
        return row  # ручное подтверждение не перезаписывается
    row.external_id, row.name, row.sport, row.status, row.evidence = external_id, name, sport, status, evidence
    return row


RANK = {"confirmed": 3, "probable": 2, "ambiguous": 1}


def link_teams(db: Session, comp: Competition, rows: list[dict[str, Any]]) -> dict[str, int]:
    """rows: {participant, shortName?, kgmid}. Сопоставление только с командами этого турнира.
    Более надёжный результат не заменяется менее надёжным; подтверждённый kgmid снимает запись «на проверку»."""
    teams = our_teams(db, comp.id)
    counts = {"confirmed": 0, "probable": 0, "ambiguous": 0}
    for r in rows:
        kg = r.get("kgmid")
        if not kg:
            continue
        tid, status, ev = match_team(teams, r.get("participant"), r.get("shortName"))
        counts[status] += 1
        current = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "team",
                                                             ExternalEntityLink.external_id == kg, ExternalEntityLink.status.in_(("confirmed", "probable"))))
        if current is not None and RANK[current.status] >= RANK[status]:
            continue
        if tid:
            existing = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "team",
                                                                  ExternalEntityLink.internal_ref == f"{comp.sport}:{tid}"))
            if existing is not None and existing.external_id and existing.external_id != kg and existing.status in RANK \
                    and RANK[existing.status] >= RANK[status]:
                # Наша команда уже связана с другим kgmid не менее надёжно — фиксируем конфликт для ручной проверки
                existing.evidence = {**existing.evidence, "conflicts": sorted(set(existing.evidence.get("conflicts", [])) | {kg})}
                continue
            _link(db, "team", f"{comp.sport}:{tid}", kg, r.get("participant"), comp.sport, status, {**ev, "competition": comp.id})
            stale = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "team",
                                                               ExternalEntityLink.internal_ref == f"{comp.sport}:unmatched:{kg}"))
            if stale is not None:
                db.delete(stale)
        elif current is None:
            _link(db, "team", f"{comp.sport}:unmatched:{kg}", kg, r.get("participant"), comp.sport, status, {**ev, "competition": comp.id})
        db.flush()
    db.commit()
    return counts


def team_kgmid(db: Session, sport: str, team_id: str | None) -> str | None:
    if not team_id:
        return None
    row = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "team",
                                                     ExternalEntityLink.internal_ref == f"{sport}:{team_id}",
                                                     ExternalEntityLink.status.in_(("confirmed", "probable"))))
    return row.external_id if row else None


def competition_kgmid(db: Session, comp: Competition) -> str | None:
    row = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "competition",
                                                     ExternalEntityLink.internal_ref == comp.id, ExternalEntityLink.status == "confirmed"))
    return row.external_id if row else None


def discover_competition(db: Session, comp: Competition, wiki: WikidataClient, search_name: str | None = None) -> ExternalEntityLink:
    """kgmid турнира из Wikidata: совпадение вида спорта и страны (для клубных национальных турниров),
    точное название из API-Sports. Несколько кандидатов — ambiguous (ручная проверка)."""
    provider_name = ((comp.coverage or {}).get("api-sports") or {}).get("providerName")
    query = search_name or provider_name or comp.name
    sport_q = SPORT_QIDS.get(comp.sport)
    country_q = COUNTRY_QIDS.get(comp.country_code or "", set())
    try:
        cands = wiki.search(query)
    except ProviderError as exc:
        return _link(db, "competition", comp.id, None, query, comp.sport, "error", {"error": str(exc)})
    ok = [c for c in cands if c.freebase_id and sport_q in c.sports and (not country_q or set(c.countries) & country_q)]
    exact = [c for c in ok if c.label.lower() == query.lower()]
    pick = exact if len(exact) == 1 else (ok if len(ok) == 1 else [])
    evidence = {"query": query, "candidates": [{"qid": c.qid, "label": c.label, "kgmid": c.freebase_id, "countries": c.countries,
                                                 "sports": c.sports} for c in cands[:5]],
                "checks": {"sport": sport_q, "country": sorted(country_q)}}
    if len(pick) == 1:
        row = _link(db, "competition", comp.id, pick[0].freebase_id, pick[0].label, comp.sport, "confirmed",
                    {**evidence, "rule": "wikidata", "qid": pick[0].qid})
    else:
        row = _link(db, "competition", comp.id, None, query, comp.sport, "ambiguous", {**evidence, "rule": "manual-review"})
    db.commit()
    return row


# --- обновление данных турнира ------------------------------------------------------------------


def _ttl(settings: Settings, kind: str) -> timedelta:
    hours = {"standings": settings.serpapi_ttl_standings_hours, "games": settings.serpapi_ttl_schedule_hours,
             "stats": settings.serpapi_ttl_players_hours, "search": settings.serpapi_ttl_news_hours}[kind]
    return timedelta(hours=hours)


def latest_standings(db: Session, competition_id: str) -> StandingsSnapshot | None:
    return db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.competition_id == competition_id,
                                                     StandingsSnapshot.source == SOURCE)
                     .order_by(StandingsSnapshot.id.desc()).limit(1))


def refresh_standings(db: Session, client: SerpApiClient | None, comp: Competition, settings: Settings, *,
                      force: bool = False, dry_run: bool = False, season_kgmid: str | None = None) -> tuple[StandingsSnapshot | None, Fetched]:
    kg = competition_kgmid(db, comp)
    if not kg:
        return None, Fetched(None, "none", None, "kgmid турнира не найден")
    params = sports_params(kg, comp.sport, "league", "standings", season_kgmid=season_kgmid, hl=settings.serpapi_hl, gl=settings.serpapi_gl)
    got = fetch(db, client, settings, params, "standings", _ttl(settings, "standings"), force=force, dry_run=dry_run)
    if not got.data:
        return latest_standings(db, comp.id), got
    existing = db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.request_id == got.request_id))
    if existing is not None:  # этот ответ уже разобран
        return existing, got
    table = normalize_standings(got.data)
    if not table:
        return latest_standings(db, comp.id), Fetched(None, "none", got.fetched_at, "в ответе нет таблицы", got.request_id)
    snap = StandingsSnapshot(competition_id=comp.id, source=SOURCE, season_name=table["seasonName"], season_kgmid=table["seasonKgmid"],
                             groups=table["groups"], request_id=got.request_id, fetched_at=got.fetched_at,
                             valid_until=got.fetched_at + _ttl(settings, "standings"))
    db.add(snap)
    if table["seasonKgmid"]:
        _link(db, "season", f"{comp.id}:{table['seasonName']}", table["seasonKgmid"], table["seasonName"], comp.sport, "confirmed",
              {"rule": "standings-selected-season"})
    db.commit()
    link_teams(db, comp, [r for g in table["groups"] for r in g["rows"]])
    return snap, got


def refresh_games(db: Session, client: SerpApiClient | None, comp: Competition, settings: Settings, *,
                  force: bool = False, dry_run: bool = False) -> tuple[int, Fetched]:
    kg = competition_kgmid(db, comp)
    if not kg:
        return 0, Fetched(None, "none", None, "kgmid турнира не найден")
    params = sports_params(kg, comp.sport, "league", "games", hl=settings.serpapi_hl, gl=settings.serpapi_gl)
    got = fetch(db, client, settings, params, "games", _ttl(settings, "games"), force=force, dry_run=dry_run)
    if not got.data:
        return 0, got
    saved = 0
    for g in normalize_games(got.data):
        row = db.scalar(select(ExternalGame).where(ExternalGame.source == SOURCE, ExternalGame.external_id == g["kgmid"]))
        if row is None:
            row = ExternalGame(source=SOURCE, external_id=g["kgmid"], competition_id=comp.id)
            db.add(row)
        if row.match_id and row.data.get("homeFirst") is not None:
            g = {**g, "homeFirst": row.data["homeFirst"], **({"conflict": row.data["conflict"]} if row.data.get("conflict") else {})}
        row.start_time, row.status, row.data, row.fetched_at = _parse_time(g["startTime"]), g["status"], g, got.fetched_at
        saved += 1
    db.commit()
    # Полные и краткие названия из матчей точнее кратких названий таблицы
    seen: dict[str, dict[str, Any]] = {}
    for g in normalize_games(got.data):
        for t in g["teams"]:
            if t.get("kgmid"):
                seen[t["kgmid"]] = {"participant": t.get("name"), "shortName": t.get("shortName"), "kgmid": t["kgmid"]}
    link_teams(db, comp, list(seen.values()))
    link_games(db, comp)
    return saved, got


def link_games(db: Session, comp: Competition, window: timedelta = timedelta(hours=3)) -> int:
    """Связь матчей Google с нашими: тот же турнир, обе команды сопоставлены, время ±3 ч.
    Расхождение счёта у завершённых матчей фиксируется как conflict, наш счёт не меняется."""
    linked = 0
    ours = list(db.scalars(select(Match).where(Match.competition_id == comp.id, Match.is_demo.is_(False))))
    for g in db.scalars(select(ExternalGame).where(ExternalGame.competition_id == comp.id)):
        if g.start_time is None:
            continue
        kg = [t.get("kgmid") for t in g.data["teams"]]
        for m in ours:
            if abs(_utc(m.start_time) - _utc(g.start_time)) > window:
                continue
            prov = m.payload.get("provider") or {}
            home, away = team_kgmid(db, comp.sport, prov.get("homeId")), team_kgmid(db, comp.sport, prov.get("awayId"))
            if not home or not away or {home, away} != set(kg):
                continue
            data = dict(g.data)
            data["homeFirst"] = kg[0] == home
            if m.status == "finished" and g.status == "finished" and m.payload.get("score"):
                h, a = (data["teams"][0]["score"], data["teams"][1]["score"]) if data["homeFirst"] else (data["teams"][1]["score"], data["teams"][0]["score"])
                if f"{h}:{a}" != m.payload["score"]:
                    data["conflict"] = {"ours": m.payload["score"], "google": f"{h}:{a}"}
            g.match_id, g.data = m.id, data
            if not db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER, ProviderMatchLink.external_id == g.external_id)):
                db.add(ProviderMatchLink(provider=PROVIDER, sport=comp.sport, external_id=g.external_id, match_id=m.id, source_updated_at=utcnow()))
            _link(db, "match", m.id, g.external_id, f"{m.payload['participantA']} — {m.payload['participantB']}", comp.sport,
                  "confirmed", {"rule": "competition+teams+time", "homeFirst": data["homeFirst"]})
            linked += 1
            break
    db.commit()
    return linked


def refresh_stats(db: Session, client: SerpApiClient | None, comp: Competition, settings: Settings, *,
                  force: bool = False, dry_run: bool = False) -> tuple[CompetitionStat | None, Fetched]:
    kg = competition_kgmid(db, comp)
    if not kg:
        return None, Fetched(None, "none", None, "kgmid турнира не найден")
    params = sports_params(kg, comp.sport, "league", "stats", hl=settings.serpapi_hl, gl=settings.serpapi_gl)
    got = fetch(db, client, settings, params, "stats", _ttl(settings, "stats"), force=force, dry_run=dry_run)
    if not got.data:
        return None, got
    existing = db.scalar(select(CompetitionStat).where(CompetitionStat.request_id == got.request_id))
    if existing is not None:
        return existing, got
    leaders = normalize_stats(got.data)
    if not leaders:
        return None, got
    row = CompetitionStat(competition_id=comp.id, source=SOURCE, kind="leaders", data=leaders, request_id=got.request_id,
                          fetched_at=got.fetched_at, valid_until=got.fetched_at + _ttl(settings, "stats"))
    db.add(row)
    db.commit()
    return row, got


def latest_stats(db: Session, competition_id: str) -> CompetitionStat | None:
    return db.scalar(select(CompetitionStat).where(CompetitionStat.competition_id == competition_id)
                     .order_by(CompetitionStat.id.desc()).limit(1))


# --- приоритеты и синхронизация ------------------------------------------------------------------

TOP = ["fb-uefa-champions-league", "fb-eng-premier-league", "fb-esp-la-liga", "fb-ita-serie-a", "fb-ger-bundesliga",
       "fb-fra-ligue-1", "fb-rus-premier-league", "hk-khl", "hk-nhl", "bk-nba", "bk-euroleague-men"]


def priority_competitions(db: Session, now: datetime | None = None) -> list[tuple[int, Competition]]:
    """1 — выбранные пользователем с предстоящими матчами; 2 — турниры экспрессов; 3 — популярные; 4 — прочие с матчами."""
    from app.services.weather import express_match_ids

    now = now or utcnow()
    selected: set[str] = set()
    for us in db.scalars(select(UserSettings)):
        selected |= set((us.data or {}).get("selectedCompetitionIds") or [])
    upcoming = {m.competition_id for m in db.scalars(select(Match).where(Match.is_demo.is_(False), Match.status == "upcoming",
                                                                       Match.start_time >= now, Match.start_time <= now + timedelta(days=2)))}
    legs = {db.get(Match, mid).competition_id for mid in express_match_ids(db) if db.get(Match, mid)}
    out = []
    for comp in db.scalars(select(Competition).where(Competition.enabled.is_(True))):
        if comp.sport not in SPORT_CODES:
            continue
        if comp.id in upcoming and (not selected or comp.id in selected):
            p = 1
        elif comp.id in legs:
            p = 2
        elif comp.id in TOP:
            p = 3
        elif comp.id in upcoming:
            p = 4
        else:
            continue
        out.append((p, comp))
    out.sort(key=lambda x: (x[0], TOP.index(x[1].id) if x[1].id in TOP else 99, x[1].id))
    return out


@dataclass
class SyncReport:
    lines: list[str] = field(default_factory=list)
    requests: int = 0

    def add(self, text: str) -> None:
        self.lines.append(text)
        logger.info(text)


def run_sync(db: Session, settings: Settings, client: SerpApiClient | None, *, max_requests: int | None = None,
             dry_run: bool = False, competition_ids: list[str] | None = None, sport: str | None = None,
             wiki_factory: Callable[[], WikidataClient] = WikidataClient, include_stats: bool = False,
             search_fallback: bool = True) -> SyncReport:
    """Обновляет отсутствующие или устаревшие данные по приоритету, в пределах бюджета."""
    report = SyncReport()
    if client is not None and not dry_run:
        refresh_account(db, client)
    comps = [c for _, c in priority_competitions(db)]
    if competition_ids:
        comps = [db.get(Competition, cid) for cid in competition_ids if db.get(Competition, cid)]
    if sport:
        comps = [c for c in comps if c.sport == sport]
    # Для футбола единственный источник — Flashscore; SerpApi включается только для отката
    skipped = [c.id for c in comps if not settings.serpapi_enabled_for(c.sport)]
    comps = [c for c in comps if settings.serpapi_enabled_for(c.sport)]
    if skipped:
        report.add(f"SerpApi отключён для футбола (FOOTBALL_SERPAPI_ENABLED=false): пропущено {len(skipped)} турниров")
    limit = max_requests if max_requests is not None else settings.serpapi_daily_limit
    with wiki_factory() as wiki:
        for comp in comps:
            if report.requests >= limit:
                report.add(f"Остановлено: достигнут лимит запросов прогона ({limit})")
                break
            if not competition_kgmid(db, comp):
                link = discover_competition(db, comp, wiki)
                report.add(f"{comp.id}: kgmid {link.external_id or '—'} ({link.status})")
                if link.status != "confirmed":
                    continue
            plan = [("standings", refresh_standings), ("games", refresh_games)] + ([("stats", refresh_stats)] if include_stats else [])
            for kind, fn in plan:
                if report.requests >= limit:
                    break
                before = db.scalar(select(func.max(SerpApiRequest.id))) or 0
                _, got = fn(db, client, comp, settings, dry_run=dry_run)
                spent = db.scalar(select(func.count()).select_from(SerpApiRequest)
                                  .where(SerpApiRequest.id > before, SerpApiRequest.billed.is_(True))) or 0
                report.requests += spent
                report.add(f"{comp.id} {kind}: {got.origin}" + (f" — {got.reason}" if got.reason else ""))
                if got.reason.startswith("квота"):
                    return report
    if search_fallback and report.requests < limit and not competition_ids:
        report.requests += search_missing_facts(db, settings, client, report, dry_run=dry_run)
    return report


def search_missing_facts(db: Session, settings: Settings, client: SerpApiClient | None, report: SyncReport,
                         *, dry_run: bool = False, max_searches: int = 1) -> int:
    """Резервный поиск: события экспрессов без новостей и без данных о травмах. Не больше max_searches."""
    from app.services.google_search import search_match
    from app.services.weather import express_match_ids

    spent = 0
    now = utcnow()
    for mid in sorted(express_match_ids(db)):
        if spent >= max_searches:
            break
        m = db.get(Match, mid)
        if m is None or m.status != "upcoming" or _utc(m.start_time) < now:
            continue
        if not settings.serpapi_enabled_for(m.sport):
            continue
        p = m.payload
        has_injuries = bool((p.get("injuries") or {}).get("sideA") or (p.get("injuries") or {}).get("sideB"))
        if p.get("newsFacts") or has_injuries:
            continue
        before = db.scalar(select(func.max(SerpApiRequest.id))) or 0
        added, got = search_match(db, client, settings, m, "injuries", dry_run=dry_run)
        used = db.scalar(select(func.count()).select_from(SerpApiRequest)
                         .where(SerpApiRequest.id > before, SerpApiRequest.billed.is_(True))) or 0
        spent += used
        report.add(f"поиск фактов {p['participantA']} — {p['participantB']}: {got.origin}, новых публикаций {added}"
                   + (f" — {got.reason}" if got.reason else ""))
        if got.reason.startswith("квота"):
            break
    return spent


# --- использование в карточке матча -----------------------------------------------------------


def _local(dt: datetime | None) -> str:
    from zoneinfo import ZoneInfo

    return _utc(dt).astimezone(ZoneInfo("Asia/Almaty")).strftime("%d.%m %H:%M") if dt else "—"


def standings_block(db: Session, match: Match) -> tuple[list[dict[str, Any]], str] | None:
    """Таблица турнира для карточки матча и подпись источника (с пометкой «устарели»)."""
    snap = latest_standings(db, match.competition_id)
    if snap is None:
        return None
    prov = match.payload.get("provider") or {}
    ours = {team_kgmid(db, match.sport, prov.get("homeId")), team_kgmid(db, match.sport, prov.get("awayId"))} - {None}
    names = {norm_name(match.payload.get("participantA")), norm_name(match.payload.get("participantB"))}
    groups = snap.groups

    def mine(r: dict[str, Any]) -> bool:
        return r.get("kgmid") in ours or norm_name(r.get("participant")) in names

    # Группы, где играют команды матча (обе, если они в разных группах); иначе — первая
    targets = [g for g in groups if any(mine(r) for r in g["rows"])] or groups[:1]
    rows = []
    for target in targets:
        for r in target["rows"]:
            rows.append({**{k: r.get(k) for k in ("position", "participant", "played", "wins", "draws", "losses", "diff", "points",
                                                  "goalsFor", "goalsAgainst", "logoUrl", "form", "note", "overtimeLosses")},
                         "group": target.get("name"), "isHighlighted": mine(r)})
    stale = utcnow() > _utc(snap.valid_until)
    source = f"{SOURCE_LABEL}, сезон {snap.season_name or '—'}, обновлено {_local(snap.fetched_at)}"
    if stale:
        source += " — данные устарели, обновление ожидает квоты"
    return rows, source


def leaders_block(db: Session, match: Match) -> dict[str, Any] | None:
    row = latest_stats(db, match.competition_id)
    if row is None:
        return None
    teams = {norm_name(match.payload.get("participantA")), norm_name(match.payload.get("participantB"))}
    cats = []
    for g in row.data:
        players = g["players"][:5]
        for p in players:
            p["highlighted"] = bool(p.get("team")) and any(t and (t in norm_name(p["team"]) or norm_name(p["team"]) in t) for t in teams)
        cats.append({"category": g["category"], "players": players})
    stale = utcnow() > _utc(row.valid_until)
    return {"categories": cats, "source": f"{SOURCE_LABEL}, обновлено {_local(row.fetched_at)}" + (" — устарели" if stale else "")}


def external_team_games(db: Session, match: Match, side: str) -> tuple[list[ExternalGame], list[ExternalGame]]:
    """Матчи Google с участием команды, которых нет среди наших матчей (дубликаты исключены)."""
    prov = match.payload.get("provider") or {}
    kg = team_kgmid(db, match.sport, prov.get(f"{side}Id"))
    if not kg:
        return [], []
    start = _utc(match.start_time)
    past, future = [], []
    for g in db.scalars(select(ExternalGame).where(ExternalGame.source == SOURCE, ExternalGame.match_id.is_(None),
                                                   ExternalGame.start_time >= start - timedelta(days=60),
                                                   ExternalGame.start_time <= start + timedelta(days=30))):
        if kg not in [t.get("kgmid") for t in g.data["teams"]]:
            continue
        if _utc(g.start_time) < start and g.status == "finished":
            past.append(g)
        elif _utc(g.start_time) > start and g.status in ("upcoming", "scheduled"):
            future.append(g)
    past.sort(key=lambda g: g.start_time, reverse=True)
    future.sort(key=lambda g: g.start_time)
    return past, future


def coverage_rows(db: Session) -> list[dict[str, Any]]:
    rows = []
    for link in db.scalars(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER,
                                                            ExternalEntityLink.entity_type == "competition")):
        comp = db.get(Competition, link.internal_ref)
        snap = latest_standings(db, link.internal_ref)
        stats = latest_stats(db, link.internal_ref)
        games = db.scalar(select(func.count()).select_from(ExternalGame).where(ExternalGame.competition_id == link.internal_ref)) or 0
        linked = db.scalar(select(func.count()).select_from(ExternalGame).where(ExternalGame.competition_id == link.internal_ref,
                                                                              ExternalGame.match_id.is_not(None))) or 0
        teams = db.scalars(select(ExternalEntityLink).where(ExternalEntityLink.entity_type == "team",
                                                            ExternalEntityLink.evidence["competition"].as_string() == link.internal_ref)).all()
        rows.append({
            "competition": link.internal_ref, "name": comp.name if comp else "", "kgmid": link.external_id, "status": link.status,
            "standings": f"{snap.season_name}, {len([r for g in snap.groups for r in g['rows']])} команд, {_local(snap.fetched_at)}" if snap else "—",
            "games": f"{games} (связано с нашими: {linked})", "leaders": ", ".join(g["category"] for g in stats.data) if stats else "—",
            "teams": f"подтв. {sum(t.status == 'confirmed' for t in teams)}, вероятн. {sum(t.status == 'probable' for t in teams)}, "
                     f"на проверку {sum(t.status == 'ambiguous' for t in teams)}",
        })
    return rows


def render_coverage(db: Session, settings: Settings) -> str:
    b = budget(db, settings)
    acc = last_account(db)
    left = (acc.details or {}).get("plan_searches_left") if acc else None
    errors = list(db.scalars(select(SerpApiRequest).where(SerpApiRequest.status == "error").order_by(SerpApiRequest.id.desc()).limit(10)))
    lines = [
        "# Покрытие Google Sports (SerpApi)", "",
        f"Сформировано: {utcnow().strftime('%Y-%m-%d %H:%M UTC')}. Запросов: сегодня {b.today_used}, в этом месяце {b.month_used} "
        f"(учёт консервативный). Остаток по Account API: {left if left is not None else '—'}"
        + (f", обновление {acc.details.get('plan_renewal_date')}" if acc and acc.details else "") + ".", "",
        "Поддержка engine=google_sports по документации: футбол (ft), баскетбол (bs), хоккей (ih). Волейбола и тенниса в списке видов спорта нет.", "",
        "| Турнир | kgmid | Сопоставление | Таблица | Матчи | Лидеры | Команды |", "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in coverage_rows(db):
        lines.append(f"| {r['name']} (`{r['competition']}`) | {r['kgmid'] or '—'} | {r['status']} | {r['standings']} | {r['games']} | {r['leaders']} | {r['teams']} |")
    lines += ["", "## Проверено реальными запросами 29.11.2026", "",
              "- Ла Лига (`/m/09gqx`, ft): таблица (sn) — да, 20 команд, форма за 5 матчей; матчи (gm) — да, 40 (несколько туров вокруг текущей даты); "
              "лидеры (st) — голы, передачи, жёлтые и красные карточки; игроки (pl) — **нет данных** («Google Sports hasn't returned any results»).",
              "- Порядок команд в матчах футбола: первая — хозяева (сверено по стадионам 6 матчей и по связке с API-Sports).",
              "- КХЛ (`/m/03ykpkx`, ih): таблица — да, 2 конференции × 2 дивизиона, 22 команды; **нет места и названий групп** — место по порядку строк, "
              "группы подписаны «Группа N · дивизион M».",
              "- Волейбол (обычный поиск «Italian SuperLega volleyball standings»): блок sports_results есть, но **таблица пустая** "
              "(только заголовок и даты сезона) — структурированных данных нет.",
              "- Теннис, баскетбольные лиги, НХЛ, матчи хоккея — не проверялись (дневной лимит).",
              "- Account API бесплатный; списание фактических поисков видно в нём с задержкой."]
    if errors:
        lines += ["", "## Последние ошибки", ""] + [f"- {_local(e.created_at)} {e.purpose}: {e.error}" for e in errors]
    return "\n".join(lines) + "\n"
