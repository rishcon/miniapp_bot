"""YouTube-прогнозы и вывод ИИ по мнениям экспертов (этап 2 ТЗ).

• Ролики: новые ролики каналов (`YOUTUBE_CHANNELS`) с прогнозом в названии → субтитры → ИИ извлекает ставки
  («П1», «ТБ 2.5»…; переводит в рынки тот же `parse_pick`, что и для сайтов) → матч SPORTIQ → ExpertTip site=youtube.
• Вывод ИИ: по матчу в ближайшие EXPERTS_VERDICT_HOURS_AHEAD часов, где мнений ≥ EXPERTS_VERDICT_MIN_OPINIONS, ИИ
  выбирает из названных экспертами исходов тот, за который доводы сильнее, и пишет короткий вывод. Вывод хранится
  как ExpertTip site=ai и рассчитывается после матча, как любой прогноз — так проверяется его точность.
  Голоса «за/против» считает код (ИИ путает факты — 08.12 назвал тренера Дортмунда тренером Интера).

На выбор исхода экспресса не влияет (решение о включении — после проверки точности, `experts-stats`).
Вызовы ИИ — свой суточный лимит EXPERTS_AI_DAILY_LIMIT (учёт в sync_runs provider=experts_ai), чтобы не тратить
лимит описаний экспрессов и проверки новостей.
"""

from __future__ import annotations

import hashlib
import json
import re
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExpertTip, Match, SyncRun, YoutubeVideo, utcnow
from app.providers.experts import parse_pick
from app.providers.youtube import YouTubeAuthError, YouTubeClient, YouTubeError, is_prediction_title

log = logging.getLogger(__name__)
AI_PROVIDER = "experts_ai"
TRANSCRIPT_LIMIT = 30000  # знаков субтитров в запрос ИИ (≈ 40 минут речи)
SPORTS = ("football", "hockey", "basketball", "volleyball", "tennis")


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ai_calls_today(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(select(func.count()).select_from(SyncRun).where(
        SyncRun.provider == AI_PROVIDER, SyncRun.started_at >= start, SyncRun.requests_made > 0)) or 0)


def _ai_budget(db: Session, settings: Settings) -> bool:
    return bool(settings.ai_key) and ai_calls_today(db) < settings.experts_ai_daily_limit


def _log_call(db: Session, kind: str, ref: str, status: str, usage: Any = None, error: str | None = None) -> None:
    details: dict[str, Any] = {"ref": ref}
    for k in ("input_tokens", "output_tokens", "cost"):
        v = getattr(usage, k, None) if usage is not None else None
        if v is not None:
            details[k] = float(v) if k == "cost" else int(v)
    now = utcnow()
    db.add(SyncRun(provider=AI_PROVIDER, sport="all", kind=kind, params={"ref": ref}, status=status,
                   requests_made=1 if status != "skipped" else 0, started_at=now, finished_at=now,
                   details=details, error=(error or "")[:500] or None))


# --- ролики ---------------------------------------------------------------------------------------------------


def channels(settings: Settings) -> list[str]:
    return [c.strip() for c in settings.youtube_channels.split(",") if c.strip()]


