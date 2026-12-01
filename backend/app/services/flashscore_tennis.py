"""Теннис: матчи Tennis API ↔ события Flashscore.

Схема (решение пользователя 01.12.2026): расписание, категории турниров (ATP 250/500/1000, WTA, Большой шлем),
рейтинги и H2H ведёт Tennis API; из Flashscore берутся коэффициенты (победитель, тотал и фора по геймам), счёт
по сетам, статистика подачи, форма и русские имена игроков и турнира.

Как связываются (проверено на форматах HAR 01.12.2026):
1. турнир Tennis API («Adelaide International», тур atp/wta) → страница /tennis/atp-singles/<slug>/ или
   /tennis/wta-singles/<slug>/ со страницы /tennis/: все слова адреса (без номеров «-2») входят в название турнира;
   при нескольких кандидатах выбирается та страница, где нашлись игроки матча;
2. матч → событие этой страницы: совпали оба игрока (слова латинского адреса игрока Flashscore = слова имени
   Tennis API) и начало в пределах 36 часов. Порядок игроков у поставщиков может различаться — тогда
   football_matches.extra.swapped = true (стороны в коэффициентах переворачиваются).
Связь страницы турнира хранится в external_entity_links (entity_type=tennis_tournament_page), матча — как у футбола.
"""

from __future__ import annotations

import logging
import re

import httpx
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.models import Competition, ExternalEntityLink, Match, ProviderMatchLink
from app.models.football import FootballMatch, Team
from app.providers.flashscore.client import FlashscoreClient, links_from_html
from app.providers.flashscore.har_importer import Document
from app.providers.flashscore.matches import parse_event_list
from app.services import entity_matching as em
from app.services import flashscore_sync as fs

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.services.flashscore_network import NetReport

log = logging.getLogger("sportiq.flashscore.tennis")
PROVIDER = "flashscore"
TOUR_PREFIX = {"atp": "/tennis/atp-singles/", "wta": "/tennis/wta-singles/"}
WINDOW_BACK = timedelta(days=3)
WINDOW_AHEAD = timedelta(days=7)
START_TOLERANCE = timedelta(hours=36)  # время у Tennis API — порядок игры, у Flashscore — точное начало
MAX_PAGES_PER_TOURNAMENT = 2
RETRY_UNRESOLVED = timedelta(hours=12)  # турнир без найденной страницы — повтор не чаще


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _key(tour: str, league: str) -> str:
    return f"{tour}:{em.normalize(league)}"


def slug_tokens(path: str) -> set[str]:
    """/tennis/atp-singles/adelaide-2/ → {adelaide}: номера одноимённых турниров не учитываются."""
    slug = path.rstrip("/").rsplit("/", 1)[-1]
    return {t for t in slug.split("-") if t and not t.isdigit()}


def player_tokens(name: str | None) -> set[str]:
    return {t for t in em.normalize(name).split() if len(t) >= 2 and t not in ("de", "van", "der", "da", "del")}


def same_player(api_name: str | None, fs_slug: str | None, fs_name: str | None = None) -> bool:
    """Tennis API «Alex de Minaur» ↔ адрес Flashscore «de-minaur-alex»: одинаковый набор слов
    (или один набор вложен в другой и в нём не меньше двух слов)."""
    a = player_tokens(api_name)
    for cand in (player_tokens((fs_slug or "").replace("-", " ")), player_tokens(fs_name)):
        if not a or not cand:
            continue
        if a == cand or (min(len(a), len(cand)) >= 2 and (a <= cand or cand <= a)):
            return True
    return False


GENERIC = {"open", "international", "internationals", "championships", "championship", "tennis", "classic", "cup",
           "masters", "wta", "atp", "tour", "trophy", "grand", "prix", "ladies", "men", "women", "presented", "by"}
MAX_GUESSES = 3


