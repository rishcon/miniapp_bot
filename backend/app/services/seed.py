"""Заполнение каталога и демо-данных.

Каталог: upsert из catalog_data (provider_ids и coverage не затираются).
Демо: набор из frontend (app/seed/demo_data.json), даты сдвигаются к `today`.
Все демо-записи помечены is_demo и не попадают в ответы при ENV=prod.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    Competition,
    DataSource,
    ExpressItem,
    ExpressReport,
    ExpressReportVersion,
    HistoryEvent,
    HistoryExpress,
    Match,
)
from app.services.catalog_data import CATALOG
from app.services.provider_mapping import API_SPORTS

DEMO_FILE = Path(__file__).resolve().parent.parent / "seed" / "demo_data.json"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def seed_catalog(db: Session) -> int:
    existing = {c.id: c for c in db.scalars(select(Competition))}
    for cid, sport, name, country, code, gender, kind, enabled, note in CATALOG:
        row = existing.get(cid)
        if row is None:
            row = Competition(id=cid, provider_ids={}, coverage={})
            db.add(row)
        row.sport, row.name, row.country, row.country_code = sport, name, country, code
        row.gender, row.kind, row.enabled, row.note = gender, kind, enabled, note
        # Привязка к API-Sports из provider_mapping; другие поставщики не затираются
        ids = dict(row.provider_ids or {})
        if cid in API_SPORTS:
            ids["api-sports"] = API_SPORTS[cid]
        else:
            ids.pop("api-sports", None)
        row.provider_ids = ids
    db.commit()
    return len(CATALOG)


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def shift_dates(value: Any, days: int) -> Any:
    """Сдвигает все даты (YYYY-MM-DD) и ISO-времена в структуре на `days` суток."""
    if days == 0:
        return value
    if isinstance(value, dict):
        return {k: shift_dates(v, days) for k, v in value.items()}
    if isinstance(value, list):
        return [shift_dates(v, days) for v in value]
    if isinstance(value, str):
        if _DATE_RE.match(value):
            return (date.fromisoformat(value) + timedelta(days=days)).isoformat()
        if _DATETIME_RE.match(value):
            try:
                return _iso(_parse_dt(value) + timedelta(days=days))
            except ValueError:
                return value
    return value


def seed_demo(db: Session, today: date, source: Path = DEMO_FILE) -> dict[str, int]:
    raw = json.loads(source.read_text(encoding="utf-8"))
    delta = (today - date.fromisoformat(raw["baseDate"])).days
    data = shift_dates({k: v for k, v in raw.items() if k != "baseDate"}, delta)
    # Демо-записи явно помечены и в ответе API, чтобы интерфейс не выдал их за реальные
    for key in ("matches", "expresses", "expressHistory", "eventHistory"):
        for item in data[key]:
            item["isDemo"] = True

    # Удаляем прежний демо-набор (реальные данные не трогаем)
    demo_reports = list(db.scalars(select(ExpressReport.id).where(ExpressReport.is_demo.is_(True))))
    if demo_reports:
        version_ids = list(db.scalars(select(ExpressReportVersion.id).where(ExpressReportVersion.report_id.in_(demo_reports))))
        db.execute(delete(ExpressItem).where(ExpressItem.version_id.in_(version_ids)))
        db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.id.in_(version_ids)))
        db.execute(delete(ExpressReport).where(ExpressReport.id.in_(demo_reports)))
    db.execute(delete(Match).where(Match.is_demo.is_(True)))
    db.execute(delete(HistoryExpress).where(HistoryExpress.is_demo.is_(True)))
    db.execute(delete(HistoryEvent).where(HistoryEvent.is_demo.is_(True)))
    db.flush()

    known_competitions = set(db.scalars(select(Competition.id)))
    for comp in data["competitions"]:
        if comp["id"] not in known_competitions:
            raise ValueError(f"Демо-турнир {comp['id']} отсутствует в каталоге")

    for m in data["matches"]:
        db.add(Match(id=m["id"], sport=m["sport"], competition_id=m["competitionId"], date=m["date"],
                     start_time=_parse_dt(m["startTimeIso"]), status=m["status"], is_demo=True, payload=m))
    db.flush()

    for e in data["expresses"]:
        report = ExpressReport(id=e["id"], date=e["date"], title=e["title"], is_demo=True)
        db.add(report)
        version = ExpressReportVersion(
            report=report, version=1, generated_at=_parse_dt(e["lastUpdatedIso"]), status=e["status"],
            is_changed=e["isChanged"], total_odds=Decimal(str(e["totalOdds"])), analysis_version="demo",
            payload=e,
        )
        db.add(version)
        db.flush()
        for pos, leg in enumerate(e["legs"], start=1):
            db.add(ExpressItem(version_id=version.id, match_id=leg["matchId"], position=pos,
                               odds=Decimal(str(leg["odds"])), status=leg["status"]))

    for h in data["expressHistory"]:
        db.add(HistoryExpress(id=h["id"], date=h["date"], status=h["status"], is_demo=True, payload=h))
    for h in data["eventHistory"]:
        db.add(HistoryEvent(id=h["id"], date=h["date"], sport=h["sport"], status=h["status"], is_demo=True, payload=h))

    for s in data["sources"]:
        row = db.get(DataSource, s["id"]) or DataSource(id=s["id"])
        row.name, row.scope, row.status, row.is_demo = s["name"], s["scope"], s["status"], True
        row.last_sync = _parse_dt(s["lastSync"]) if s.get("lastSync") else None
        db.merge(row)

    db.commit()
    return {k: len(v) for k, v in data.items() if isinstance(v, list)}