def collect_videos(db: Session, settings: Settings, now: datetime | None = None,
                   client: YouTubeClient | None = None) -> dict[str, Any]:
    """Новые ролики каналов → youtube_videos (субтитры только у роликов с прогнозом в названии)."""
    now = now or utcnow()
    client = client or YouTubeClient(settings.youtube_cookies_file or None, settings.youtube_request_interval_sec,
                                    max_requests=settings.youtube_max_requests)
    counts = {"listed": 0, "new": 0, "with_text": 0, "skipped": 0, "no_subs": 0, "errors": 0}
    auth_error = None
    # 1) списки всех каналов (по запросу на канал) — чтобы лимит цикла не съели первые каналы
    queues: list[list[tuple[str, dict[str, Any]]]] = []
    for handle in channels(settings):
        try:
            vids = client.channel_videos(handle, settings.youtube_videos_per_channel)
        except YouTubeAuthError as exc:
            auth_error = str(exc)
            break
        except YouTubeError as exc:
            log.warning("YouTube %s: %s", handle, exc)
            counts["errors"] += 1
            continue
        counts["listed"] += len(vids)
        queue = []
        for v in vids:
            if db.get(YoutubeVideo, v["id"]) is not None:
                continue
            counts["new"] += 1
            if not is_prediction_title(v["title"]):
                db.add(YoutubeVideo(id=v["id"], channel=(v.get("channel") or "")[:200], channel_handle=handle[:120],
                                    title=(v["title"] or "")[:300], duration=v.get("duration"), status="skipped",
                                    created_at=now))
                counts["skipped"] += 1
            else:
                queue.append((handle, v))
        db.commit()
        if queue:
            queues.append(queue)
    # 2) ролики с прогнозом — по очереди из каждого канала, новые первыми
    order = [q[i] for i in range(max((len(q) for q in queues), default=0)) for q in queues if i < len(q)]
    for handle, v in order:
        if auth_error:
            break
        try:
            info = client.video(v["id"])
        except YouTubeAuthError as exc:
            auth_error = str(exc)
            break
        except YouTubeError as exc:  # не записываем — попробуем в следующем цикле
            log.warning("YouTube %s: %s", v["id"], exc)
            counts["errors"] += 1
            if "лимит" in str(exc):
                break
            continue
        row = YoutubeVideo(id=v["id"], channel=(info["channel"] or v.get("channel") or "")[:200],
                           channel_handle=handle[:120], title=(v["title"] or "")[:300], duration=info["duration"],
                           published_at=info["published"], status="skipped", created_at=now)
        if info["published"] and now - info["published"] > timedelta(hours=settings.youtube_max_age_hours):
            counts["skipped"] += 1
        elif not info["transcript"]:
            row.status = "no_subs"
            counts["no_subs"] += 1
        else:
            row.status, row.lang = "new", info["lang"]
            head = f"{info['title']}\n{info['description']}\n\n" if info.get("description") else f"{info['title']}\n\n"
            row.transcript = head + info["transcript"]
            counts["with_text"] += 1
        db.add(row)
        db.commit()
    counts["requests"] = client.requests
    if auth_error:
        counts["authError"] = auth_error[:200]
    _youtube_source(db, counts)
    return counts


def _youtube_source(db: Session, counts: dict[str, Any]) -> None:
    from app.models import DataSource

    src = db.get(DataSource, "youtube") or DataSource(id="youtube", name="YouTube", scope="", status="offline")
    db.add(src)
    if counts.get("authError"):
        src.status, src.scope = "offline", "YouTube требует вход — обновите куки (YOUTUBE_COOKIES_FILE)"
    else:
        src.status = "online" if not counts["errors"] else "degraded"
        src.scope = "Прогнозы из роликов каналов (субтитры); на выбор исхода не влияют"
        src.last_sync = utcnow()
    db.commit()


# --- ИИ: ставки из субтитров -----------------------------------------------------------------------------------


class VideoPick(BaseModel):
    home: str = Field(description="Первая (домашняя) команда/игрок, по-русски, как пишут в российских спортивных СМИ")
    away: str = Field(description="Вторая (гостевая) команда/игрок, по-русски")
    sport: Literal["football", "hockey", "basketball", "volleyball", "tennis", "other"]
    pick: str = Field(description="Ставка коротко: П1, П2, Х, 1Х, Х2, ТБ 2.5, ТМ 3.5, Ф1 (-1.5), Ф2 (+1), ИТБ1 (1.5), "
                                  "Обе забьют — да. П1/Ф1/ИТ1 — про первую команду из home")
    odds: float | None = Field(default=None, description="Коэффициент, если назван")
    reasoning: str = Field(description="Доводы автора в 1–3 предложениях, по-русски, без выдумок")


class VideoPicks(BaseModel):
    picks: list[VideoPick]


