"""Экспорт нормализованного футбольного архива для статистических исследований.

CSV — всегда; Parquet — если установлен pyarrow (в зависимости проекта не входит:
`pip install pyarrow`). Набор признаков на момент `as_of` строится только по матчам, начавшимся
раньше каждого рассматриваемого матча, — будущие результаты, поздние составы и новости не используются.
market-v1 этот модуль не затрагивает.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import StandingsSnapshot
from app.models.football import (
    FootballMatch,
    MatchIncident,
    MatchLineup,
    MatchPlayerStat,
    MatchTeamStat,
    OddsOpenLatest,
    Player,
    Season,
    Team,
)
from app.services.football_metrics import team_metrics


def _rows(db: Session, model: Any, columns: list[str]) -> Iterator[dict[str, Any]]:
    for r in db.scalars(select(model).order_by(model.id)):
        yield {c: _plain(getattr(r, c)) for c in columns}


def _plain(v: Any) -> Any:
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        import json

        return json.dumps(v, ensure_ascii=False)
    try:
        from decimal import Decimal

        if isinstance(v, Decimal):
            return float(v)
    except ImportError:  # pragma: no cover
        pass
    return v


TABLES: dict[str, tuple[Any, list[str]]] = {
    "matches": (FootballMatch, ["id", "source", "external_id", "match_id", "competition_id", "season_id", "tournament_name",
                                "country_name", "round", "start_time", "status", "stage_code", "home_team_id", "away_team_id",
                                "home_score", "away_score", "ht_home", "ht_away", "pen_home", "pen_away", "venue", "city",
                                "referee", "attendance", "first_seen_at", "fetched_at", "format_version"]),
    "teams": (Team, ["id", "name", "name_en", "short_name", "country", "slug"]),
    "players": (Player, ["id", "name", "short_name", "slug", "nationality", "age", "age_at", "height_cm", "position",
                         "is_goalkeeper", "shirt_number", "market_value", "market_value_at", "average_rating", "current_team_id"]),
    "seasons": (Season, ["id", "provider", "external_id", "template_id", "competition_id", "name", "start_year", "end_year",
                         "is_current", "start_at", "end_at", "winners", "fetched_at"]),
    "team_stats": (MatchTeamStat, ["id", "football_match_id", "source", "period", "stat_key", "provider_stat_id", "label",
                                   "unit", "home_value", "away_value", "home_success", "home_attempts", "away_success",
                                   "away_attempts", "fetched_at"]),
    "player_stats": (MatchPlayerStat, ["id", "football_match_id", "player_id", "team_id", "source", "stat_key", "unit",
                                       "value", "played", "fetched_at"]),
    "lineups": (MatchLineup, ["id", "football_match_id", "side", "team_id", "status", "known_before_kickoff", "formation",
                              "players", "used_substitutions", "fetched_at"]),
    "incidents": (MatchIncident, ["id", "football_match_id", "external_id", "side", "period", "minute", "added_time", "kind",
                                  "player_id", "score_home", "score_away", "reason", "fetched_at"]),
    "odds_open_latest": (OddsOpenLatest, ["id", "football_match_id", "bookmaker", "market", "scope", "selection", "line",
                                          "opening", "latest", "result", "fetched_at"]),
    "standings": (StandingsSnapshot, ["id", "competition_id", "source", "season_name", "groups", "fetched_at"]),
}


def _write(path: Path, rows: list[dict[str, Any]], fmt: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "parquet":
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise SystemExit("Для Parquet установите pyarrow: .venv/Scripts/pip install pyarrow") from exc
        out = path.with_suffix(".parquet")
        pq.write_table(pa.Table.from_pylist(rows), out)
        return out
    out = path.with_suffix(".csv")
    with open(out, "w", encoding="utf-8", newline="") as f:
        if rows:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    return out


def match_features(db: Session, as_of: datetime | None = None) -> list[dict[str, Any]]:
    """Признаки обеих команд на момент начала каждого матча (или на as_of для матчей после него)."""
    out = []
    for fm in db.scalars(select(FootballMatch).where(FootballMatch.start_time.is_not(None)).order_by(FootballMatch.start_time)):
        start = fm.start_time if fm.start_time.tzinfo else fm.start_time.replace(tzinfo=timezone.utc)
        moment = min(start, as_of) if as_of else start
        row: dict[str, Any] = {"football_match_id": fm.id, "external_id": fm.external_id, "start_time": start.isoformat(),
                               "features_as_of": moment.isoformat(), "status": fm.status,
                               "home_score": fm.home_score if start < (as_of or datetime.max.replace(tzinfo=timezone.utc)) else None,
                               "away_score": fm.away_score if start < (as_of or datetime.max.replace(tzinfo=timezone.utc)) else None}
        for side, team_id in (("home", fm.home_team_id), ("away", fm.away_team_id)):
            if team_id is None:
                continue
            m = team_metrics(db, team_id, moment, exclude_external=fm.external_id, strict_knowledge=True)
            f5 = m["form"]["last5"] or {}
            row.update({
                f"{side}_matches_available": m["matchesAvailable"], f"{side}_form5_points": f5.get("points"),
                f"{side}_form5_gf": f5.get("goalsFor"), f"{side}_form5_ga": f5.get("goalsAgainst"),
                f"{side}_xg_avg": (m["xg"] or {}).get("avg"), f"{side}_xga_avg": (m["xga"] or {}).get("avg"),
                f"{side}_rest_days": m["restDays"], f"{side}_matches_14d": m["matchesPlayed"]["last14d"],
            })
        out.append(row)
    return out


def export_all(db: Session, out_dir: Path, fmt: str = "csv", as_of: datetime | None = None) -> list[tuple[str, Path, int]]:
    if as_of is not None and as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=timezone.utc)
    done = []
    for name, (model, cols) in TABLES.items():
        rows = list(_rows(db, model, cols))
        if name == "standings":
            rows = [r for r in rows if r["source"] == "flashscore"]
        done.append((name, _write(out_dir / name, rows, fmt), len(rows)))
    feats = match_features(db, as_of)
    done.append(("features", _write(out_dir / "features", feats, fmt), len(feats)))
    return done
