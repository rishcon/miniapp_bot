"""Импорт футбольных данных Flashscore из сохранённых HAR и их использование в карточке матча.

Сетевых запросов нет (см. app/providers/flashscore/client.py). Порядок импорта:
1. ответы из HAR → source_documents (повтор того же ответа распознаётся по хешу и пропускается);
2. нормализация по категориям → архив (football_matches, команды, игроки, статистика, составы,
   события, коэффициенты, сезоны, снимки таблиц);
3. сопоставление турниров и матчей с каталогом и матчами API-Sports (без объединения только по названию);
4. обновление карточек связанных матчей SPORTIQ.
Ошибка разбора одного ответа не прерывает импорт остальных и не влияет на другие интеграции.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models import Competition, DataSource, ExternalEntityLink, Match, ProviderMatchLink, StandingsSnapshot, SyncRun, utcnow
from app.models.football import (
    FootballMatch,
    MatchIncident,
    MatchLineup,
    MatchPlayerStat,
    MatchTeamStat,
    OddsOpenLatest,
    Player,
    Season,
    SourceDocument,
    Team,
)
from app.providers.flashscore import h2h as fs_h2h
from app.providers.flashscore import lineups as fs_lineups
from app.providers.flashscore import matches as fs_matches
from app.providers.flashscore import odds as fs_odds
from app.providers.flashscore import players as fs_players
from app.providers.flashscore import prematch as fs_prematch
from app.providers.flashscore import standings as fs_standings
from app.providers.flashscore import statistics as fs_stats
from app.providers.flashscore import tournaments as fs_tournaments
from app.providers.flashscore.graphql_parser import parse_momentum
from app.providers.flashscore.har_importer import Document, read_har, summarize
from app.providers.flashscore.models import FORMAT_VERSION, PROVIDER, MatchInfo, Score, TeamRef
from app.services import entity_matching as em

log = logging.getLogger("sportiq.flashscore")

SOURCE_LABEL = "Flashscore"
DATA_SOURCE_ID = "src-flashscore"
TZ = ZoneInfo("Asia/Almaty")
STANDINGS_TTL = timedelta(hours=48)

# Порядок обработки: справочники и списки раньше деталей матча
CATEGORY_ORDER = [
    "seasons", "results", "results_recent", "fixtures", "fixtures_recent", "standings", "detail_header",
    "event_stats_summary", "form_positions", "predicted_lineups", "lineups", "missing_players", "top_scorers",
    "player_stats_meta", "player_stats_values", "summary",
    "team_stats", "h2h", "odds", "odds_bookmaker", "momentum", "commentary",
]
LIST_CATEGORIES = {"seasons", "results", "results_recent", "fixtures", "fixtures_recent", "standings", "h2h"}
IGNORED = {"service", "hashes", "streaming", "highlights", "translations", "detail_config", "odds_menu",
           "momentum_meta", "league_winner_odds", "news_layout", "unknown"}


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ts(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, timezone.utc) if ts else None


def _local(dt: datetime | None) -> str:
    return _utc(dt).astimezone(TZ).strftime("%d.%m.%Y %H:%M") if dt else "—"


def _local_date(dt: datetime | None) -> str:
    return _utc(dt).astimezone(TZ).date().isoformat() if dt else ""


# --- контекст импорта ------------------------------------------------------------------------


class ImportContext:
    def __init__(self, db: Session, run: SyncRun | None, dry_run: bool, competition: str | None, season: str | None) -> None:
        self.db, self.run, self.dry_run = db, run, dry_run
        self.competition_filter, self.season_filter = competition, season
        self.sides: dict[str, dict[str, str]] = {}  # eventId → {eventParticipantId: home/away}
        self.pms_catalog: dict[str, dict[str, dict[str, Any]]] = {}
        self.counts: dict[str, int] = {}
        self.errors: list[str] = []
        self.touched_matches: set[int] = set()

    def inc(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n


# --- турниры ------------------------------------------------------------------------------------


def competition_for_template(db: Session, template_id: str | None) -> str | None:
    if not template_id:
        return None
    link = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "competition",
        ExternalEntityLink.external_id == template_id, ExternalEntityLink.status.in_(("confirmed", "manual", "probable"))))
    return link.internal_ref if link else None


SPORTS = ("football", "hockey", "basketball", "volleyball")  # виды спорта с карточками/подробностями из архива Flashscore


def match_competition(db: Session, template_id: str, country: str | None, name: str | None,
                      sport: str | None = None) -> ExternalEntityLink | None:
    """Турнир Flashscore ↔ каталог: та же страна и все слова названия Flashscore входят в название
    каталога. Один кандидат — probable (подтверждается совпавшим матчем API-Sports), несколько — ambiguous."""
    existing = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "competition",
        ExternalEntityLink.external_id == template_id))
    if existing is not None:
        return existing
    if not name or not country:
        return None
    women = "жен" in name.lower() or "women" in name.lower()
    cands = []
    for comp in db.scalars(select(Competition).where(Competition.sport == (sport or "football"))):
        if em.normalize(comp.country) != em.normalize(country):
            continue
        if not em.tokens(name) <= em.tokens(comp.name):
            continue
        if (comp.gender == "women") != women:
            continue
        cands.append(comp)
    evidence = {"country": country, "name": name, "candidates": [c.id for c in cands]}
    if len(cands) == 1:
        return em.set_link(db, PROVIDER, "competition", cands[0].id, template_id, "probable", name=name, evidence=evidence)
    if len(cands) > 1:
        return em.set_link(db, PROVIDER, "competition", f"unresolved:{template_id}", template_id, "ambiguous", name=name,
                           evidence=evidence)
    return None


def confirm_competition(db: Session, competition_id: str, template_id: str, evidence: dict[str, Any]) -> None:
    link = em.set_link(db, PROVIDER, "competition", competition_id, template_id, "confirmed", evidence=evidence)
    comp = db.get(Competition, competition_id)
    if comp is not None and link.status in ("confirmed", "manual"):
        comp.provider_ids = {**(comp.provider_ids or {}), PROVIDER: template_id}


def _import_seasons(ctx: ImportContext, doc: Document) -> None:
    info = fs_tournaments.parse_seasons(doc.data or {})
    tpl = info.get("templateId")
    if tpl:
        match_competition(ctx.db, tpl, info.get("country"), info.get("name"))
    comp_id = competition_for_template(ctx.db, tpl)
    for s in info["seasons"]:
        if ctx.season_filter and s.get("name") != ctx.season_filter:
            continue
        row = ctx.db.scalar(select(Season).where(Season.provider == PROVIDER, Season.external_id == s["tournamentId"]))
        if row is None:
            row = Season(provider=PROVIDER, external_id=s["tournamentId"])
            ctx.db.add(row)
            ctx.inc("seasons_new")
        row.template_id = s.get("templateId") or tpl
        row.competition_id = comp_id if comp_id and not comp_id.startswith("unresolved:") else row.competition_id
        row.name, row.start_year, row.end_year = s.get("name"), s.get("startYear"), s.get("endYear")
        row.is_current = bool(s.get("isCurrent"))
        row.start_at, row.end_at = _ts(s.get("startTs")), _ts(s.get("endTs"))
        row.stages, row.winners = s.get("stages") or [], s.get("winners") or []
        row.availability = {**(row.availability or {}), "archiveListed": True}
        row.fetched_at = doc.fetched_at
        ctx.inc("seasons")


def season_by_tournament(db: Session, tournament_id: str | None) -> Season | None:
    if not tournament_id:
        return None
    return db.scalar(select(Season).where(Season.provider == PROVIDER, Season.external_id == tournament_id))


# --- матчи --------------------------------------------------------------------------------------


def _team(ctx: ImportContext, ref: TeamRef, country: str | None = None) -> Team | None:
    if not ref.id:
        return None
    return em.ensure_team(ctx.db, PROVIDER, ref.id, ref.name, slug=ref.slug, country=country, logo=ref.logo,
                          short=ref.short_name)


def fm_by_external(db: Session, external_id: str) -> FootballMatch | None:
    return db.scalar(select(FootballMatch).where(FootballMatch.source == PROVIDER, FootballMatch.external_id == external_id))


def _set(obj: Any, field: str, value: Any) -> None:
    if value is not None and value != "":
        setattr(obj, field, value)


def competition_sport(db: Session, competition_id: str | None) -> str | None:
    comp = db.get(Competition, competition_id) if competition_id else None
    return comp.sport if comp else None


def page_sport(path: str | None) -> str | None:
    """Вид спорта по адресу страницы Flashscore: /hockey/... → hockey."""
    head = (path or "").strip("/").split("/", 1)[0]
    return {"football": "football", "hockey": "hockey", "tennis": "tennis", "basketball": "basketball",
            "volleyball": "volleyball"}.get(head)


def _hockey_score(fm: FootballMatch, sc: Score) -> None:
    """Хоккей: BA/BB, BC/BD, BE/BF — периоды, BG/BH — овертайм, AT/AU — основное время (проверено 01.12.2026)."""
    p = sc.parts
    periods = [[p.get(h), p.get(a)] for h, a in (("BA", "BB"), ("BC", "BD"), ("BE", "BF"))]
    extra = {k: v for k, v in (fm.extra or {}).items() if k != "secondHalf"}
    if any(x is not None for pair in periods for x in pair):
        extra["periods"] = periods
    if p.get("BG") is not None or p.get("BH") is not None:
        extra["overtime"] = [p.get("BG"), p.get("BH")]
    if p.get("AT") is not None and p.get("AU") is not None:
        extra["regular"] = [p["AT"], p["AU"]]
    fm.extra = extra


def _basketball_score(fm: FootballMatch, sc: Score) -> None:
    """Баскетбол: BA/BB…BG/BH — 1–4-я четверть, BI/BJ — овертайм(ы), AT/AU — основное время (проверено 01.12.2026)."""
    p = sc.parts
    extra = {k: v for k, v in (fm.extra or {}).items() if k != "secondHalf"}
    quarters = [[p.get(h), p.get(a)] for h, a in (("BA", "BB"), ("BC", "BD"), ("BE", "BF"), ("BG", "BH"))]
    if any(x is not None for q in quarters for x in q):
        extra["periods"] = quarters
    if p.get("BI") is not None or p.get("BJ") is not None:
        extra["overtime"] = [p.get("BI"), p.get("BJ")]
    if p.get("AT") is not None and p.get("AU") is not None:
        extra["regular"] = [p["AT"], p["AU"]]
    fm.extra = extra


def _tennis_score(fm: FootballMatch, sc: Score) -> None:
    """Теннис: AG/AH — сеты; BA/BB, BC/BD, BE/BF, BG/BH, BI/BJ — геймы 1–5-го сета (проверено 01.12.2026)."""
    p = sc.parts
    sets = []
    for h, a in (("BA", "BB"), ("BC", "BD"), ("BE", "BF"), ("BG", "BH"), ("BI", "BJ")):
        if p.get(h) is None or p.get(a) is None:
            break
        sets.append([p[h], p[a]])
    extra = {k: v for k, v in (fm.extra or {}).items() if k != "secondHalf"}
    if sets:
        extra["sets"] = sets
    fm.extra = extra


def upsert_match(ctx: ImportContext, info: MatchInfo, fetched_at: datetime, competition_id: str | None = None,
                 season_id: int | None = None, sport: str | None = None) -> FootballMatch:
    db = ctx.db
    sport = sport or competition_sport(db, competition_id)
    if sport in ("hockey", "tennis", "basketball", "volleyball"):  # таймов нет: BC/BD — 2-й период/сет/четверть/партия
        info.score.ht_home = info.score.ht_away = info.score.sh_home = info.score.sh_away = None
    fm = fm_by_external(db, info.id)
    if fm is None:
        fm = FootballMatch(source=PROVIDER, external_id=info.id, status=info.status, format_version=FORMAT_VERSION,
                           extra={}, details={}, completeness={}, first_seen_at=fetched_at, fetched_at=fetched_at)
        db.add(fm)
        ctx.inc("matches_new")
    newer = _utc(fetched_at) >= (_utc(fm.fetched_at) or fetched_at)
    home, away = _team(ctx, info.home), _team(ctx, info.away)
    _set(fm, "home_team_id", home.id if home else None)
    _set(fm, "away_team_id", away.id if away else None)
    _set(fm, "competition_id", competition_id)
    _set(fm, "season_id", season_id)
    _set(fm, "tournament_name", info.tournament_name)
    _set(fm, "country_name", info.country_name)
    _set(fm, "round", info.round)
    if info.category == "standings_form":
        # LMC в таблице — только дата (полночь UTC), точное время не затирается
        if fm.start_time is None:
            fm.start_time = _ts(info.start_ts)
            fm.extra = {**(fm.extra or {}), "startPrecision": "day"}
    else:
        if fm.start_time is not None and (fm.extra or {}).get("startPrecision") == "day" and info.start_ts:
            fm.extra = {k: v for k, v in (fm.extra or {}).items() if k != "startPrecision"}
        _set(fm, "start_time", _ts(info.start_ts))
    if newer or fm.status in (None, "", "unknown"):
        fm.status = info.status
        _set(fm, "stage_code", info.stage_code)
    sc: Score = info.score
    for field, value in (("home_score", sc.home), ("away_score", sc.away), ("ht_home", sc.ht_home), ("ht_away", sc.ht_away),
                         ("pen_home", sc.pen_home), ("pen_away", sc.pen_away)):
        if value is not None and (newer or getattr(fm, field) is None):
            setattr(fm, field, value)
    for field in ("venue", "city", "referee", "attendance"):
        _set(fm, field, getattr(info, field))
    if info.extra:
        fm.extra = {**(fm.extra or {}), info.category or "list": info.extra}
    if sc.sh_home is not None and sc.sh_away is not None:
        fm.extra = {**(fm.extra or {}), "secondHalf": [sc.sh_home, sc.sh_away]}
    if sport == "hockey" and sc.parts and (newer or not (fm.extra or {}).get("periods")):
        _hockey_score(fm, sc)
    if sport in ("tennis", "volleyball") and sc.parts and (newer or not (fm.extra or {}).get("sets")):
        _tennis_score(fm, sc)  # теннис — геймы по сетам, волейбол — очки по партиям (те же поля BA…BJ)
    if sport == "basketball" and sc.parts and (newer or not (fm.extra or {}).get("periods")):
        _basketball_score(fm, sc)
    if sport and (fm.extra or {}).get("sport") != sport:
        fm.extra = {**(fm.extra or {}), "sport": sport}
    if newer:
        fm.fetched_at = fetched_at
    fm.format_version = FORMAT_VERSION
    db.flush()
    ctx.touched_matches.add(fm.id)
    return fm


def _ensure_event(ctx: ImportContext, event_id: str, fetched_at: datetime) -> FootballMatch:
    fm = fm_by_external(ctx.db, event_id)
    if fm is None:
        fm = upsert_match(ctx, MatchInfo(id=event_id, start_ts=None, status="unknown", status_code=None, stage_code=None,
                                         stage_text=None, home=TeamRef(None, None), away=TeamRef(None, None)), fetched_at)
    return fm


def _import_event_list(ctx: ImportContext, doc: Document) -> None:
    header, events = fs_matches.parse_event_list(doc.body, doc.category)
    hdr = fs_tournaments.parse_list_header(header)
    comp_id = None
    season = None
    if hdr:
        if hdr.get("templateId"):
            match_competition(ctx.db, hdr["templateId"], hdr.get("country"), hdr.get("name"),
                              sport=page_sport((doc.meta or {}).get("page")))
        comp_id = competition_for_template(ctx.db, hdr.get("templateId"))
        if comp_id and comp_id.startswith("unresolved:"):
            comp_id = None
        season = season_by_tournament(ctx.db, hdr.get("tournamentId"))
    if ctx.competition_filter and comp_id != ctx.competition_filter:
        ctx.inc("skipped_by_filter", len(events))
        return
    sport = page_sport((doc.meta or {}).get("page")) or competition_sport(ctx.db, comp_id)
    for info in events:
        upsert_match(ctx, info, doc.fetched_at, comp_id, season.id if season else None, sport=sport)
        ctx.inc("list_events")
    if season is not None:
        season.availability = {**(season.availability or {}), doc.category: len(events)}


# --- таблица ------------------------------------------------------------------------------------


def _standings_competition(ctx: ImportContext, doc: Document) -> tuple[str | None, Season | None]:
    if doc.ref and "_" in doc.ref:
        season = season_by_tournament(ctx.db, doc.ref.split("_")[0])
        return (season.competition_id if season else None), season
    fm = fm_by_external(ctx.db, doc.ref or "") if doc.ref else None
    if fm is None:
        return None, None
    return fm.competition_id, ctx.db.get(Season, fm.season_id) if fm.season_id else None


def standing_row_payload(r: Any) -> dict[str, Any]:
    gf, ga = r.goals_for, r.goals_against
    return {
        "position": r.position, "participant": r.team.name, "teamId": r.team.id, "played": r.played, "wins": r.wins,
        "draws": r.draws, "losses": r.losses, "goalsFor": gf, "goalsAgainst": ga,
        "diff": (f"{gf - ga:+d}" if gf is not None and ga is not None else "—"), "points": r.points,
        "logoUrl": None, "form": [f["result"] for f in r.form[:5]] or None, "note": r.zone_label,
        "zone": {"code": r.zone_code, "label": r.zone_label, "color": r.zone_color} if r.zone_code else None,
        "lastMatches": r.form[:5], "nextMatch": r.next_match, "extra": r.extra,
    }


def _import_standings(ctx: ImportContext, doc: Document) -> None:
    table = fs_standings.parse_standings(doc.body)
    comp_id, season = _standings_competition(ctx, doc)
    # матчи из блока «форма»/«следующий матч» — тоже в архив (без счёта по таймам)
    for row in table.rows:
        for f in [*row.form, *([row.next_match] if row.next_match else [])]:
            if not f.get("eventId"):
                continue
            upcoming = "result" not in f
            info = MatchInfo(id=f["eventId"], start_ts=f.get("startTs"), status="upcoming" if upcoming else "finished",
                             status_code="1" if upcoming else "3", stage_code=None, stage_text=None,
                             home=TeamRef(f.get("homeId"), f.get("home")), away=TeamRef(f.get("awayId"), f.get("away")),
                             score=Score(home=f.get("homeScore"), away=f.get("awayScore")), category="standings_form")
            existing = fm_by_external(ctx.db, info.id)
            if existing is None or existing.status == "unknown":
                upsert_match(ctx, info, doc.fetched_at, comp_id, season.id if season else None)
    if comp_id is None:
        ctx.errors.append(f"standings {doc.ref}: турнир не сопоставлен с каталогом — снимок не сохранён")
        return
    groups = [{"name": table.kind, "title": table.title, "rows": [standing_row_payload(r) for r in table.rows],
               "zones": table.zones, "note": table.tiebreak_note}]
    digest = hashlib.sha256(json.dumps([[r["teamId"], r["played"], r["points"], r["goalsFor"], r["goalsAgainst"]]
                                        for r in groups[0]["rows"]]).encode()).hexdigest()
    last = ctx.db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.competition_id == comp_id,
                                                         StandingsSnapshot.source == PROVIDER)
                         .order_by(StandingsSnapshot.fetched_at.desc()).limit(1))
    if last is not None and (last.season_kgmid == digest):
        ctx.inc("standings_unchanged")
        return
    if last is not None and _utc(last.fetched_at) > _utc(doc.fetched_at):
        # более ранний снимок, чем уже сохранённый: добавляется как исторический, текущий не меняется
        ctx.inc("standings_backfilled")
    ctx.db.add(StandingsSnapshot(competition_id=comp_id, source=PROVIDER, season_name=season.name if season else None,
                                 season_kgmid=digest,  # поле используется как отпечаток содержимого для Flashscore
                                 groups=groups, fetched_at=doc.fetched_at, valid_until=doc.fetched_at + STANDINGS_TTL))
    ctx.inc("standings_snapshots")


# --- детали матча -------------------------------------------------------------------------------


def _import_header(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    hdr = fs_matches.parse_detail_header(doc.body)
    _set(fm, "start_time", _ts(hdr.get("startTs")))
    fm.details = {**(fm.details or {}), "availableTabs": hdr.get("tabs")}


def _import_summary(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    incidents, info, periods = fs_matches.parse_summary(doc.body)
    for field in ("venue", "city", "referee", "attendance"):
        _set(fm, field, info.get(field))
    fm.details = {**(fm.details or {}), "matchInfo": info, "periods": periods}
    for p in periods:
        if p["label"] == "1-й тайм" and p["home"] is not None:
            fm.ht_home, fm.ht_away = p["home"], p["away"]
    for inc in incidents:
        if not inc.id:
            continue
        main = next((p for p in inc.participants if p["role"] in ("goal", "own_goal", "penalty_goal", "yellow_card",
                                                                  "red_card", "second_yellow", "sub_in")), None)
        player = em.ensure_player(ctx.db, PROVIDER, main["playerId"], main["name"]) if main and main.get("playerId") else None
        row = ctx.db.scalar(select(MatchIncident).where(MatchIncident.football_match_id == fm.id,
                                                        MatchIncident.source == PROVIDER, MatchIncident.external_id == inc.id))
        if row is None:
            row = MatchIncident(football_match_id=fm.id, source=PROVIDER, external_id=inc.id)
            ctx.db.add(row)
        row.side, row.period, row.minute, row.added_time = inc.side, inc.period, inc.minute, inc.added_time
        row.minute_text, row.kind, row.player_id = inc.minute_text, inc.kind, player.id if player else None
        row.participants = inc.participants
        row.score_home, row.score_away, row.reason, row.comment = inc.score_home, inc.score_away, inc.reason, inc.comment
        row.fetched_at = doc.fetched_at
        ctx.inc("incidents")


def _import_team_stats(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    lines = fs_stats.unique_stats(fs_stats.parse_team_stats(doc.body))
    ctx.inc("team_stat_rows_raw", len(fs_stats.parse_team_stats(doc.body)))
    existing = {(r.period, r.stat_key): r for r in ctx.db.scalars(select(MatchTeamStat).where(
        MatchTeamStat.football_match_id == fm.id, MatchTeamStat.source == PROVIDER))}
    for line in lines:
        row = existing.get((line.period, line.key))
        if row is None:
            row = MatchTeamStat(football_match_id=fm.id, source=PROVIDER, period=line.period, stat_key=line.key)
            ctx.db.add(row)
        row.provider_stat_id, row.label, row.group_label, row.unit = line.provider_id, line.label, line.group, line.unit
        row.home_value, row.away_value = line.home_value, line.away_value
        row.home_text, row.away_text = line.home_text, line.away_text
        row.home_success, row.home_attempts = line.home_success, line.home_attempts
        row.away_success, row.away_attempts = line.away_success, line.away_attempts
        row.fetched_at = doc.fetched_at
        ctx.inc("team_stats")


def _remember_sides(ctx: ImportContext, doc: Document) -> None:
    sides = fs_odds.participant_sides(doc.data)
    if sides and doc.ref:
        ctx.sides.setdefault(doc.ref, {}).update(sides)


def _import_lineups(ctx: ImportContext, doc: Document, predicted: bool = False) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    _remember_sides(ctx, doc)
    parsed = fs_prematch.parse_predicted_lineups(doc.data or {}) if predicted else fs_lineups.parse_lineups(doc.data or {})
    for lu in parsed:
        if lu.status == "unknown" or not any(p.group == "starter" for p in lu.players):
            ctx.inc("lineups_empty")  # заявки ещё нет — пустой состав не сохраняется и не заменяет вероятный
            continue
        team_id = fm.home_team_id if lu.side == "home" else fm.away_team_id
        players_json = []
        for p in lu.players:
            if not p.id:
                continue
            if p.group != "coach":
                pl = em.ensure_player(ctx.db, PROVIDER, p.id, p.list_name or p.name, slug=p.slug, nationality=p.nationality,
                                      age=p.age, age_at=doc.fetched_at if p.age is not None else None, height_cm=p.height,
                                      shirt_number=p.number, market_value=p.market_value,
                                      market_value_at=doc.fetched_at if p.market_value is not None else None,
                                      average_rating=p.average_rating, current_team_id=team_id,
                                      is_goalkeeper=True if p.is_goalkeeper else None)
                ctx.inc("lineup_players")
            else:
                pl = None
            players_json.append({**asdict(p), "playerId": pl.id if pl else None})
        content = json.dumps([lu.formation, players_json, lu.used_substitutions], sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(content.encode()).hexdigest()
        exists = ctx.db.scalar(select(MatchLineup).where(MatchLineup.football_match_id == fm.id, MatchLineup.side == lu.side,
                                                         MatchLineup.content_hash == digest))
        if exists:
            ctx.inc("lineups_unchanged")
            continue
        kickoff = _utc(fm.start_time)
        known_before = True if kickoff and _utc(doc.fetched_at) < kickoff else None  # после начала — не доказано
        status = lu.status  # predicted — из dplie («Вероятные составы»), confirmed — состав поставщика (dlie2)
        ctx.db.add(MatchLineup(football_match_id=fm.id, source=PROVIDER, side=lu.side, team_id=team_id, status=status,
                               known_before_kickoff=known_before, formation=lu.formation, players=players_json,
                               used_substitutions=lu.used_substitutions, aggregated=lu.aggregated, missing=[],
                               content_hash=digest, fetched_at=doc.fetched_at))
        ctx.inc("lineups")


def _import_predicted(ctx: ImportContext, doc: Document) -> None:
    _import_lineups(ctx, doc, predicted=True)


def _import_form_positions(ctx: ImportContext, doc: Document) -> None:
    """Официальное место команд и последние матчи (со счётом по таймам) — в карточку и архив."""
    _remember_sides(ctx, doc)
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    data = fs_prematch.parse_form_positions(doc.data or {})
    fm.details = {**(fm.details or {}), "positions": {s: v.get("position") for s, v in data.items()},
                  "positionsStageId": next((v.get("stageId") for v in data.values() if v.get("stageId")), None),
                  "positionsFetchedAt": doc.fetched_at.isoformat()}
    for side in data.values():
        for ev in side["last"]:
            if not ev.get("eventId") or None in ev["score"]:
                continue
            ht = ev["firstHalf"] if None not in ev["firstHalf"] else [None, None]
            info = MatchInfo(id=ev["eventId"], start_ts=ev.get("startTs"), status="finished", status_code="3", stage_code=None,
                             stage_text=None, home=TeamRef(ev.get("homeId"), ev.get("home")),
                             away=TeamRef(ev.get("awayId"), ev.get("away")),
                             score=Score(home=ev["score"][0], away=ev["score"][1], ht_home=ht[0], ht_away=ht[1]),
                             category="form_positions")
            existing = fm_by_external(ctx.db, info.id)
            upsert_match(ctx, info, doc.fetched_at, existing.competition_id if existing else None)
            ctx.inc("form_matches")


def _import_top_scorers(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    fm.details = {**(fm.details or {}), "topScorers": fs_prematch.parse_top_scorers(doc.data or {}),
                  "topScorersFetchedAt": doc.fetched_at.isoformat()}


def _import_missing(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    _remember_sides(ctx, doc)
    missing = fs_lineups.parse_missing_players(doc.data or {})
    out = {}
    for side, items in missing.items():
        out[side] = []
        for p in items:
            pl = em.ensure_player(ctx.db, PROVIDER, p.id, p.list_name or p.name, slug=p.slug, nationality=p.nationality) if p.id else None
            out[side].append({"playerId": pl.id if pl else None, "name": p.list_name or p.name, "group": p.group,
                              "reason": p.reason})
            ctx.inc("missing_players")
    fm.details = {**(fm.details or {}), "missing": out, "missingFetchedAt": doc.fetched_at.isoformat()}


def _import_pms_meta(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    ctx.pms_catalog[doc.ref or ""] = fs_players.stat_catalog(doc.data or {})
    teams, profiles = fs_players.parse_player_profiles(doc.data or {})
    for t in teams:
        team = em.ensure_team(ctx.db, PROVIDER, t["id"], t["name"], short=t.get("short")) if t.get("id") else None
        if team is None:
            continue
        if t["side"] == "home":
            fm.home_team_id = fm.home_team_id or team.id
        elif t["side"] == "away":
            fm.away_team_id = fm.away_team_id or team.id
    for p in profiles:
        if not p.id:
            continue
        team = em.team_by_external(ctx.db, PROVIDER, p.team_id) if p.team_id else None
        em.ensure_player(ctx.db, PROVIDER, p.id, p.name, short_name=p.short_name, slug=p.slug, position=p.position,
                         is_goalkeeper=p.is_goalkeeper, current_team_id=team.id if team else None)
        ctx.inc("player_profiles")


def _import_pms_values(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    catalog = ctx.pms_catalog.get(doc.ref or "")
    if catalog is None:
        meta = ctx.db.scalar(select(SourceDocument).where(SourceDocument.provider == PROVIDER, SourceDocument.ref == doc.ref,
                                                          SourceDocument.category == "player_stats_meta")
                             .order_by(SourceDocument.fetched_at.desc()).limit(1))
        catalog = fs_players.stat_catalog(json.loads(meta.body)) if meta else {}
    stats = fs_players.parse_player_stats(doc.data or {}, catalog)
    minutes = fs_players.minutes_played(stats)
    ratings = fs_players.parse_ratings(doc.data or {})
    existing = {(r.player_id, r.stat_key): r for r in ctx.db.scalars(select(MatchPlayerStat).where(
        MatchPlayerStat.football_match_id == fm.id, MatchPlayerStat.source == PROVIDER))}
    player_cache: dict[str, Player] = {}
    types = set()
    for s in stats:
        pl = player_cache.get(s.player_id)
        if pl is None:
            pl = em.ensure_player(ctx.db, PROVIDER, s.player_id, None)
            player_cache[s.player_id] = pl
        types.add(s.type_id)
        row = existing.get((pl.id, s.type_id))
        if row is None:
            row = MatchPlayerStat(football_match_id=fm.id, player_id=pl.id, source=PROVIDER, stat_key=s.type_id)
            ctx.db.add(row)
            existing[(pl.id, s.type_id)] = row
        row.team_id = pl.current_team_id
        row.label, row.group_label, row.unit = s.label, s.group, s.unit
        row.value, row.value_text = s.value, s.value_text
        mins = minutes.get(s.player_id)
        row.played = (mins or 0) > 0 if mins is not None else None
        row.fetched_at = doc.fetched_at
        ctx.inc("player_stats")
    for pid, r in ratings.items():
        pl = player_cache.get(pid)
        if pl is None:
            continue
        key = (pl.id, "FS_RATING")
        row = existing.get(key) or MatchPlayerStat(football_match_id=fm.id, player_id=pl.id, source=PROVIDER, stat_key="FS_RATING")
        if key not in existing:
            ctx.db.add(row)
            existing[key] = row
        row.team_id, row.label, row.unit = pl.current_team_id, "Flashscore Рейтинг", "decimal"
        row.value, row.value_text, row.played = r["rating"], str(r["rating"]) if r["rating"] is not None else None, True
        row.fetched_at = doc.fetched_at
    fm.details = {**(fm.details or {}), "playerStatTypes": len(types), "playerStatPlayers": len(player_cache)}


def _import_h2h(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    rows = fs_h2h.parse_h2h(doc.body)
    ctx.inc("h2h_rows", len(rows))
    for m in fs_h2h.unique_matches(rows):
        if m.id == fm.external_id:
            continue  # текущий матч в истории не нужен
        existing = fm_by_external(ctx.db, m.id)
        comp_id = existing.competition_id if existing else None
        upsert_match(ctx, m, doc.fetched_at, comp_id)
        ctx.inc("h2h_matches")
    fm.details = {**(fm.details or {}), "h2hSections": sorted({f"{r.section}:{r.subsection}" for r in rows})}


def _odds_match(ctx: ImportContext, doc: Document) -> tuple[FootballMatch, dict[str, str]]:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    sides = ctx.sides.get(doc.ref or "") or {}
    if not sides:  # стороны из сохранённого ответа состава/статистики того же матча
        for cat in ("lineups", "event_stats_summary", "missing_players", "form_positions", "predicted_lineups"):
            d = ctx.db.scalar(select(SourceDocument).where(SourceDocument.provider == PROVIDER, SourceDocument.ref == doc.ref,
                                                           SourceDocument.category == cat).limit(1))
            if d:
                sides = fs_odds.participant_sides(json.loads(d.body))
                break
    return fm, sides


def _store_quotes(ctx: ImportContext, fm: FootballMatch, quotes: list[Any], fetched_at: datetime) -> None:
    for q in quotes:
        last = ctx.db.scalar(select(OddsOpenLatest).where(
            OddsOpenLatest.football_match_id == fm.id, OddsOpenLatest.bookmaker_id == q.bookmaker_id,
            OddsOpenLatest.market == q.market, OddsOpenLatest.scope == q.scope, OddsOpenLatest.selection == q.selection,
            (OddsOpenLatest.line == q.line) if q.line is not None else OddsOpenLatest.line.is_(None))
            .order_by(OddsOpenLatest.fetched_at.desc()).limit(1))
        if last is not None and _dec(last.latest) == _dec(q.latest) and _dec(last.opening) == _dec(q.opening) and last.result == q.result:
            ctx.inc("odds_unchanged")
            continue
        ctx.db.add(OddsOpenLatest(football_match_id=fm.id, source=PROVIDER, bookmaker_id=q.bookmaker_id, bookmaker=q.bookmaker,
                                  market=q.market, scope=q.scope, selection=q.selection, line=q.line, opening=q.opening,
                                  latest=q.latest, active=q.active, result=q.result, fetched_at=fetched_at))
        ctx.inc("odds")


def _dec(v: Any) -> float | None:
    return None if v is None else round(float(v), 3)


def _import_odds(ctx: ImportContext, doc: Document) -> None:
    from app.services.flashscore_odds import mirror_to_snapshots, presence_key

    fm, sides = _odds_match(ctx, doc)
    if not sides:
        # Без сторон П1/П2 и форы неотличимы (все исходы 1X2 стали бы «ничьей») — ответ не сохраняем
        ctx.inc("odds_no_sides")
        return
    quotes = fs_odds.parse_odds(doc.data or {}, sides)
    _store_quotes(ctx, fm, quotes, doc.fetched_at)
    # Состав последнего ответа: котировки, которых в нём нет, считаются снятыми с линии
    keys = [presence_key(q.bookmaker_id, q.market, q.scope, q.selection, q.line) for q in quotes]
    if (doc.data or {}).get("_partialGeos"):
        # запрос дополнительного региона не удался — котировки его контор не считаются снятыми
        present = {q.bookmaker_id for q in quotes}
        prev = ((fm.details or {}).get("oddsLast") or {}).get("keys") or []
        keys += [k for k in prev if k[0] not in present]
    fm.details = {**(fm.details or {}), "oddsLast": {"fetchedAt": _utc(doc.fetched_at).isoformat(), "keys": keys}}
    if not ctx.dry_run:
        ctx.db.flush()
        mirror_to_snapshots(ctx.db, fm)


def _touch_odds(ctx: ImportContext, doc: Document) -> None:
    from app.services.flashscore_odds import mirror_to_snapshots

    fm = fm_by_external(ctx.db, doc.ref or "")
    last = ((fm.details or {}).get("oddsLast") or {}) if fm else {}
    if fm is None or not last:
        return
    fm.details = {**(fm.details or {}), "oddsLast": {**last, "fetchedAt": _utc(doc.fetched_at).isoformat()}}
    ctx.db.flush()
    mirror_to_snapshots(ctx.db, fm)


def _import_odds_bookmaker(ctx: ImportContext, doc: Document) -> None:
    fm, sides = _odds_match(ctx, doc)
    quotes = fs_odds.parse_bookmaker_prematch(doc.data or {}, sides)
    fm.details = {**(fm.details or {}), "oddsChanges": {**((fm.details or {}).get("oddsChanges") or {}), **{
        f"{q.bookmaker_id}:{q.selection}": {"change": q.change, "previous": q.previous, "latest": q.latest} for q in quotes}}}


def _import_momentum(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    fm.details = {**(fm.details or {}), "momentum": parse_momentum(doc.data or {})}


def _import_commentary(ctx: ImportContext, doc: Document) -> None:
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    items = fs_matches.parse_commentary(doc.body)
    fm.details = {**(fm.details or {}), "commentaryCount": len(items),
                  "commentaryKinds": sorted({i["kind"] for i in items if i["kind"]})}


def _import_event_stats_summary(ctx: ImportContext, doc: Document) -> None:
    _remember_sides(ctx, doc)
    fm = _ensure_event(ctx, doc.ref or "", doc.fetched_at)
    summary = fs_stats.parse_graphql_summary_stats(doc.data or {})
    fm.details = {**(fm.details or {}), "statsSummary": summary}
    # Сводная статистика (весь матч) — в общую таблицу показателей, если полной статистики нет
    full = ctx.db.scalar(select(MatchTeamStat.id).where(MatchTeamStat.football_match_id == fm.id,
                                                        MatchTeamStat.source == PROVIDER,
                                                        MatchTeamStat.group_label != SUMMARY_GROUP).limit(1))
    if full is not None or not summary:
        return
    home, away = summary.get("home") or {}, summary.get("away") or {}
    for gtype, key in SUMMARY_KEYS.items():
        h, a = home.get(gtype), away.get(gtype)
        if not h and not a:
            continue
        row = ctx.db.scalar(select(MatchTeamStat).where(MatchTeamStat.football_match_id == fm.id, MatchTeamStat.source == PROVIDER,
                                                        MatchTeamStat.period == "match", MatchTeamStat.stat_key == key))
        if row is None:
            row = MatchTeamStat(football_match_id=fm.id, source=PROVIDER, period="match", stat_key=key)
            ctx.db.add(row)
        row.label = (h or a)["label"]
        row.group_label, row.provider_stat_id = SUMMARY_GROUP, gtype
        row.unit = ("xg" if key == "expected_goals" else "percent" if key in ("ball_possession", "field_goals_pct")
                    else "count")
        row.home_value, row.away_value = (h or {}).get("value"), (a or {}).get("value")
        row.home_text, row.away_text = (h or {}).get("text"), (a or {}).get("text")
        row.fetched_at = doc.fetched_at
        ctx.inc("team_stats_summary")


SUMMARY_GROUP = "Сводка поставщика"
# type в GraphQL findEventById.stats → ключ SPORTIQ (сверено с df_st того же матча, HAR 30.11.2026)
SUMMARY_KEYS = {"expected_goals": "expected_goals", "ball_possession": "ball_possession", "goal_attempts": "shots_total",
                "big_chances": "big_chances", "touches_in_opposition_box": "touches_in_opposition_box",
                # хоккей (dsos2, HAR 01.12.2026): броски в створ, мимо, заблокированные
                "shots_on_goal": "shots_on_goal", "shots_off_goal": "shots_off_goal", "blocked_shots": "blocked_shots",
                # баскетбол (dsos2, HAR 01.12.2026): броски с игры, процент, подборы
                "field_goals_attempted": "field_goals_attempted", "field_goals_pct": "field_goals_pct",
                "total_rebounds": "total_rebounds"}


HANDLERS = {
    "seasons": _import_seasons, "results": _import_event_list, "results_recent": _import_event_list,
    "fixtures": _import_event_list, "fixtures_recent": _import_event_list, "standings": _import_standings,
    "detail_header": _import_header, "summary": _import_summary, "team_stats": _import_team_stats,
    "lineups": _import_lineups, "missing_players": _import_missing, "player_stats_meta": _import_pms_meta,
    "player_stats_values": _import_pms_values, "h2h": _import_h2h, "odds": _import_odds,
    "odds_bookmaker": _import_odds_bookmaker, "momentum": _import_momentum, "commentary": _import_commentary,
    "event_stats_summary": _import_event_stats_summary, "predicted_lineups": _import_predicted,
    "form_positions": _import_form_positions, "top_scorers": _import_top_scorers,
}


# --- сопоставление с матчами API-Sports --------------------------------------------------------


def _fs_names(team: Team | None) -> list[str | None]:
    if team is None:
        return []
    return [team.name, (team.slug or "").replace("-", " ") or None, team.name_en, *(team.aliases or [])]


def link_fixtures(db: Session, fm_ids: set[int] | None = None) -> dict[str, int]:
    """Матч Flashscore ↔ матч SPORTIQ: время ±15 мин, тот же турнир (если известен) и совместимые
    названия обеих команд → confirmed. Совпала одна команда при единственном кандидате → probable (ручная проверка)."""
    stats = {"linked": 0, "probable": 0, "already": 0}
    stmt = select(FootballMatch).where(FootballMatch.source == PROVIDER, FootballMatch.start_time.is_not(None))
    if fm_ids is not None:
        stmt = stmt.where(FootballMatch.id.in_(fm_ids))
    for fm in db.scalars(stmt):
        if fm.match_id:
            stats["already"] += 1
            continue
        manual = db.scalar(select(ExternalEntityLink).where(
            ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "match",
            ExternalEntityLink.external_id == fm.external_id, ExternalEntityLink.status == "manual"))
        if manual is not None and db.get(Match, manual.internal_ref) is not None:
            _confirm_pair(db, fm, db.get(Match, manual.internal_ref),
                          db.get(Team, fm.home_team_id) if fm.home_team_id else None,
                          db.get(Team, fm.away_team_id) if fm.away_team_id else None)
            stats["linked"] += 1
            continue
        start = _utc(fm.start_time)
        sport = competition_sport(db, fm.competition_id) or (fm.extra or {}).get("sport") or "football"
        if sport == "tennis":
            continue  # теннис связывается по игрокам (services/flashscore_tennis.py)
        cands = [m for m in db.scalars(select(Match).where(
            Match.sport == sport, Match.is_demo.is_(False),
            Match.start_time >= start - em.MATCH_TIME_TOLERANCE, Match.start_time <= start + em.MATCH_TIME_TOLERANCE))
            if fm.competition_id is None or m.competition_id == fm.competition_id]
        if not cands:
            continue
        home, away = db.get(Team, fm.home_team_id) if fm.home_team_id else None, db.get(Team, fm.away_team_id) if fm.away_team_id else None
        full, partial = [], []
        for m in cands:
            h = em.any_compatible(_fs_names(home), [m.payload.get("participantA")])
            a = em.any_compatible(_fs_names(away), [m.payload.get("participantB")])
            (full if h and a else partial if h or a else []).append((m, h, a))
        if len(full) == 1:
            _confirm_pair(db, fm, full[0][0], home, away)
            stats["linked"] += 1
        elif len(full) > 1 or len(partial) == 1:
            target = (full or partial)[0][0]
            em.set_link(db, PROVIDER, "match", target.id, fm.external_id, "ambiguous" if len(full) > 1 else "probable",
                        name=f"{home.name if home else '?'} — {away.name if away else '?'}",
                        evidence={"candidates": [x[0].id for x in (full or partial)], "start": start.isoformat(),
                                  "apiNames": [target.payload.get("participantA"), target.payload.get("participantB")]})
            stats["probable"] += 1
    return stats


def _confirm_pair(db: Session, fm: FootballMatch, m: Match, home: Team | None, away: Team | None,
                  sides_ok: tuple[bool, bool] = (True, True), rule: str = "time±15m+both_teams") -> None:
    fm.match_id = m.id
    if db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER, ProviderMatchLink.sport == m.sport,
                                                 ProviderMatchLink.external_id == fm.external_id)) is None:
        db.add(ProviderMatchLink(provider=PROVIDER, sport=m.sport, external_id=fm.external_id, match_id=m.id,
                                 source_updated_at=fm.fetched_at))
    em.set_link(db, PROVIDER, "match", m.id, fm.external_id, "confirmed",
                evidence={"start": _utc(fm.start_time).isoformat(), "rule": rule})
    prov = m.payload.get("provider") or {}
    api_names = (prov.get("apiNames") or [m.payload.get("participantA"), m.payload.get("participantB")])
    for team, api_id, api_name, ok in ((home, prov.get("homeId"), api_names[0], sides_ok[0]),
                                       (away, prov.get("awayId"), api_names[1], sides_ok[1])):
        if team is None or api_id in (None, ""):
            continue
        # команда подтверждается, только если её название совместимо; иначе — ручная проверка
        em.set_link(db, "api-sports", "team", f"team:{team.id}", f"{m.sport}:{api_id}", "confirmed" if ok else "probable",
                    name=api_name, evidence={"fixture": {"flashscore": fm.external_id, "sportiq": m.id}, "rule": rule})
        team.name_en = team.name_en or api_name
    if fm.competition_id and fm.competition_id == m.competition_id:
        tpl = db.scalar(select(Season.template_id).where(Season.id == fm.season_id)) if fm.season_id else None
        link = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER,
                                                          ExternalEntityLink.entity_type == "competition",
                                                          ExternalEntityLink.internal_ref == fm.competition_id))
        if link and link.external_id:
            confirm_competition(db, fm.competition_id, tpl or link.external_id,
                                {"fixture": {"flashscore": fm.external_id, "sportiq": m.id}})


WIDE_TIME_TOLERANCE = timedelta(hours=3)


def merge_api_cards(db: Session, sports: tuple[str, ...] = ("football",)) -> dict[str, int]:
    """Старые футбольные карточки API-Sports без связи с Flashscore: тот же турнир, время ±15 мин и хотя бы
    одна совместимая команда при единственном таком кандидате → связь. Если у матча Flashscore уже есть
    своя карточка (дубль) и на неё не ссылаются экспрессы — дубль удаляется, остаётся старая карточка."""
    from app.models import ExpressItem

    stats = {"linked": 0, "duplicates_removed": 0, "ambiguous": 0}
    linked = {mid for (mid,) in db.execute(select(FootballMatch.match_id).where(FootballMatch.match_id.is_not(None)))}
    for m in db.scalars(select(Match).where(Match.sport.in_(sports), Match.is_demo.is_(False), Match.id.like("as-%"))):
        if m.id in linked:
            continue
        start = _utc(m.start_time)
        cands = list(db.scalars(select(FootballMatch).where(
            FootballMatch.source == PROVIDER, FootballMatch.competition_id == m.competition_id,
            FootballMatch.start_time >= start - WIDE_TIME_TOLERANCE, FootballMatch.start_time <= start + WIDE_TIME_TOLERANCE)))
        api = (m.payload.get("provider") or {}).get("apiNames") or [m.payload.get("participantA"), m.payload.get("participantB")]
        scored = []
        for fm in cands:
            h = em.any_compatible(_fs_names(db.get(Team, fm.home_team_id) if fm.home_team_id else None), [api[0]])
            a = em.any_compatible(_fs_names(db.get(Team, fm.away_team_id) if fm.away_team_id else None), [api[1]])
            close = abs(_utc(fm.start_time) - start) <= em.MATCH_TIME_TOLERANCE
            # время у поставщиков может расходиться (перенос, ошибка часового пояса): дальше ±15 мин — только
            # при совпадении обеих команд (01.12.2026: «Маккаби Ашдод — Руселаре» 18:00 у API-Sports, 19:00 у Flashscore)
            if (h and a) or (close and (h or a)):
                scored.append((h and a, h, a, fm))
        full = [x for x in scored if x[0]]
        pick = full if full else scored
        if len(pick) != 1:
            stats["ambiguous"] += bool(pick)
            continue
        _, h, a, fm = pick[0]
        old = fm.match_id
        if old and old != m.id:
            dup = db.get(Match, old)
            if dup is not None:
                if db.scalar(select(ExpressItem.id).where(ExpressItem.match_id == dup.id).limit(1)) is not None:
                    continue
                db.query(ProviderMatchLink).filter(ProviderMatchLink.match_id == dup.id).delete()
                db.delete(dup)
                stats["duplicates_removed"] += 1
        # английские названия API-Sports сохраняются в provider — для сопоставления и отката
        m.payload = {**m.payload, "provider": {**(m.payload.get("provider") or {}), "apiNames": api}}
        _confirm_pair(db, fm, m, db.get(Team, fm.home_team_id) if fm.home_team_id else None,
                      db.get(Team, fm.away_team_id) if fm.away_team_id else None, sides_ok=(h, a),
                      rule="competition+time±15m+" + ("both_teams" if h and a else "one_team_unique"))
        stats["linked"] += 1
    db.commit()
    return stats


# --- импорт целиком -------------------------------------------------------------------------------


def _store(ctx: ImportContext, doc: Document, source_file: str | None) -> tuple[SourceDocument | None, bool]:
    row = ctx.db.scalar(select(SourceDocument).where(SourceDocument.provider == PROVIDER, SourceDocument.category == doc.category,
                                                     SourceDocument.content_hash == doc.content_hash))
    if row is not None:
        return row, False
    row = SourceDocument(provider=PROVIDER, category=doc.category, ref=doc.ref, url=doc.url, params=doc.params,
                         content_hash=doc.content_hash, format_version=FORMAT_VERSION, body=doc.body,
                         source_file=source_file, fetched_at=doc.fetched_at,
                         import_run_id=ctx.run.id if ctx.run else None)
    ctx.db.add(row)
    ctx.db.flush()
    return row, True


def import_documents(db: Session, docs: list[Document], *, source_file: str | None = None, dry_run: bool = False,
                     force: bool = False, competition: str | None = None, season: str | None = None,
                     kind: str = "har_import", refresh: bool = True) -> dict[str, Any]:
    run = None
    if not dry_run:
        run = SyncRun(provider=PROVIDER, sport="football", kind=kind, params={"file": source_file, "force": force})
        db.add(run)
        db.flush()
    ctx = ImportContext(db, run, dry_run, competition, season)
    order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    processed = skipped = unchanged = 0
    for doc in sorted(docs, key=lambda d: (order.get(d.category, 99), d.fetched_at)):
        if doc.category in IGNORED or doc.category not in HANDLERS:
            skipped += 1
            continue
        stored, new = _store(ctx, doc, source_file)
        if not new and stored is not None and stored.status == "error":
            new = True  # прошлый разбор упал — обработать повторно
            stored.status, stored.error = "ok", None
        if not new and not force:
            unchanged += 1
            if doc.category in ("lineups", "event_stats_summary", "missing_players", "form_positions", "predicted_lineups"):
                _remember_sides(ctx, doc)
            if doc.category == "player_stats_meta":
                ctx.pms_catalog[doc.ref or ""] = fs_players.stat_catalog(doc.data or {})
            if doc.category == "odds" and not dry_run:
                _touch_odds(ctx, doc)  # котировки те же, но проверены сейчас — время получения обновляется
            continue
        sp = db.begin_nested()
        try:
            HANDLERS[doc.category](ctx, doc)
            sp.commit()
            processed += 1
        except Exception as exc:  # noqa: BLE001 — один ответ не должен ронять импорт
            sp.rollback()
            log.exception("flashscore: ошибка разбора %s", doc.category)
            ctx.errors.append(f"{doc.category} {doc.ref}: {type(exc).__name__}: {exc}")
            if stored is not None and stored.id:
                again = db.get(SourceDocument, stored.id)
                if again is not None:
                    again.status, again.error = "error", str(exc)[:500]
    if ctx.touched_matches:
        links = link_fixtures(db, ctx.touched_matches)
    elif processed and any(d.category in LIST_CATEGORIES for d in docs):
        links = link_fixtures(db, None)  # списки матчей: досвязать и ранее загруженные (появились новые карточки)
    else:
        # только подробности матча (коэффициенты, составы…) или страница не изменилась — новых матчей нет;
        # полный обход архива (~15–25 с) держал блокировку записи SQLite, и «Обновить» в приложении ждал его
        links = {"linked": 0, "probable": 0, "already": 0}
    report = {"documents": len(docs), "processed": processed, "unchanged": unchanged, "ignored": skipped,
              "counts": ctx.counts, "links": links, "errors": ctx.errors}
    if dry_run:
        db.rollback()
        report["dryRun"] = True
        return report
    report["cardsUpdated"] = refresh_cards(db) if refresh else 0
    run.status = "ok" if not ctx.errors else "partial"
    run.finished_at = utcnow()
    run.items_received, run.items_saved = len(docs), processed
    run.details = {k: v for k, v in report.items() if k != "errors"} | {"errors": ctx.errors[:20]}
    _touch_source(db, from_network=source_file is None)
    db.commit()
    return report


def import_har(db: Session, path: str | Path, **kw: Any) -> dict[str, Any]:
    docs = read_har(path)
    return import_documents(db, docs, source_file=Path(path).name, **kw)


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


NON_FOOTBALL_DIRS = {"hockey", "basketball", "volleyball", "tennis", "хоккей", "баскетбол", "волейбол", "теннис"}


def is_football_har_path(folder: Path, path: Path) -> bool:
    """Импорт HAR рассчитан на футбол: файлы из подпапок других видов спорта пропускаются (их HAR — для изучения)."""
    try:
        parts = path.relative_to(folder).parts[:-1]
    except ValueError:
        parts = path.parts
    return not any(p.lower() in NON_FOOTBALL_DIRS for p in parts)


def import_new_files(db: Session, folder: Path) -> list[str]:
    """Импорт HAR-файлов, которые ещё не импортировались (по SHA-256 файла). Только локальные файлы."""
    done = []
    seen = {r.params.get("fileHash") for r in db.scalars(select(SyncRun).where(SyncRun.provider == PROVIDER,
                                                                                SyncRun.kind == "har_import"))}
    for path in sorted(folder.rglob("*.har")):
        if not is_football_har_path(folder, path):
            continue
        digest = file_digest(path)
        if digest in seen:
            continue
        try:
            report = import_har(db, path)
            run = db.scalar(select(SyncRun).where(SyncRun.provider == PROVIDER, SyncRun.kind == "har_import")
                            .order_by(SyncRun.id.desc()).limit(1))
            if run is not None:
                run.params = {**(run.params or {}), "fileHash": digest}
                db.commit()
            done.append(path.name)
            log.info("flashscore: %s — обработано %s ответов", path.name, report.get("processed"))
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("flashscore: файл %s не импортирован", path.name)
            db.add(SyncRun(provider=PROVIDER, sport="football", kind="har_import", status="error",
                           params={"file": path.name, "fileHash": digest}, finished_at=utcnow(),
                           error="ошибка импорта — см. журнал worker"))
            db.commit()
    return done


def inspect_har(path: str | Path) -> dict[str, Any]:
    return summarize(read_har(path))


def _touch_source(db: Session, from_network: bool = False) -> None:
    src = db.get(DataSource, DATA_SOURCE_ID)
    if src is None:
        src = DataSource(id=DATA_SOURCE_ID, name="Flashscore", scope="Футбол: таблицы, матчи, статистика, составы, игроки, H2H, "
                                                                     "события, коэффициенты (импорт сохранённых ответов)",
                         status="degraded", is_demo=False)
        db.add(src)
    src.last_sync = utcnow()
    if from_network:
        # сетевой сбор: статус ведёт update_source_status (отказы доступа → degraded); успешный импорт — online
        if src.status != "offline":
            src.status = "online"
        return
    # импорт HAR без сетевого сбора: данные есть, но обновляются только вручную
    from app.config import get_settings

    if not get_settings().flashscore_network_allowed:
        src.status = "degraded"


# --- карточка матча -----------------------------------------------------------------------------


def linked_fm(db: Session, match: Match) -> FootballMatch | None:
    return db.scalar(select(FootballMatch).where(FootballMatch.match_id == match.id, FootballMatch.source == PROVIDER))


def match_teams(db: Session, match: Match) -> tuple[Team | None, Team | None]:
    fm = linked_fm(db, match)
    if fm is not None:
        return (db.get(Team, fm.home_team_id) if fm.home_team_id else None,
                db.get(Team, fm.away_team_id) if fm.away_team_id else None)
    prov = match.payload.get("provider") or {}
    return em.api_sports_team(db, prov.get("homeId")), em.api_sports_team(db, prov.get("awayId"))


def team_history(db: Session, team_id: int, before: datetime, limit: int | None = None,
                 exclude_external: str | None = None) -> list[FootballMatch]:
    """Завершённые матчи команды строго до момента `before` (без текущего и последующих)."""
    stmt = (select(FootballMatch).where(or_(FootballMatch.home_team_id == team_id, FootballMatch.away_team_id == team_id),
                                        FootballMatch.status == "finished", FootballMatch.start_time < before,
                                        FootballMatch.home_score.is_not(None),
                                        FootballMatch.away_score.is_not(None))
            .order_by(FootballMatch.start_time.desc()))
    rows = [r for r in db.scalars(stmt) if r.external_id != exclude_external]
    return rows[:limit] if limit else rows


def _team_name(db: Session, team_id: int | None) -> str:
    t = db.get(Team, team_id) if team_id else None
    return t.name if t else "—"


def _recent_entry(db: Session, fm: FootballMatch, team_id: int) -> dict[str, Any]:
    home = fm.home_team_id == team_id
    mine, theirs = (fm.home_score, fm.away_score) if home else (fm.away_score, fm.home_score)
    pm, pt = (fm.pen_home, fm.pen_away) if home else (fm.pen_away, fm.pen_home)
    outcome = "W" if mine > theirs else "L" if mine < theirs else ("W" if pm is not None and pt is not None and pm > pt else
                                                                   "L" if pm is not None and pt is not None and pm < pt else "D")
    score = f"{mine}:{theirs}" + (f" (пен. {pm}:{pt})" if pm is not None and pt is not None else "")
    return {"date": _local_date(fm.start_time), "opponent": _team_name(db, fm.away_team_id if home else fm.home_team_id),
            "homeOrAway": "home" if home else "away", "score": score, "outcome": outcome,
            "tournament": fm.tournament_name or "", "source": "flashscore"}


def _h2h(db: Session, a: int, b: int, before: datetime, exclude: str | None, limit: int = 5) -> list[dict[str, Any]]:
    rows = [r for r in db.scalars(select(FootballMatch).where(
        or_((FootballMatch.home_team_id == a) & (FootballMatch.away_team_id == b),
            (FootballMatch.home_team_id == b) & (FootballMatch.away_team_id == a)),
        FootballMatch.status == "finished", FootballMatch.start_time < before, FootballMatch.home_score.is_not(None),
        FootballMatch.away_score.is_not(None))
        .order_by(FootballMatch.start_time.desc())) if r.external_id != exclude][:limit]
    out = []
    for r in rows:
        winner = "home" if r.home_score > r.away_score else "away" if r.home_score < r.away_score else "draw"
        if winner == "draw" and r.pen_home is not None and r.pen_away is not None and r.pen_home != r.pen_away:
            winner = "home" if r.pen_home > r.pen_away else "away"
        score = f"{r.home_score}:{r.away_score}" + (f" (пен. {r.pen_home}:{r.pen_away})" if r.pen_home is not None else "")
        out.append({"date": _local_date(r.start_time), "tournament": r.tournament_name or "",
                    "homeTeam": _team_name(db, r.home_team_id), "awayTeam": _team_name(db, r.away_team_id),
                    "score": score, "winner": winner})
    return out


def standings_block(db: Session, match: Match, home: Team | None, away: Team | None) -> tuple[list[dict[str, Any]], str, datetime] | None:
    snap = db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.competition_id == match.competition_id,
                                                     StandingsSnapshot.source == PROVIDER)
                     .order_by(StandingsSnapshot.fetched_at.desc()).limit(1))
    if snap is None:
        return None
    ours = {em.team_external_id(db, t.id, PROVIDER) for t in (home, away) if t} - {None}
    rows = []
    for g in snap.groups:
        for r in g["rows"]:
            rows.append({k: r.get(k) for k in ("position", "participant", "played", "wins", "draws", "losses", "diff",
                                               "points", "goalsFor", "goalsAgainst", "form", "note")}
                        | {"group": None, "isHighlighted": r.get("teamId") in ours, "logoUrl": None})
    stale = utcnow() > _utc(snap.valid_until)
    source = f"{SOURCE_LABEL}, сезон {snap.season_name or '—'}, получено {_local(snap.fetched_at)}"
    if stale:
        source += " — данные устарели (новый импорт не выполнялся)"
    return rows, source, _utc(snap.fetched_at)


def apply_card_blocks(db: Session, match: Match, payload: dict[str, Any]) -> dict[str, Any]:
    """Дополняет payload карточки данными архива. Матчи истории — строго до начала матча."""
    if match.sport not in SPORTS:
        return payload
    home, away = match_teams(db, match)
    fm = linked_fm(db, match)
    before = _utc(match.start_time)
    exclude = fm.external_id if fm else None
    used = False
    # Названия команд — по-русски из Flashscore, эмблемы — локальные копии (если уже скачаны)
    for team, name_key, logo_key in ((home, "participantA", "participantALogoUrl"), (away, "participantB", "participantBLogoUrl")):
        if team is None:
            continue
        payload[name_key] = team.name
        if team.logo_url and team.logo_url.startswith("/media/"):
            payload[logo_key] = team.logo_url
    if payload.get("lineups"):
        payload["lineups"] = {**payload["lineups"], "sideAName": payload.get("participantA"), "sideBName": payload.get("participantB")}
    if home and away:
        ra = [_recent_entry(db, r, home.id) for r in team_history(db, home.id, before, 5, exclude)]
        rb = [_recent_entry(db, r, away.id) for r in team_history(db, away.id, before, 5, exclude)]
        if len(ra) + len(rb) > len(payload.get("recentA") or []) + len(payload.get("recentB") or []):
            payload["recentA"], payload["recentB"] = ra, rb
            payload["recentSource"] = ("Рассчитано SPORTIQ по результатам Flashscore: все турниры, только матчи "
                                       "до начала этой игры")
            used = True
        h2h = _h2h(db, home.id, away.id, before, exclude)
        if h2h and len(h2h) >= len(payload.get("headToHead") or []):
            payload["headToHead"] = h2h
            payload["headToHeadSource"] = f"{SOURCE_LABEL}: очные встречи во всех турнирах"
            used = True
    table = standings_block(db, match, home, away)
    if table:
        rows, source, fetched = table
        google_newer = bool(payload.get("standings")) and "Google" in (payload.get("standingsSource") or "") and \
            "устарели" not in (payload.get("standingsSource") or "") and _google_fetched(db, match) > fetched
        if not google_newer:
            payload["standings"], payload["standingsSource"] = rows, source
            used = True
    elif home and away and match.sport == "football":  # очки за победу в ОТ/по буллитам в хоккее иные — не считаем
        computed = computed_standings(db, match, fm, home, away)
        if computed is not None:
            payload["standings"], payload["standingsSource"] = computed
            used = True
    positions = ((fm.details or {}).get("positions") or {}) if fm else {}
    if positions and not table and any(positions.values()):
        names = {"home": payload.get("participantA"), "away": payload.get("participantB")}
        # места команд матча — когда полной таблицы нет (показываются блоком «Место в таблице»)
        payload["standingsPositions"] = [{"participant": names[s], "position": int(p), "side": s}
                                         for s, p in sorted(positions.items(), key=lambda kv: int(kv[1] or 999))
                                         if p and s in names]
        text = "; ".join(f"{names[s]} — {p}-е место" for s, p in positions.items() if p and s in names)
        payload["standingsSource"] = (f"Официальное место в таблице (Flashscore): {text}. "
                                      + (payload.get("standingsSource") or ""))
        used = True
    if fm is not None:
        lineups = latest_lineups(db, fm)
        if lineups:
            payload["lineups"] = lineup_block(db, match, fm, lineups)
            used = True
        miss = (fm.details or {}).get("missing")
        if miss and not payload.get("injuries"):
            payload["injuries"] = {
                "sideA": [{"name": p["name"], "role": "", "status": "out" if p["group"] == "missing" else "questionable",
                           "reason": p.get("reason")} for p in miss.get("home", [])],
                "sideB": [{"name": p["name"], "role": "", "status": "out" if p["group"] == "missing" else "questionable",
                           "reason": p.get("reason")} for p in miss.get("away", [])],
                "source": f"{SOURCE_LABEL}, отсутствующие игроки", "fetchedAt": (fm.details or {}).get("missingFetchedAt")}
        has_details = any(db.scalar(select(model.id).where(model.football_match_id == fm.id).limit(1)) is not None
                          for model in (MatchTeamStat, MatchLineup, MatchPlayerStat, MatchIncident))
        # «available» — только если есть подробные данные (статистика, состав, игроки или события)
        payload["footballDetails"] = {"available": has_details, "source": SOURCE_LABEL,
                                      "fetchedAt": _utc(fm.fetched_at).isoformat(), "externalId": fm.external_id}
        used = True
    if used:
        sources = [s for s in payload.get("sources") or [] if s.get("id") != DATA_SOURCE_ID]
        sources.append({"id": DATA_SOURCE_ID, "name": "Flashscore", "category": "Статистика и составы (импорт HAR)",
                        "url": "https://www.flashscorekz.com/", "updatedAt": _utc(fm.fetched_at).isoformat() if fm else utcnow().isoformat(),
                        "reliability": "medium"})
        payload["sources"] = sources
    return payload


CONFERENCE_LEAGUES = {"fb-usa-mls"}


def computed_standings(db: Session, match: Match, fm: FootballMatch | None, home: Team, away: Team
                       ) -> tuple[list[dict[str, Any]], str] | None:
    """Расчётная таблица по результатам; полная — показывается с пометкой «расчёт SPORTIQ», неполная — только причина."""
    from app.services.football_metrics import compute_table

    if match.competition_id in CONFERENCE_LEAGUES:
        return None  # две конференции и плей-офф — одна общая таблица неверна; показываются места команд
    season_id = fm.season_id if fm else None
    if season_id is None:
        season = db.scalar(select(Season).where(Season.competition_id == match.competition_id, Season.is_current.is_(True)))
        season_id = season.id if season else None
    t = compute_table(db, match.competition_id, season_id)
    if t is None:
        return None
    if not t["complete"]:
        miss = ", ".join(str(x) for x in t["missingRounds"]) or "неизвестно"
        return [], (f"Таблица поставщика недоступна (закрытый ресурс). Расчёт SPORTIQ по {t['matches']} матчам неполон — "
                    f"не хватает результатов туров: {miss}; неполная таблица не показывается.")
    names = {tid: _team_name(db, tid) for tid in (r["teamId"] for r in t["rows"])}
    rows = []
    for r in t["rows"]:
        gd = r["goalsFor"] - r["goalsAgainst"]
        rows.append({"position": r["position"], "participant": names[r["teamId"]], "played": r["played"], "wins": r["wins"],
                     "draws": r["draws"], "losses": r["losses"], "diff": f"{gd:+d}", "points": r["points"],
                     "goalsFor": r["goalsFor"], "goalsAgainst": r["goalsAgainst"], "form": r["form"],
                     "note": f"дома {r['home'][0]}-{r['home'][1]}-{r['home'][2]}, в гостях {r['away'][0]}-{r['away'][1]}-{r['away'][2]}",
                     "group": None, "logoUrl": None, "isHighlighted": r["teamId"] in (home.id, away.id)})
    return rows, (f"Расчёт SPORTIQ по {t['matches']} результатам Flashscore (не официальная таблица). {t['rule']}")


def _google_fetched(db: Session, match: Match) -> datetime:
    snap = db.scalar(select(StandingsSnapshot).where(StandingsSnapshot.competition_id == match.competition_id,
                                                     StandingsSnapshot.source == "google_sports")
                     .order_by(StandingsSnapshot.fetched_at.desc()).limit(1))
    return _utc(snap.fetched_at) if snap else datetime.min.replace(tzinfo=timezone.utc)


def latest_lineups(db: Session, fm: FootballMatch) -> dict[str, MatchLineup]:
    """Последняя версия состава по сторонам; подтверждённый состав важнее вероятного."""
    out: dict[str, MatchLineup] = {}
    for row in db.scalars(select(MatchLineup).where(MatchLineup.football_match_id == fm.id).order_by(MatchLineup.fetched_at)):
        if row.status == "unknown":
            continue  # пустые версии (сохранённые до 30.11.2026) не показываются
        cur = out.get(row.side)
        if cur is not None and cur.status != "predicted" and row.status == "predicted":
            continue
        out[row.side] = row
    return out


def lineup_block(db: Session, match: Match, fm: FootballMatch, lineups: dict[str, MatchLineup]) -> dict[str, Any]:
    def players(side: str) -> list[dict[str, Any]]:
        row = lineups.get(side)
        if row is None:
            return []
        out = []
        for p in row.players:
            if p["group"] not in ("starter", "substitute"):
                continue
            role = ("Капитан, " if p.get("is_captain") else "") + ("вратарь" if p.get("is_goalkeeper") else "")
            out.append({"name": p.get("list_name") or p.get("name"), "role": role.strip(", ") or ("запасной" if p["group"] == "substitute" else ""),
                        "status": "starting" if p["group"] == "starter" else "questionable"})
        return out

    def squad(side: str) -> dict[str, Any] | None:
        """Стартовый состав в цифрах: стоимость, средний возраст и рост (если известны у большинства игроков)."""
        row = lineups.get(side)
        if row is None:
            return None
        st = [p for p in row.players if p.get("group") == "starter"]
        need = max(5, round(len(st) * 0.8))
        vals = [p["market_value"] for p in st if p.get("market_value")]
        ages = [p["age"] for p in st if p.get("age")]
        heights = [p["height"] for p in st if p.get("height")]
        out = {"value": sum(vals) if len(vals) >= need else None,
               "age": round(sum(ages) / len(ages), 1) if len(ages) >= need else None,
               "height": round(sum(heights) / len(heights)) if len(heights) >= need else None,
               "players": len(st), "predicted": row.status == "predicted"}
        return out if any(out[k] for k in ("value", "age", "height")) else None

    h, a = lineups.get("home"), lineups.get("away")
    confirmed = all(x is not None and x.status == "confirmed" for x in (h, a))
    predicted = any(x is not None and x.status == "predicted" for x in (h, a))
    known = all(x is not None and x.known_before_kickoff for x in (h, a))
    return {"sideAName": match.payload.get("participantA"), "sideBName": match.payload.get("participantB"),
            "formationOrFormat": f"{h.formation if h else '—'} — {a.formation if a else '—'}", "confirmed": confirmed,
            "confirmedAt": _utc(max(x.fetched_at for x in (h, a) if x)).isoformat() if (h or a) else None,
            "source": SOURCE_LABEL + ("; вероятный состав (прогноз поставщика, не заявка)" if predicted else
                                      "" if known else "; получено после начала матча — до игры не подтверждено"),
            "sideAPlayers": players("home"), "sideBPlayers": players("away"),
            "squad": {s: q for s in ("home", "away") if (q := squad(s))}}


REFRESH_BATCH = 50


def refresh_cards(db: Session, sports: tuple[str, ...] = ("football",)) -> int:
    """Блоки всех карточек. Фиксируется порциями, карточка перечитывается перед изменением: проход идёт минуты,
    за это время другие шаги пишут в базу и меняют те же карточки."""
    from app.services.match_context import completeness

    db.commit()
    n = 0

    def apply(m: Match) -> None:
        nonlocal n
        payload = apply_card_blocks(db, m, dict(m.payload))
        m.payload = {**payload, "limitations": completeness(_PayloadView(m, payload))}
        n += 1
        if n % REFRESH_BATCH == 0:
            db.commit()

    for match_id in db.scalars(select(FootballMatch.match_id).where(FootballMatch.source == PROVIDER,
                                                                   FootballMatch.match_id.is_not(None))).all():
        m = db.get(Match, match_id, populate_existing=True)
        if m is not None:
            apply(m)
    db.commit()
    # будущие матчи тех же команд (форма/H2H из архива), даже без связанного матча Flashscore
    for match_id in db.scalars(select(Match.id).where(Match.sport.in_(sports), Match.is_demo.is_(False),
                                                      Match.status == "upcoming")).all():
        m = db.get(Match, match_id, populate_existing=True)
        if m is None or match_teams(db, m) == (None, None):
            continue
        apply(m)
    db.commit()
    return n


class _PayloadView:
    """Обёртка для completeness(): тот же матч, но с новым payload."""

    def __init__(self, match: Match, payload: dict[str, Any]) -> None:
        self.sport, self.payload = match.sport, payload
        self.id, self.competition_id, self.start_time = match.id, match.competition_id, match.start_time


# --- подробности для экрана матча -----------------------------------------------------------------

KEY_PLAYER_STATS = ["FS_RATING", "MATCH_MINUTES_PLAYED", "GOALS", "ASSISTS_GOAL", "EXPECTED_GOALS", "EXPECTED_ASSISTS",
                    "SHOTS_TOTAL", "SHOTS_ON_TARGET", "PASSES_TOTAL", "PASSES_ACCURACY", "KEY_PASSES", "BIG_CHANCES_CREATED",
                    "DRIBBLES_WON", "TACKLES_WON", "INTERCEPTIONS", "DUELS_WON", "FOULS_COMMITTED", "CARDS_YELLOW",
                    "SAVES_TOTAL", "GOALS_PREVENTED"]
PERIOD_LABELS = {"match": "Весь матч", "1st_half": "1-й тайм", "2nd_half": "2-й тайм"}
PERIOD_WORD = {"hockey": "периодам", "basketball": "четвертям"}


def football_details(db: Session, match: Match, all_player_stats: bool = False) -> dict[str, Any] | None:
    fm = linked_fm(db, match)
    if fm is None:
        return None
    from app.services.football_metrics import team_metrics

    stats_rows = list(db.scalars(select(MatchTeamStat).where(MatchTeamStat.football_match_id == fm.id)
                                 .order_by(MatchTeamStat.id)))
    periods: dict[str, list[dict[str, Any]]] = {}
    for r in stats_rows:
        periods.setdefault(r.period, []).append({
            "key": r.stat_key, "label": r.label, "group": r.group_label, "unit": r.unit,
            "home": float(r.home_value) if r.home_value is not None else None,
            "away": float(r.away_value) if r.away_value is not None else None, "homeText": r.home_text, "awayText": r.away_text})
    lineups = latest_lineups(db, fm)
    pl_rows = list(db.scalars(select(MatchPlayerStat).where(MatchPlayerStat.football_match_id == fm.id)))
    by_player: dict[int, dict[str, Any]] = {}
    labels: dict[str, dict[str, Any]] = {}
    for r in pl_rows:
        if not all_player_stats and r.stat_key not in KEY_PLAYER_STATS:
            continue
        labels.setdefault(r.stat_key, {"key": r.stat_key, "label": r.label or r.stat_key, "unit": r.unit, "group": r.group_label})
        by_player.setdefault(r.player_id, {})[r.stat_key] = float(r.value) if r.value is not None else None
    players_out = []
    side_of_team = {fm.home_team_id: "home", fm.away_team_id: "away"}
    for pid, vals in by_player.items():
        p = db.get(Player, pid)
        played = (vals.get("MATCH_MINUTES_PLAYED") or 0) > 0
        players_out.append({"id": pid, "name": p.short_name or p.name if p else str(pid), "side": side_of_team.get(p.current_team_id) if p else None,
                            "position": p.position if p else None, "played": played, "values": vals})
    players_out.sort(key=lambda x: (x["side"] or "", -(x["values"].get("FS_RATING") or 0)))
    order = {k: i for i, k in enumerate(KEY_PLAYER_STATS)}
    columns = sorted(labels.values(), key=lambda c: order.get(c["key"], 999))
    incidents = [{"minute": i.minute_text, "minuteValue": i.minute, "added": i.added_time, "period": i.period, "side": i.side,
                  "kind": i.kind, "players": [{"role": p["role"], "name": p.get("name")} for p in i.participants],
                  "score": f"{i.score_home}:{i.score_away}" if i.score_home is not None else None, "reason": i.reason}
                 for i in db.scalars(select(MatchIncident).where(MatchIncident.football_match_id == fm.id)
                                     .order_by(MatchIncident.minute, MatchIncident.added_time))]
    odds = latest_odds(db, fm)
    missing = (fm.details or {}).get("missing") or {}
    kickoff = _utc(fm.start_time) or _utc(match.start_time)
    return {
        "matchId": match.id, "source": SOURCE_LABEL, "externalId": fm.external_id, "fetchedAt": _utc(fm.fetched_at).isoformat(),
        "status": fm.status, "score": {"home": fm.home_score, "away": fm.away_score, "htHome": fm.ht_home, "htAway": fm.ht_away,
                                       "penHome": fm.pen_home, "penAway": fm.pen_away},
        "info": {"venue": fm.venue, "city": fm.city, "referee": fm.referee, "attendance": fm.attendance, "round": fm.round,
                 "tournament": fm.tournament_name},
        "teams": {"home": _team_name(db, fm.home_team_id), "away": _team_name(db, fm.away_team_id)},
        "teamStats": {"periods": [{"id": p, "label": PERIOD_LABELS.get(p, p)} for p in periods], "rows": periods},
        "lineups": {side: {"formation": row.formation, "status": row.status, "knownBeforeKickoff": row.known_before_kickoff,
                           "fetchedAt": _utc(row.fetched_at).isoformat(), "players": row.players,
                           "substitutions": row.used_substitutions, "aggregated": row.aggregated,
                           "missing": missing.get(side) or []}
                    for side, row in lineups.items()},
        "playerStats": {"columns": columns, "players": players_out, "complete": all_player_stats},
        "incidents": incidents,
        "positions": (fm.details or {}).get("positions") or {},
        "topScorers": (fm.details or {}).get("topScorers") or {},
        "momentum": ((fm.details or {}).get("momentum") or {}).get("entries") or [],
        "odds": odds,
        "sport": match.sport,
        "periodScores": (fm.extra or {}).get("periods") if match.sport == "hockey" else None,
        "metrics": ({"home": team_metrics(db, fm.home_team_id, kickoff, exclude_external=fm.external_id) if fm.home_team_id else None,
                     "away": team_metrics(db, fm.away_team_id, kickoff, exclude_external=fm.external_id) if fm.away_team_id else None}
                    if match.sport == "football" else {"home": None, "away": None}),
        "limitations": [
            ("Коэффициенты: начальное значение и значения на моменты получения SPORTIQ — между запросами движение не видно."
             if odds
             else "Коэффициенты: недоступны (ресурс источника закрыт для автоматического получения)."),
            "Денежные объёмы ставок у источника отсутствуют.",
            ("" if not lineups else "Состав получен после начала матча — его известность до игры не подтверждена."
             if not any(r.known_before_kickoff for r in lineups.values()) else ""),
            "" if len(periods) > 1 else (f"Статистика по {PERIOD_WORD.get(match.sport, 'таймам')} и полная "
                                         "статистика матча: недоступны (закрытый ресурс); показана сводка поставщика за весь "
                                         "матч, если она есть."),
            "" if incidents else ("События матча (голы, удаления по минутам): недоступны (закрытый ресурс)."
                                  if match.sport == "hockey" else
                                  "Ход матча (очки по минутам): недоступен (закрытый ресурс)."
                                  if match.sport == "basketball" else
                                  "События матча (голы, карточки, замены по минутам): недоступны (закрытый ресурс)."),
            ("Форма и очные встречи — расчёт SPORTIQ по результатам Flashscore; таблица — Google Sports, если есть."
             if match.sport in ("hockey", "basketball") else
             "Таблица, форма, домашние/выездные показатели и очные встречи — расчёт SPORTIQ по результатам Flashscore."),
        ],
    }


def latest_odds(db: Session, fm: FootballMatch) -> list[dict[str, Any]]:
    from app.config import get_settings

    settings = get_settings()
    latest: dict[tuple[Any, ...], OddsOpenLatest] = {}
    for r in db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id == fm.id).order_by(OddsOpenLatest.fetched_at)):
        if not settings.bookmaker_allowed(r.bookmaker or ""):
            continue  # показываем только 1xBet, Winline, Olimpbet
        latest[(r.bookmaker_id, r.market, r.scope, r.selection, _dec(r.line))] = r
    rows = [{"bookmaker": r.bookmaker, "market": r.market, "scope": r.scope, "selection": r.selection,
             "line": float(r.line) if r.line is not None else None, "opening": _dec(r.opening), "latest": _dec(r.latest),
             "result": r.result, "fetchedAt": _utc(r.fetched_at).isoformat()} for r in latest.values()]
    return rows + _supplement_odds(db, fm)


def _supplement_odds(db: Session, fm: FootballMatch) -> list[dict[str, Any]]:
    """Olimpbet в блоке «начальный → последний»: первый увиденный и последний коэффициент из снимков."""
    from app.models import OddsSnapshot
    from app.services.odds import SUPPLEMENT_PROVIDERS, latest_quotes

    if not fm.match_id:
        return []
    current = {(q.bookmaker, q.market, q.period, q.side, q.line): q for q in latest_quotes(db, fm.match_id)
               if q.provider in SUPPLEMENT_PROVIDERS}
    first: dict[tuple, OddsSnapshot] = {}
    for s in db.scalars(select(OddsSnapshot).where(OddsSnapshot.match_id == fm.match_id,
                                                   OddsSnapshot.provider.in_(SUPPLEMENT_PROVIDERS))
                        .order_by(OddsSnapshot.fetched_at, OddsSnapshot.id)):
        first.setdefault((s.bookmaker, s.market, s.period, s.side, s.line), s)
    names = {"win": "HOME_DRAW_AWAY", "total": "OVER_UNDER", "handicap": "ASIAN_HANDICAP"}
    out = []
    for key, q in current.items():
        if q.market not in names or q.period not in ("regular_time", "match"):
            continue
        s0 = first.get(key)
        out.append({"bookmaker": q.bookmaker, "market": names[q.market], "scope": "FULL_TIME", "selection": q.side,
                    "line": float(q.line) if q.line is not None else None,
                    "opening": _dec(s0.value) if s0 else None, "latest": _dec(q.value), "result": None,
                    "fetchedAt": _utc(q.fetched_at).isoformat()})
    return out


# --- факты для ИИ-объяснения ---------------------------------------------------------------------


def _fmt(v: Any) -> str:
    return "нет данных" if v is None else (f"{v:g}" if isinstance(v, float) else str(v))


def football_facts(db: Session, match: Match, now: datetime | None = None) -> list[dict[str, Any]]:
    """Факты из архива, известные до начала матча: место в таблице, форма, xG, отдых и нагрузка,
    ключевые игроки, состав (только если опубликован до начала), ограничения. У каждого — источник и дата."""
    from app.services.football_metrics import player_aggregates, team_metrics

    now = now or utcnow()
    kickoff = _utc(match.start_time)
    as_of = min(now, kickoff)
    home, away = match_teams(db, match)
    out: list[dict[str, Any]] = []
    rows = match.payload.get("standings") or []
    src_table = match.payload.get("standingsSource") or ""
    for r in rows:
        if r.get("isHighlighted"):
            out.append({"kind": "table", "text": f"Турнирная таблица: {r['participant']} — {r['position']}-е место, "
                        f"{r['played']} игр, {r['points']} очков, мячи {_fmt(r.get('goalsFor'))}:{_fmt(r.get('goalsAgainst'))}.",
                        "source": src_table, "asOf": None})
    fm = linked_fm(db, match)
    exclude = fm.external_id if fm else None
    for team, label in ((home, match.payload.get("participantA")), (away, match.payload.get("participantB"))):
        if team is None:
            continue
        m = team_metrics(db, team.id, as_of, exclude_external=exclude)
        f5 = m["form"]["last5"]
        if f5:
            out.append({"kind": "stats", "text": f"{label}: последние {f5['matches']} матчей — {f5['results']} "
                        f"({f5['points']} очков), мячи {f5['goalsFor']}:{f5['goalsAgainst']}.",
                        "source": SOURCE_LABEL, "asOf": m["asOf"]})
        if m["xg"]:
            out.append({"kind": "stats", "text": f"{label}: средний xG {m['xg']['avg']} в {m['xg']['matches']} матчах со статистикой"
                        + (f", средний xG соперников {m['xga']['avg']}." if m["xga"] else "."), "source": SOURCE_LABEL,
                        "asOf": m["asOf"]})
        else:
            out.append({"kind": "fbLimits", "text": f"{label}: xG прошлых матчей в архиве недоступен.", "source": SOURCE_LABEL,
                        "asOf": m["asOf"]})
        if m["restDays"] is not None:
            out.append({"kind": "load", "text": f"{label}: дней отдыха перед матчем {m['restDays']}, матчей за 14 дней "
                        f"{m['matchesPlayed']['last14d']}, за 30 дней {m['matchesPlayed']['last30d']}.",
                        "source": SOURCE_LABEL, "asOf": m["asOf"]})
        best = []
        for pl in db.scalars(select(Player).where(Player.current_team_id == team.id)):
            agg = player_aggregates(db, pl.id, as_of)
            goals = (agg["stats"].get("GOALS") or {}).get("sum")
            if agg["matches"] and goals:
                best.append((goals, agg["matches"], pl.short_name or pl.name))
        if best:
            best.sort(reverse=True)
            out.append({"kind": "players", "text": f"{label}: голы игроков в сохранённых матчах — " + ", ".join(
                f"{n} {int(g)} в {k}" for g, k, n in best[:3]) + ".", "source": SOURCE_LABEL, "asOf": m["asOf"]})
    if fm is not None:
        for side, row in latest_lineups(db, fm).items():
            if row.known_before_kickoff:
                label = match.payload.get("participantA" if side == "home" else "participantB")
                out.append({"kind": "lineup", "text": f"Стартовый состав {label} опубликован до начала, схема {row.formation}.",
                            "source": SOURCE_LABEL, "asOf": _utc(row.fetched_at).isoformat()})
    out.append({"kind": "fbLimits", "text": "Статистика архива Flashscore получена импортом сохранённых страниц и "
                "может быть неполной; коэффициенты Flashscore — начальное значение и моменты получения SPORTIQ.",
                "source": SOURCE_LABEL, "asOf": None})
    return out


# --- покрытие -----------------------------------------------------------------------------------


def coverage(db: Session) -> dict[str, Any]:
    comps = []
    for comp in db.scalars(select(Competition).where(Competition.sport == "football").order_by(Competition.id)):
        link = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == PROVIDER,
                                                          ExternalEntityLink.entity_type == "competition",
                                                          ExternalEntityLink.internal_ref == comp.id))
        fms = db.scalar(select(FootballMatch.id).where(FootballMatch.competition_id == comp.id).limit(1))
        seasons = db.scalars(select(Season).where(Season.competition_id == comp.id)).all()
        comps.append({"id": comp.id, "name": comp.name, "country": comp.country, "enabled": comp.enabled,
                      "flashscore": link.external_id if link else None, "status": link.status if link else "not_found",
                      "apiSports": (comp.provider_ids or {}).get("api-sports"),
                      "google": None, "seasons": len(seasons), "hasMatches": fms is not None})
    total = {
        "matches": db.query(FootballMatch).count(), "finished": db.query(FootballMatch).filter(FootballMatch.status == "finished").count(),
        "teams": db.query(Team).count(), "players": db.query(Player).count(),
        "teamStatRows": db.query(MatchTeamStat).count(), "playerStatRows": db.query(MatchPlayerStat).count(),
        "lineups": db.query(MatchLineup).count(), "incidents": db.query(MatchIncident).count(),
        "odds": db.query(OddsOpenLatest).count(), "seasons": db.query(Season).count(),
        "standingsSnapshots": db.query(StandingsSnapshot).filter(StandingsSnapshot.source == PROVIDER).count(),
        "linkedToSportiq": db.query(FootballMatch).filter(FootballMatch.match_id.is_not(None)).count(),
        "documents": db.query(SourceDocument).count(),
    }
    google = {r.internal_ref: r.external_id for r in db.scalars(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == "google", ExternalEntityLink.entity_type == "competition"))}
    for c in comps:
        c["google"] = google.get(c["id"])
    return {"totals": total, "competitions": comps}


def render_coverage(db: Session) -> str:
    cov = coverage(db)
    t = cov["totals"]
    lines = [
        "# Покрытие Flashscore (футбол)", "",
        f"Сформировано: {_local(utcnow())} (Алматы). Источник — импорт сохранённых HAR; сетевой доступ не используется.", "",
        "## Итого в архиве", "",
        "| Показатель | Значение |", "| --- | ---: |",
        *[f"| {k} | {v} |" for k, v in t.items()], "",
        "## Турниры каталога", "",
        "Статус: confirmed — подтверждён совпавшим матчем API-Sports; probable — по стране и названию; "
        "not_found — сохранённых ответов по турниру нет (ID Flashscore не назначен).", "",
        "| ID SPORTIQ | Турнир | Страна | Flashscore | Статус | API-Sports | Google kgmid | Сезонов | Матчи |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for c in cov["competitions"]:
        lines.append(f"| {c['id']} | {c['name']} | {c['country']} | {c['flashscore'] or '—'} | {c['status']} | "
                     f"{c['apiSports'] or '—'} | {c['google'] or '—'} | {c['seasons']} | {'да' if c['hasMatches'] else '—'} |")
    lines += ["", "## Ограничения", "",
              "- Сезон в архиве (getTournamentSeasons) — только ID, годы, стадии и победитель; матчи прошлых сезонов "
              "доступны, только если сохранены соответствующие страницы.",
              "- Коэффициенты — начальное и последнее значение, не история; денежных объёмов нет.",
              "- Olimpbet и Winline в ответах Flashscore не встречаются.", ""]
    return "\n".join(lines)


def purge(db: Session) -> None:
    """Только для тестов/отладки: удаляет архив Flashscore (не трогает данные других поставщиков)."""
    for model in (MatchPlayerStat, MatchTeamStat, MatchLineup, MatchIncident, OddsOpenLatest):
        db.execute(delete(model).where(model.source == PROVIDER))


def fix_half_scores(db: Session) -> dict[str, int]:
    """Разовая правка: до 30.11.2026 поля BC/BD списков ошибочно сохранялись как первый тайм, а это второй.
    Затрагиваются только строки без отметки нового разбора (extra.secondHalf) и без сводки матча (details.periods).
    Первый тайм = итог − второй, только для основного времени (stage_code 3); иначе первый тайм не известен."""
    out = {"fixed": 0, "cleared": 0, "skipped": 0}
    for fm in db.scalars(select(FootballMatch).where(FootballMatch.source == PROVIDER, FootballMatch.ht_home.is_not(None))):
        if "secondHalf" in (fm.extra or {}) or (fm.details or {}).get("periods"):
            out["skipped"] += 1
            continue
        second = [fm.ht_home, fm.ht_away]
        if fm.stage_code == "3" and fm.home_score is not None and fm.home_score >= second[0] and fm.away_score >= second[1]:
            fm.ht_home, fm.ht_away = fm.home_score - second[0], fm.away_score - second[1]
            out["fixed"] += 1
        else:
            fm.ht_home = fm.ht_away = None
            out["cleared"] += 1
        fm.extra = {**(fm.extra or {}), "secondHalf": second}
    db.commit()
    return out