EXTRACT_PROMPT = (
    "Ты разбираешь субтитры ролика с прогнозами на спорт (автоматические субтитры, бывают ошибки распознавания). "
    "Выпиши только ставки, которые автор прямо рекомендует (основная ставка на матч, при нескольких — все названные). "
    "Не добавляй ставки от себя и не делай выводов за автора. Команды пиши по-русски в общепринятом написании, "
    "первой — хозяев (как в названии матча). Ставки на угловые, карточки, статистику игроков, точный счёт и таймы "
    "записывай как есть словами. Если прогнозов нет (обзор, новости, нарезка) — пустой список.")


def _mirror(sel: dict[str, Any]) -> dict[str, Any]:
    swap = {"home": "away", "away": "home", "home_draw": "draw_away", "draw_away": "home_draw",
            "home_over": "away_over", "away_over": "home_over", "home_under": "away_under", "away_under": "home_under"}
    return {**sel, "side": swap.get(sel["side"], sel["side"])}


def find_upcoming(db: Session, sport: str | None, home: str, away: str, after: datetime,
                  before: datetime) -> tuple[Match, bool] | None:
    """Матч по названиям команд без точного времени: ближайший по времени после публикации ролика."""
    from app.services.olimpbet_sync import loose_orientation, orientation

    q = select(Match).where(Match.is_demo.is_(False), Match.start_time >= after, Match.start_time <= before)
    if sport in SPORTS:
        q = q.where(Match.sport == sport)
    strict, loose = [], []
    for m in db.scalars(q):
        sw = orientation(m, home, away)
        if sw is not None:
            strict.append((_utc(m.start_time), m, sw))
            continue
        sw = loose_orientation(m, home, away)
        if sw is not None:
            loose.append((_utc(m.start_time), m, sw))
    found = strict or (loose if len(loose) == 1 else [])
    if not found:
        return None
    found.sort(key=lambda x: x[0])
    return found[0][1], found[0][2]


def save_picks(db: Session, site: str, ext_prefix: str, author: str, role: str, url: str, published: datetime,
               picks: list[VideoPick], now: datetime, prematch_only: bool = False) -> int:
    """Ставки, извлечённые ИИ, → ExpertTip(site). Возвращает число привязанных к матчам ставок.
    prematch_only — матч, начавшийся до публикации, не берётся (лайв-ставки каналов)."""
    linked = 0
    for i, p in enumerate(picks):
        sport = p.sport if p.sport in SPORTS else None
        found = find_upcoming(db, sport, p.home, p.away, published - timedelta(hours=3), published + timedelta(days=5))
        if found is None:
            continue
        match, swapped = found
        if prematch_only and _utc(match.start_time) <= published:
            continue
        pa, pb = (match.payload or {}).get("participantA") or p.home, (match.payload or {}).get("participantB") or p.away
        # «П1» — про первую команду источника: при обратном порядке переворачиваем; ставку словами разбираем по нашим названиям
        sel = parse_pick(p.pick, p.home, p.away, match.sport)
        if sel is not None and swapped:
            sel = _mirror(sel)
        if sel is None:
            sel = parse_pick(p.pick, pa, pb, match.sport)
        ext = f"{ext_prefix}:{i}"
        row = db.scalar(select(ExpertTip).where(ExpertTip.site == site, ExpertTip.external_id == ext))
        if row is None:
            row = ExpertTip(site=site, external_id=ext, created_at=now, author_stats={}, result="pending")
            db.add(row)
        row.sport, row.home, row.away = match.sport, pa[:200], pb[:200]
        row.start_time, row.match_id = match.start_time, match.id
        row.author, row.author_role = author[:120], role
        row.pick_raw, row.selection = p.pick[:300], sel
        row.odds = Decimal(str(p.odds)) if p.odds and 1 < p.odds < 100 else None
        row.text, row.url = p.reasoning[:4000], url
        row.published_at, row.updated_at = published, now
        linked += 1
    return linked


