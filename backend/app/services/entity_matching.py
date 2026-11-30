"""Единое сопоставление сущностей разных поставщиков (команды, матчи, игроки).

Правила (раздел 15 ТЗ проекта):
- одно совпадение названия не даёт автоматического объединения; нужны турнир/страна/время матча;
- команда подтверждается (confirmed), когда её матч совпал у двух поставщиков по турниру, времени
  (±15 мин) и обеим командам; иначе — probable (однозначно по названию внутри турнира) или
  ambiguous (несколько кандидатов) — такие связи видны в `python -m app.cli flashscore-review`;
- более сильная связь не заменяется более слабой.
Связи хранятся в external_entity_links: internal_ref = 'team:<id>' / 'player:<id>'.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExternalEntityLink
from app.models.football import Player, Team

RANK = {"rejected": -1, "ambiguous": 0, "probable": 1, "confirmed": 2, "manual": 3}
MATCH_TIME_TOLERANCE = timedelta(minutes=15)

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})
_STOP = {"fc", "cf", "afc", "sc", "ac", "fk", "club", "the", "de", "фк", "utd"}
_ALIASES = {"utd": "united"}


def normalize(name: str | None) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode() if name.isascii() else name.lower()
    s = s.translate(_TRANSLIT)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(_ALIASES.get(t, t) for t in s.split())


def tokens(name: str | None) -> set[str]:
    return {t for t in normalize(name).split() if t not in _STOP and len(t) >= 2}


def names_compatible(a: str | None, b: str | None) -> bool:
    """Одинаковые наборы слов, вложенность одного набора в другой или сходство ≥ 0.9.
    Совместимость — необходимое, но не достаточное условие объединения."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    if ta == tb or ta <= tb or tb <= ta:
        return True
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    # сокращения слов: «sheffield wed» ↔ «Sheffield Wednesday» (каждое слово — начало слова другого названия)
    if all(len(t) >= 3 and any(w.startswith(t) for w in long_) for t in short):
        return True
    # аббревиатура: «psg» ↔ «Paris Saint Germain»
    for one, many in ((ta, normalize(b).split()), (tb, normalize(a).split())):
        if len(one) == 1 and len(many) >= 3 and next(iter(one)) == "".join(w[0] for w in many):
            return True
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio() >= 0.9


def any_compatible(names_a: list[str | None], names_b: list[str | None]) -> bool:
    return any(names_compatible(x, y) for x in names_a if x for y in names_b if y)


# --- ссылки ------------------------------------------------------------------------------------


def get_link(db: Session, provider: str, entity_type: str, external_id: str) -> ExternalEntityLink | None:
    return db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == provider, ExternalEntityLink.entity_type == entity_type,
        ExternalEntityLink.external_id == external_id, ExternalEntityLink.status != "rejected"))


def set_link(db: Session, provider: str, entity_type: str, internal_ref: str, external_id: str | None, status: str,
             name: str | None = None, sport: str = "football", evidence: dict[str, Any] | None = None) -> ExternalEntityLink:
    row = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == provider, ExternalEntityLink.entity_type == entity_type,
        ExternalEntityLink.internal_ref == internal_ref))
    if row is None:
        row = ExternalEntityLink(provider=provider, entity_type=entity_type, internal_ref=internal_ref,
                                 external_id=external_id, name=name, sport=sport, status=status, evidence=evidence or {})
        db.add(row)
        db.flush()
        return row
    if status != "manual" and row.external_id not in (None, external_id) and RANK.get(row.status, 0) >= RANK.get(status, 0):
        # уже есть другая связь не слабее — конфликт фиксируется, связь не меняется
        conflicts = list((row.evidence or {}).get("conflicts") or [])
        conflicts.append({"externalId": external_id, "status": status, "evidence": evidence})
        row.evidence = {**(row.evidence or {}), "conflicts": conflicts[-5:]}
        return row
    if RANK.get(status, 0) >= RANK.get(row.status, 0) or row.external_id is None:
        row.external_id, row.status = external_id, status
        row.name = name or row.name
        row.evidence = {**(row.evidence or {}), **(evidence or {})}
    return row


def team_by_external(db: Session, provider: str, external_id: str) -> Team | None:
    link = get_link(db, provider, "team", external_id)
    if link is None or not link.internal_ref.startswith("team:"):
        return None
    return db.get(Team, int(link.internal_ref.split(":", 1)[1]))


def ensure_team(db: Session, provider: str, external_id: str, name: str | None, slug: str | None = None,
                country: str | None = None, logo: str | None = None, short: str | None = None) -> Team:
    team = team_by_external(db, provider, external_id)
    if team is None:
        team = Team(sport="football", name=name or external_id, slug=slug, country=country, logo_url=logo, short_name=short,
                    aliases=[])
        db.add(team)
        db.flush()
        set_link(db, provider, "team", f"team:{team.id}", external_id, "confirmed", name=name,
                 evidence={"origin": "provider_id"})
    else:
        team.slug = team.slug or slug
        team.logo_url = team.logo_url or logo
        team.short_name = team.short_name or short
        team.country = team.country or country
        if name and name != team.name and name not in (team.aliases or []):
            team.aliases = [*(team.aliases or []), name][-10:]
    return team


def team_external_id(db: Session, team_id: int, provider: str) -> str | None:
    row = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == provider, ExternalEntityLink.entity_type == "team",
        ExternalEntityLink.internal_ref == f"team:{team_id}", ExternalEntityLink.status.in_(("confirmed", "manual"))))
    return row.external_id if row else None


def api_sports_team(db: Session, api_id: str | int | None) -> Team | None:
    if api_id in (None, ""):
        return None
    link = db.scalar(select(ExternalEntityLink).where(
        ExternalEntityLink.provider == "api-sports", ExternalEntityLink.entity_type == "team",
        ExternalEntityLink.external_id == f"football:{api_id}", ExternalEntityLink.status.in_(("confirmed", "manual"))))
    if link is None:
        return None
    return db.get(Team, int(link.internal_ref.split(":", 1)[1]))


def ensure_player(db: Session, provider: str, external_id: str, name: str | None, **attrs: Any) -> Player:
    link = get_link(db, provider, "player", external_id)
    player = db.get(Player, int(link.internal_ref.split(":", 1)[1])) if link else None
    if player is None:
        player = Player(sport="football", name=name or external_id)
        db.add(player)
        db.flush()
        set_link(db, provider, "player", f"player:{player.id}", external_id, "confirmed", name=name,
                 evidence={"origin": "provider_id"})
    for key, value in attrs.items():
        if value is not None:  # отсутствующее значение не затирает известное
            setattr(player, key, value)
    if name and (not player.name or player.name == external_id):
        player.name = name
    return player


def within(a: datetime | None, b: datetime | None, tol: timedelta = MATCH_TIME_TOLERANCE) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


def review_queue(db: Session, provider: str | None = None) -> list[ExternalEntityLink]:
    stmt = select(ExternalEntityLink).where(ExternalEntityLink.status.in_(("probable", "ambiguous")))
    if provider:
        stmt = stmt.where(ExternalEntityLink.provider == provider)
    return list(db.scalars(stmt.order_by(ExternalEntityLink.entity_type, ExternalEntityLink.id)))
