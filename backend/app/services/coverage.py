"""Матрица покрытия каталога (разделы 4 и 9 ТЗ).

Для каждого турнира: найден ли у поставщика, текущий сезон, заявленное
покрытие (коэффициенты, таблица, статистика, составы) и сколько матчей реально
получено синхронизацией. Заявленное покрытие ≠ проверенное: проверенным оно
становится только после получения данных.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Competition, Match, SyncRun, utcnow
from app.providers.api_sports import PROVIDER, ApiSportsClient
from app.providers.base import LeagueInfo
from app.services.provider_mapping import UNSUPPORTED_SPORTS


def update_coverage(db: Session, sport: str, leagues: list[LeagueInfo], checked_at: datetime | None = None) -> int:
    by_id = {lg.external_id: lg for lg in leagues}
    checked = (checked_at or utcnow()).isoformat(timespec="seconds")
    updated = 0
    for comp in db.scalars(select(Competition).where(Competition.sport == sport)):
        ext = (comp.provider_ids or {}).get(PROVIDER)
        info = by_id.get(str(ext)) if ext else None
        entry: dict[str, Any] = {"checkedAt": checked, "found": info is not None}
        if info:
            entry.update(
                externalId=info.external_id,
                providerName=info.name,
                currentSeason=info.current_season,
                declared=info.coverage,
            )
        coverage = dict(comp.coverage or {})
        coverage[PROVIDER] = entry
        comp.coverage = coverage
        updated += 1
    db.commit()
    return updated


def refresh_coverage(db: Session, client: ApiSportsClient) -> int:
    """Один запрос /leagues на вид спорта; запуск фиксируется в журнале с остатком квоты."""
    before = client.requests_made
    run = SyncRun(provider=PROVIDER, sport=client.sport, kind="leagues", params={})
    db.add(run)
    try:
        leagues = client.leagues()
    except Exception as exc:
        run.status, run.error = "error", str(exc)
        raise
    else:
        run.status, run.items_received = "ok", len(leagues)
        run.items_saved = update_coverage(db, client.sport, leagues)
        return run.items_saved
    finally:
        run.requests_made = client.requests_made - before
        run.quota_remaining = client.remaining_today
        run.finished_at = utcnow()
        db.commit()


def _flag(value: bool | None) -> str:
    return {True: "да", False: "нет", None: "—"}[value]


def coverage_rows(db: Session) -> list[dict[str, Any]]:
    counts = dict(
        db.execute(
            select(Match.competition_id, func.count()).where(Match.is_demo.is_(False)).group_by(Match.competition_id)
        ).all()
    )
    rows = []
    for comp in db.scalars(select(Competition).order_by(Competition.sport, Competition.country, Competition.name)):
        entry = (comp.coverage or {}).get(PROVIDER) or {}
        declared = entry.get("declared") or {}
        if comp.sport in UNSUPPORTED_SPORTS:
            state = "нет у поставщика (нужен отдельный источник)"
        elif not (comp.provider_ids or {}).get(PROVIDER):
            state = "не найден у поставщика"
        elif not entry:
            state = "не проверено"
        elif not entry.get("found"):
            state = "ID не подтверждён ответом /leagues"
        else:
            state = "найден"
        rows.append(
            {
                "id": comp.id,
                "sport": comp.sport,
                "name": comp.name,
                "country": comp.country,
                "enabled": comp.enabled,
                "state": state,
                "season": entry.get("currentSeason"),
                "odds": declared.get("odds"),
                "standings": declared.get("standings"),
                "statistics": declared.get("statistics"),
                "lineups": declared.get("lineups"),
                "matches": counts.get(comp.id, 0),
                "note": comp.note,
            }
        )
    return rows


def render_markdown(rows: list[dict[str, Any]], generated_at: datetime | None = None) -> str:
    when = (generated_at or utcnow()).strftime("%Y-%m-%d %H:%M UTC")
    found = sum(1 for r in rows if r["state"] == "найден")
    lines = [
        "# Матрица покрытия: API-Sports",
        "",
        f"Сформировано: {when}. Турниров в каталоге: {len(rows)}, найдено у поставщика: {found}.",
        "",
        "«Заявлено» — флаги поставщика для текущего сезона, не проверенные данные. "
        "«Матчей» — сколько матчей реально получено синхронизацией (без демо).",
        "",
        "| Вид | Турнир | Страна | Вкл. | Статус | Сезон | Коэф. | Таблица | Статистика | Составы | Матчей | Примечание |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| {r['sport']} | {r['name']} | {r['country']} | {'да' if r['enabled'] else 'нет'} | {r['state']} | "
            f"{r['season'] or '—'} | {_flag(r['odds'])} | {_flag(r['standings'])} | {_flag(r['statistics'])} | "
            f"{_flag(r['lineups'])} | {r['matches']} | {r['note'] or ''} |"
        )
    return "\n".join(lines) + "\n"