def candidate_pages(league: str, links: list[tuple[str, str]], prefix: str, city: str | None = None) -> list[str]:
    """Страницы из списка: все слова адреса (или текста ссылки) входят в название турнира/город."""
    league_t = em.tokens(league) | em.tokens(city)
    scored = []
    for path, name in links:
        if not path.startswith(prefix):
            continue
        st = slug_tokens(path)
        nt = em.tokens(name) - {"atp", "wta"}
        if (st and st <= league_t) or (nt and nt <= league_t):
            scored.append((len(st & league_t) or len(nt), path))
    scored.sort(key=lambda x: (-x[0], x[1]))
    best = [p for n, p in scored if n == scored[0][0]] if scored else []
    return best[:MAX_PAGES_PER_TOURNAMENT]


def guessed_pages(league: str, prefix: str, city: str | None = None) -> list[str]:
    """Если турнира нет в списке (у WTA список на страницах неполный): адрес из города и значимых слов
    названия. Ошибка исключена проверкой — связь создаётся, только если на странице нашлись оба игрока."""
    words = [w for w in em.normalize(league).split() if w not in GENERIC and not w.isdigit()]
    out = []
    for cand in ("-".join(em.normalize(city).split()) if city else "", "-".join(words), words[0] if words else ""):
        if cand and f"{prefix}{cand}/" not in out:
            out.append(f"{prefix}{cand}/")
    return out[:MAX_GUESSES]


# --- связка -------------------------------------------------------------------------------------


def tennis_matches(db: Session, now: datetime) -> list[Match]:
    enabled = set(db.scalars(select(Competition.id).where(Competition.sport == "tennis", Competition.enabled.is_(True))))
    return [m for m in db.scalars(select(Match).where(Match.sport == "tennis", Match.is_demo.is_(False),
                                                      Match.start_time >= now - WINDOW_BACK,
                                                      Match.start_time <= now + WINDOW_AHEAD))
            if m.competition_id in enabled]


def linked(db: Session, match: Match) -> FootballMatch | None:
    return db.scalar(select(FootballMatch).where(FootballMatch.match_id == match.id, FootballMatch.source == PROVIDER))


def _page_link(db: Session, key: str) -> ExternalEntityLink | None:
    return db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "tennis_tournament_page",
        ExternalEntityLink.internal_ref == key, ExternalEntityLink.status.in_(("confirmed", "manual"))))


def _recently_failed(db: Session, key: str, now: datetime) -> bool:
    row = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == PROVIDER, ExternalEntityLink.entity_type == "tennis_tournament_page",
        ExternalEntityLink.internal_ref == key, ExternalEntityLink.status == "ambiguous"))
    checked = (row.evidence or {}).get("checkedAt") if row else None
    return bool(checked) and now - datetime.fromisoformat(checked) < RETRY_UNRESOLVED


def _events(docs: list[Document]) -> list[Any]:
    out = []
    for d in docs:
        out.extend(parse_event_list(d.body, d.category)[1])
    return out


def _find_event(match: Match, events: list[Any]) -> tuple[Any, bool] | None:
    """(событие Flashscore, swapped) — оба игрока совпали и начало в пределах START_TOLERANCE."""
    a, b = match.payload.get("participantA"), match.payload.get("participantB")
    start = _utc(match.start_time)
    found = []
    for ev in events:
        if ev.start_ts is None or abs(datetime.fromtimestamp(ev.start_ts, timezone.utc) - start) > START_TOLERANCE:
            continue
        h_ok = (same_player(a, ev.home.slug, ev.home.name), same_player(b, ev.away.slug, ev.away.name))
        s_ok = (same_player(a, ev.away.slug, ev.away.name), same_player(b, ev.home.slug, ev.home.name))
        if all(h_ok):
            found.append((ev, False))
        elif all(s_ok):
            found.append((ev, True))
    uniq = {ev.id: (ev, sw) for ev, sw in found}
    return next(iter(uniq.values())) if len(uniq) == 1 else None