def extract_video(db: Session, settings: Settings, video: YoutubeVideo, client: Any = None,
                  now: datetime | None = None) -> int:
    """Ставки ролика → ExpertTip(site=youtube). Возвращает число привязанных к матчам ставок."""
    from app.ai.explainer import make_client

    now = now or utcnow()
    client = client or make_client(settings)
    published = _utc(video.published_at) or now
    text = video.transcript[:TRANSCRIPT_LIMIT]
    inp = (f"Канал: {video.channel}\nОпубликован: {published:%Y-%m-%d %H:%M} UTC\nНазвание: {video.title}\n\n"
           f"Описание и субтитры:\n{text}")
    video.attempts += 1
    try:
        resp = client.responses.parse(model=settings.ai_model, instructions=EXTRACT_PROMPT, input=inp,
                                      text_format=VideoPicks, max_output_tokens=8000, reasoning=_reasoning(settings))
    except Exception as exc:  # noqa: BLE001 — сеть/лимит: повтор в следующем цикле (до 3 попыток)
        _log_call(db, "youtube_extract", video.id, "error", error=str(exc))
        video.status = "error" if video.attempts >= 3 else "new"
        video.error = str(exc)[:500]
        db.commit()
        return 0
    parsed: VideoPicks | None = getattr(resp, "output_parsed", None)
    _log_call(db, "youtube_extract", video.id, "ok" if parsed else "error", getattr(resp, "usage", None))
    if parsed is None:
        video.status = "error" if video.attempts >= 3 else "new"
        db.commit()
        return 0
    video.picks = [p.model_dump() for p in parsed.picks]
    linked = save_picks(db, "youtube", video.id, (video.channel or video.channel_handle), "youtube",
                        f"https://youtu.be/{video.id}", published, parsed.picks, now)
    video.status = "done" if parsed.picks else "no_picks"
    video.processed_at, video.error = now, None
    db.commit()
    return linked


def extract_pending(db: Session, settings: Settings, client: Any = None, limit: int = 15) -> dict[str, int]:
    out = {"videos": 0, "linked": 0}
    rows = db.scalars(select(YoutubeVideo).where(YoutubeVideo.status == "new").order_by(YoutubeVideo.published_at.desc())
                      .limit(limit)).all()
    for v in rows:
        if not _ai_budget(db, settings):
            break
        out["videos"] += 1
        out["linked"] += extract_video(db, settings, v, client)
    return out


# --- ИИ: вывод по мнениям экспертов -------------------------------------------------------------------------------


class Verdict(BaseModel):
    choice: int = Field(description="Номер исхода из списка вариантов, за который доводы экспертов сильнее")
    confidence: Literal["low", "medium", "high"]
    summary: str = Field(description="Вывод 2–4 предложения по-русски: что думают эксперты и почему этот исход")
    arguments_for: list[str] = Field(description="Главные доводы за выбранный исход (из мнений), до 4")
    arguments_against: list[str] = Field(description="Главные доводы против, до 3")


VERDICT_PROMPT = (
    "Ты анализируешь мнения экспертов и капперов о матче (сайты прогнозов и ролики YouTube). Выбери из списка "
    "вариантов исход, который по совокупности доводов выглядит самым проходимым: учитывай не только число "
    "голосов, но и качество доводов (конкретные факты, состав, форма, мотивация) и статистику авторов, если указана. "
    "Пиши только то, что есть в мнениях, ничего не добавляй. Не обещай результат. Пиши только по-русски, даже если "
    "мнения на английском. В тексте не упоминай номера вариантов и мнений ([3], «вариант 1», «№2») — называй исход "
    "словами, авторов — по имени или «эксперты», «авторы роликов».")

_REF = re.compile(r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]|\s*\((?:вариант|№)\s*\d+\)|(?:вариант(?:а|у|ом)?|исход)\s+(?:№\s*)?\d+\b\s*[:—–-]?\s*|№\s*\d+\s*[—–-]?\s*", re.I)


def clean_text(text: str) -> str:
    """Без внутренних номеров вариантов и мнений: «[3]», «вариант 1 —», «№2»."""
    out = _REF.sub(" ", text or "")
    out = re.sub(r"\s+([,.;:!?»)])", r"\1", re.sub(r"\s{2,}", " ", out)).strip()
    return out[:1].upper() + out[1:] if out else out