def link_match(db: Session, match: Match, event_id: str, swapped: bool) -> FootballMatch | None:
    fm = fs.fm_by_external(db, event_id)
    if fm is None:
        return None
    if fm.match_id and fm.match_id != match.id:
        return None  # событие уже связано с другой карточкой — конфликт не разрешается автоматически
    fm.match_id, fm.competition_id = match.id, match.competition_id
    fm.extra = {**(fm.extra or {}), "swapped": swapped, "sport": "tennis"}
    if db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.provider == PROVIDER, ProviderMatchLink.sport == "tennis",
                                                 ProviderMatchLink.external_id == event_id)) is None:
        db.add(ProviderMatchLink(provider=PROVIDER, sport="tennis", external_id=event_id, match_id=match.id,
                                 source_updated_at=fm.fetched_at))
    em.set_link(db, PROVIDER, "match", match.id, event_id, "confirmed", sport="tennis",
                evidence={"rule": "both_players+start±36h", "swapped": swapped})
    return fm


def sync_tennis(db: Session, client: FlashscoreClient, report: NetReport, now: datetime) -> None:
    """Страницы турниров с матчами Tennis API в окне −3…+7 дней → архив → связь матчей → коэффициенты в плане."""
    groups: dict[str, list[Match]] = {}
    tours: dict[str, tuple[str, str]] = {}
    cities: dict[str, str | None] = {}
    for m in tennis_matches(db, now):
        tour = (m.payload.get("tennisTour") or (m.payload.get("provider") or {}).get("tour") or "").lower()
        league = m.payload.get("tournamentEn") or m.payload.get("tournament") or ""
        if tour not in TOUR_PREFIX or not league:
            continue
        key = _key(tour, league)
        groups.setdefault(key, []).append(m)
        tours[key] = (tour, league)
        cities[key] = m.payload.get("city") or None
    if not groups:
        return
    index: list[tuple[str, str]] | None = None
    for key, items in groups.items():
        tour, league = tours[key]
        link = _page_link(db, key)
        pages = [link.external_id] if link and link.external_id else None
        if pages is None and _recently_failed(db, key, now):
            continue
        if pages is None:
            if index is None:
                index = tournament_index(client)
            pages = (candidate_pages(league, index, TOUR_PREFIX[tour], cities[key])
                     or guessed_pages(league, TOUR_PREFIX[tour], cities[key]))
            if not pages:
                em.set_link(db, PROVIDER, "tennis_tournament_page", key, None, "ambiguous", name=league, sport="tennis",
                            evidence={"reason": "страница турнира не найдена на /tennis/", "checkedAt": now.isoformat()})
                report.inc("tennis_page_missing")
                continue
        for path in pages:
            try:
                docs = client.page_documents(path)
            except httpx.HTTPStatusError as exc:  # 404 и т. п. — следующий кандидат; отказы доступа — наверх
                report.add(f"Теннис: страница {path} — HTTP {exc.response.status_code}")
                continue
            fs.import_documents(db, docs, source_file=None, kind="flashscore_net_import", refresh=False)
            report.inc("tennis_pages")
            events = _events(docs)
            hits = 0
            for m in items:
                if linked(db, m) is not None:
                    hits += 1
                    continue
                res = _find_event(m, events)
                if res is not None and link_match(db, m, res[0].id, res[1]) is not None:
                    hits += 1
                    report.inc("tennis_linked")
            if hits:
                if link is None:
                    em.set_link(db, PROVIDER, "tennis_tournament_page", key, path, "confirmed", name=league, sport="tennis",
                                evidence={"rule": "slug⊆name+players_found", "matches": hits})
                break
        else:
            if link is None:
                em.set_link(db, PROVIDER, "tennis_tournament_page", key, None, "ambiguous", name=league, sport="tennis",
                            evidence={"reason": "игроки матчей не найдены на страницах-кандидатах", "pages": pages,
                                      "checkedAt": now.isoformat()})
                report.inc("tennis_page_unresolved")
        db.commit()
    for m in tennis_matches(db, now):
        fm = linked(db, m)
        if fm is not None:
            apply_names(db, m, fm)
    db.commit()