def is_russian(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return not letters or sum("а" <= c.lower() <= "я" or c.lower() == "ё" for c in letters) >= 0.6 * len(letters)


def _reasoning(settings: Settings) -> dict[str, Any]:
    """Без рассуждения: DeepSeek через OpenRouter и при effort=low тратит весь лимит ответа на рассуждение
    (проверено 08.12.2026: 6000 из 6000 токенов, ответа нет; без рассуждения — ~1000 токенов, ответ верный)."""
    return {"enabled": False} if settings.ai_provider == "openrouter" else {"effort": "low"}


def _key(sel: dict[str, Any]) -> tuple:
    return sel["market"], sel["period"], sel["side"], sel.get("line")


def verdict_input(match: Match, tips: list[ExpertTip]) -> tuple[str, list[dict[str, Any]], str]:
    """(текст запроса, варианты исходов, хеш входа)."""
    from app.services.experts import author_line, pick_text, snippet

    p = match.payload or {}
    home, away = p.get("participantA") or tips[0].home, p.get("participantB") or tips[0].away
    options: dict[tuple, dict[str, Any]] = {}
    lines = []
    for i, t in enumerate(tips, 1):
        label = pick_text(t.selection, t.pick_raw, home, away, match.sport)
        if t.selection:
            opt = options.setdefault(_key(t.selection), {"selection": t.selection, "label": label, "votes": 0})
            opt["votes"] += 1
        src = "YouTube" if t.site == "youtube" else "сайт"
        who = " · ".join(x for x in (t.author, author_line(t)) if x)
        odds = f", кэф {float(t.odds):.2f}" if t.odds else ""
        lines.append(f"[{i}] ({src}; {who}) ставка: {label}{odds}. {snippet(t.text, 700)}")
    opts = sorted(options.values(), key=lambda o: -o["votes"])
    text = (f"Матч: {home} — {away} ({match.sport}), начало {_utc(match.start_time):%Y-%m-%d %H:%M} UTC.\n\n"
            "Варианты исходов (номер — исход — сколько мнений):\n"
            + "\n".join(f"{n}. {o['label']} — {o['votes']}" for n, o in enumerate(opts, 1))
            + "\n\nМнения:\n" + "\n".join(lines))
    digest = hashlib.sha256(json.dumps([[t.site, t.external_id, t.pick_raw] for t in tips], ensure_ascii=False)
                            .encode()).hexdigest()[:32]
    return text, opts, digest


def make_verdict(db: Session, settings: Settings, match: Match, client: Any = None, now: datetime | None = None) -> str:
    """ok | same | few | budget | error."""
    from app.ai.explainer import make_client

    now = now or utcnow()
    from app.services.experts import unique_tips

    skip = {"ai", *settings.observe_sites}
    tips = unique_tips(list(db.scalars(select(ExpertTip).where(ExpertTip.match_id == match.id,
                                                               ExpertTip.site.not_in(skip)).order_by(ExpertTip.id))))
    if len([t for t in tips if t.selection]) < settings.experts_verdict_min_opinions:
        return "few"
    text, opts, digest = verdict_input(match, tips)
    if not opts:
        return "few"
    row = db.scalar(select(ExpertTip).where(ExpertTip.site == "ai", ExpertTip.external_id == match.id))
    if row is not None and (row.extra or {}).get("hash") == digest:
        return "same"
    if row is not None and now - _utc(row.updated_at) < timedelta(hours=settings.experts_verdict_refresh_hours):
        return "same"
    if not _ai_budget(db, settings):
        return "budget"
    client = client or make_client(settings)
    try:
        resp = client.responses.parse(model=settings.ai_model, instructions=VERDICT_PROMPT, input=text,
                                      text_format=Verdict, max_output_tokens=6000, reasoning=_reasoning(settings))
    except Exception as exc:  # noqa: BLE001
        _log_call(db, "expert_verdict", match.id, "error", error=str(exc))
        db.commit()
        return "error"
    v: Verdict | None = getattr(resp, "output_parsed", None)
    ok = v is not None and 1 <= v.choice <= len(opts)
    error = None if ok else "ответ без выбора из списка"
    if ok and not is_russian(" ".join([v.summary, *v.arguments_for, *v.arguments_against])):
        ok, error = False, "ответ не по-русски"
    _log_call(db, "expert_verdict", match.id, "ok" if ok else "error", getattr(resp, "usage", None), error)
    if not ok:
        db.commit()
        return "error"
    chosen = opts[v.choice - 1]
    if row is None:
        row = ExpertTip(site="ai", external_id=match.id, created_at=now, author_stats={}, result="pending")
        db.add(row)
    elif row.selection != chosen["selection"]:
        row.result, row.settled_at = "pending", None
    p = match.payload or {}
    row.sport, row.home, row.away = match.sport, (p.get("participantA") or "")[:200], (p.get("participantB") or "")[:200]
    row.start_time, row.match_id, row.published_at, row.updated_at = match.start_time, match.id, now, now
    row.author, row.author_role = "ИИ по мнениям экспертов", "ai"
    row.pick_raw, row.selection, row.text = chosen["label"][:300], chosen["selection"], clean_text(v.summary)[:4000]
    row.extra = {"hash": digest, "confidence": v.confidence,
                 "for": [clean_text(x) for x in v.arguments_for[:4]], "against": [clean_text(x) for x in v.arguments_against[:3]],
                 "votes": chosen["votes"], "opinions": len(tips)}
    db.commit()
    return "ok"


def verdicts(db: Session, settings: Settings, client: Any = None, now: datetime | None = None, limit: int = 30) -> dict[str, int]:
    """Вывод ИИ по матчам ближайших часов, где есть мнения (до начала матча)."""
    now = now or utcnow()
    ids = db.scalars(select(ExpertTip.match_id).where(
        ExpertTip.match_id.is_not(None), ExpertTip.site.not_in({"ai", *settings.observe_sites}), ExpertTip.start_time > now,
        ExpertTip.start_time <= now + timedelta(hours=settings.experts_verdict_hours_ahead))
        .group_by(ExpertTip.match_id).order_by(func.min(ExpertTip.start_time))).all()
    out: dict[str, int] = {}
    done = 0
    for mid in ids:
        m = db.get(Match, mid)
        if m is None or m.status in ("finished", "cancelled", "postponed", "live"):
            continue
        res = make_verdict(db, settings, m, client, now)
        out[res] = out.get(res, 0) + 1
        if res in ("ok", "error"):
            done += 1
        if res == "budget" or done >= limit:
            break
    return out


# --- цикл -------------------------------------------------------------------------------------------------------------


def run_cycle(db: Session, settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    """Сайты → YouTube → ставки из роликов → выводы ИИ → итоги и сводки в карточках."""
    from app.services import experts

    now = now or utcnow()
    report: dict[str, Any] = {}
    if settings.experts_enabled:
        run = experts.collect(db, settings, now)
        report["sites"] = {"status": run.status, "requests": run.requests_made, "saved": run.items_saved}
    if settings.youtube_enabled and channels(settings):
        report["youtube"] = collect_videos(db, settings, now)
        if report["youtube"].get("authError"):
            from app.services.monitoring import _send

            _send(db, settings, f"youtube-auth:{now:%Y-%m-%d}",
                  "⚠️ SPORTIQ: YouTube перестал отдавать ролики (требует вход). Обновите куки YouTube "
                  "(файл YOUTUBE_COOKIES_FILE) — прогнозы из роликов пока не собираются.")
            db.commit()
    if settings.telegram_enabled and settings.telegram_channels.strip() and settings.telegram_api_id and settings.telegram_api_hash:
        from app.services import telegram_experts

        report["telegram"] = telegram_experts.run(db, settings, now)
        if (report["telegram"].get("collect") or {}).get("authError"):
            from app.services.monitoring import _send

            _send(db, settings, f"telegram-auth:{now:%Y-%m-%d}",
                  "⚠️ SPORTIQ: нет входа в Telegram — прогнозы каналов не собираются. Выполните вход: "
                  "python -m app.cli telegram-login (и проверьте TELEGRAM_API_ID / TELEGRAM_API_HASH).")
            db.commit()
    if settings.ai_key:
        report["extract"] = extract_pending(db, settings)
        experts.link(db, now)
        report["verdicts"] = verdicts(db, settings, now=now)
    report["settled"] = experts.settle(db, now)
    report["cards"] = experts.refresh_cards(db, now)
    return report