def tournament_index(client: FlashscoreClient) -> list[tuple[str, str]]:
    """Ссылки на турниры ATP/WTA со страницы /tennis/ (левое меню — полный список турниров категории);
    если категории там нет — со страницы категории."""
    html = client.page("/tennis/")
    out: list[tuple[str, str]] = []
    for prefix in TOUR_PREFIX.values():
        links = links_from_html(html, prefix)
        if len(links) < 20:  # WTA: на /tennis/ только несколько ссылок
            try:
                links += links_from_html(client.page(prefix), prefix)
            except httpx.HTTPStatusError:
                pass
        out += links
    return out


# --- карточка -----------------------------------------------------------------------------------


_TOUR_NAME = re.compile(r"^[^:]*:\s*")


def russian_tournament(name: str | None) -> str | None:
    """«ATP - ОДИНОЧНЫЙ РАЗРЯД: Adelaide (Австралия), хард» → «Adelaide (Австралия)»; турнир — без категории и покрытия."""
    if not name:
        return None
    s = _TOUR_NAME.sub("", name)
    s = re.sub(r",\s*[^,()]*$", "", s) if "," in s else s  # покрытие в конце
    return s.strip() or None


def apply_names(db: Session, m: Match, fm: FootballMatch) -> None:
    """Имена игроков и турнира по-русски (как у Flashscore), фото — локальные копии. Английские имена Tennis API
    сохраняются в participantAEn/participantBEn/tournamentEn (по ним идёт связка и обновление из Tennis API)."""
    home = db.get(Team, fm.home_team_id) if fm.home_team_id else None
    away = db.get(Team, fm.away_team_id) if fm.away_team_id else None
    if (fm.extra or {}).get("swapped"):
        home, away = away, home
    p = dict(m.payload)
    p.setdefault("participantAEn", p.get("participantA"))
    p.setdefault("participantBEn", p.get("participantB"))
    p.setdefault("tournamentEn", p.get("tournament"))
    for team, key, logo in ((home, "participantA", "participantALogoUrl"), (away, "participantB", "participantBLogoUrl")):
        if team is not None and team.name:
            p[key] = team.name
            if team.logo_url and team.logo_url.startswith("/media/"):
                p[logo] = team.logo_url
    ru = russian_tournament(fm.tournament_name)
    if ru:
        p["tournament"] = ru
    if p.get("lineups"):
        p["lineups"] = {**p["lineups"], "sideAName": p.get("participantA"), "sideBName": p.get("participantB")}
    p["namesSource"] = "flashscore"
    swapped = bool((fm.extra or {}).get("swapped"))
    if fm.status == "finished" and m.status != "finished" and fm.home_score is not None and fm.away_score is not None:
        # Tennis API присылает результаты раз в сутки — итог и сеты Flashscore (порядок игроков карточки)
        sets = [[b, a] if swapped else [a, b] for a, b in ((fm.extra or {}).get("sets") or [])]
        h, a = (fm.away_score, fm.home_score) if swapped else (fm.home_score, fm.away_score)
        p["status"], p["score"] = "finished", f"{h}:{a}"
        p["periodScores"] = [{"label": f"{i}-й сет", "home": x, "away": y} for i, (x, y) in enumerate(sets, 1)]
        if fm.stage_code == "8":
            p["provider"] = {**(p.get("provider") or {}), "resultType": "retired"}
        p["resultSource"] = "Flashscore"
        m.status = "finished"
    sources = [s for s in p.get("sources") or [] if s.get("id") != fs.DATA_SOURCE_ID]
    sources.append({"id": fs.DATA_SOURCE_ID, "name": "Flashscore", "category": "Коэффициенты, сеты, русские имена",
                    "url": "https://www.flashscorekz.com/", "updatedAt": _utc(fm.fetched_at).isoformat(),
                    "reliability": "medium"})
    p["sources"] = sources
    m.payload = p
