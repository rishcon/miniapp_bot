"""HTTP API v1. Контракт синхронизирован с src/services/api.ts."""

from __future__ import annotations

import logging
from datetime import date as date_type
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import (
    api_error,
    auth_rate_limit,
    get_admin_user,
    get_current_user,
    include_demo,
    session_secret,
)
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    Competition,
    DataSource,
    ExpressReport,
    ExpressReportVersion,
    HistoryEvent,
    HistoryExpress,
    Match,
    User,
    UserSettings,
    utcnow,
)
from app.schemas import (
    CompetitionDTO,
    DataSourceDTO,
    HealthResponse,
    JsonObject,
    Page,
    SessionResponse,
    TelegramAuthRequest,
    UserSettingsDTO,
)
from app.ai.explainer import latest_ok
from app.security import InitDataError, TelegramUser, issue_session, validate_init_data
from app.services.history import summarize

logger = logging.getLogger("sportiq.api")
router = APIRouter(prefix="/api/v1")

DbDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
UserDep = Annotated[User, Depends(get_current_user)]
AdminDep = Annotated[User, Depends(get_admin_user)]

MAX_LIMIT = 200


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite теряет tzinfo: все времена в БД — UTC."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso_date(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    try:
        return date_type.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise api_error(422, "validation", f"{name}: ожидается дата YYYY-MM-DD") from exc


def _offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    if not cursor.isdigit():
        raise api_error(422, "validation", "Некорректный cursor")
    return int(cursor)


def _paginate(db: Session, stmt: Select, limit: int, cursor: str | None) -> tuple[list[Any], str | None]:
    offset = _offset(cursor)
    rows = list(db.scalars(stmt.offset(offset).limit(limit + 1)))
    next_cursor = str(offset + limit) if len(rows) > limit else None
    return rows[:limit], next_cursor


# --- health / auth --------------------------------------------------------


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep) -> HealthResponse:
    return HealthResponse(status="ok", env=settings.env, time=utcnow())


def _touch_login(session: sessionmaker[Session], user_id: int, tg_user: TelegramUser) -> None:
    try:
        with session() as db:
            db.execute(update(User).where(User.id == user_id).values(
                first_name=tg_user.first_name, username=tg_user.username, last_login_at=utcnow()))
            db.commit()
    except OperationalError:
        logger.warning("Время входа не записано: база занята")


def _login(db: Session, settings: Settings, tg_user: TelegramUser, background: BackgroundTasks) -> SessionResponse:
    from app.services.access import has_access

    if not has_access(db, settings, tg_user.id) and not (
        settings.dev_auth_enabled and tg_user.id == settings.dev_auth_user_id
    ):
        raise api_error(status.HTTP_403_FORBIDDEN, "forbidden", "Доступ закрыт для этого аккаунта")

    user = db.scalar(select(User).where(User.telegram_id == tg_user.id))
    if user is None:
        user = User(telegram_id=tg_user.id)
        db.add(user)
        user.first_name, user.username, user.last_login_at = tg_user.first_name, tg_user.username, utcnow()
        db.commit()
    else:  # имя и время входа — после ответа: вход не должен ждать, пока база занята фоновой записью
        background.add_task(_touch_login, sessionmaker(bind=db.get_bind()), user.id, tg_user)

    token, exp = issue_session(user.id, user.telegram_id, session_secret(settings), settings.session_ttl_sec)
    return SessionResponse(token=token, expires_at=datetime.fromtimestamp(exp, tz=timezone.utc))


@router.post(
    "/auth/telegram",
    response_model=SessionResponse,
    dependencies=[Depends(auth_rate_limit)],
)
def auth_telegram(body: TelegramAuthRequest, background: BackgroundTasks, db: DbDep, settings: SettingsDep) -> SessionResponse:
    try:
        tg_user = validate_init_data(body.init_data, settings.bot_token, settings.initdata_max_age_sec)
    except InitDataError as exc:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthorized", str(exc)) from exc
    return _login(db, settings, tg_user, background)


@router.post("/auth/public", response_model=SessionResponse, dependencies=[Depends(auth_rate_limit)])
def auth_public(background: BackgroundTasks, db: DbDep, settings: SettingsDep) -> SessionResponse:
    """Вход без Telegram, если владелец включил PUBLIC_ACCESS=true (иначе 404). Сессия — от имени владельца."""
    uid = settings.public_access_user_id
    if uid is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Не найдено")
    return _login(db, settings, TelegramUser(id=uid, first_name="browser"), background)


@router.post("/auth/dev", response_model=SessionResponse, include_in_schema=False)
def auth_dev(background: BackgroundTasks, db: DbDep, settings: SettingsDep) -> SessionResponse:
    """Вход без Telegram для локальной разработки. Существует только при ENV=dev и DEV_AUTH_USER_ID."""
    if not settings.dev_auth_enabled:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Не найдено")
    return _login(db, settings, TelegramUser(id=settings.dev_auth_user_id or 0, first_name="dev"), background)


# --- settings -------------------------------------------------------------


def _default_settings(db: Session, settings: Settings) -> UserSettingsDTO:
    ids = list(db.scalars(select(Competition.id).where(Competition.enabled.is_(True))))
    return UserSettingsDTO(
        selected_sports=["football", "hockey", "volleyball", "basketball", "tennis"],
        selected_competition_ids=ids,
        timezone=settings.timezone_default,
    )


@router.get("/settings", response_model=UserSettingsDTO, response_model_by_alias=True)
def get_user_settings(user: UserDep, db: DbDep, settings: SettingsDep) -> UserSettingsDTO:
    row = db.get(UserSettings, user.id)
    if row is None:
        return _default_settings(db, settings)
    return UserSettingsDTO.model_validate(row.data)


@router.put("/settings", response_model=UserSettingsDTO, response_model_by_alias=True)
def put_user_settings(body: UserSettingsDTO, user: UserDep, db: DbDep) -> UserSettingsDTO:
    known = set(db.scalars(select(Competition.id)))
    unknown = [cid for cid in body.selected_competition_ids if cid not in known]
    if unknown:
        raise api_error(422, "validation", f"Неизвестные соревнования: {', '.join(unknown[:5])}")

    data = body.model_dump(by_alias=True)
    row = db.get(UserSettings, user.id)
    if row is None:
        db.add(UserSettings(user_id=user.id, data=data))
    else:
        row.data = data
    db.commit()
    return body


# --- catalog / sources ----------------------------------------------------


@router.get("/catalog", response_model=list[CompetitionDTO], response_model_by_alias=True)
def catalog(_: UserDep, db: DbDep, sport: str | None = None) -> list[CompetitionDTO]:
    stmt = select(Competition).order_by(Competition.sport, Competition.country, Competition.name)
    if sport:
        stmt = stmt.where(Competition.sport == sport)
    return [
        CompetitionDTO(
            id=c.id,
            sport=c.sport,  # type: ignore[arg-type]
            name=c.name,
            country=c.country,
            country_code=c.country_code,
            gender=c.gender,  # type: ignore[arg-type]
            kind=c.kind,
            enabled=c.enabled,
        )
        for c in db.scalars(stmt)
    ]


@router.get("/sources", response_model=list[DataSourceDTO], response_model_by_alias=True)
def sources(_: UserDep, db: DbDep, settings: SettingsDep) -> list[DataSourceDTO]:
    return [
        DataSourceDTO(
            id=s.id,
            name=s.name,
            scope=s.scope,
            status=s.status,  # type: ignore[arg-type]
            last_sync=_as_utc(s.last_sync),
        )
        for s in db.scalars(select(DataSource).order_by(DataSource.name))
        if include_demo(settings) or not s.is_demo  # демо-источники не смешиваются с реальными
    ]


# --- expresses ------------------------------------------------------------


def _latest_version(report: ExpressReport) -> ExpressReportVersion | None:
    return report.versions[-1] if report.versions else None


@router.get("/expresses")
def expresses(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    date: Annotated[str, Query(description="Календарная дата пользователя YYYY-MM-DD")],
) -> list[JsonObject]:
    day = _iso_date(date, "date")
    stmt = select(ExpressReport).where(ExpressReport.date == day).order_by(ExpressReport.title)
    if not include_demo(settings):
        stmt = stmt.where(ExpressReport.is_demo.is_(False))
    result = []
    for report in db.scalars(stmt):
        latest = _latest_version(report)
        if latest is not None:
            result.append(_with_results(db, report.id, _with_ai(db, latest)))
    return result


def _with_results(db: Session, report_id: str, payload: JsonObject) -> JsonObject:
    """Итог каждого события и экспресса (из расчёта в истории) для показа на «Сегодня»:
    pending — ждёт окончания, live — матч идёт (текущий счёт), won/lost/refund/cancelled — рассчитано."""
    from app.models import HistoryEvent, HistoryExpress, Match

    payload = dict(payload)
    legs = []
    any_live = False
    for leg in payload.get("legs") or []:
        leg = dict(leg)
        he = db.get(HistoryEvent, f"he-{report_id}-{leg.get('matchId')}")
        status = he.status if he is not None else "pending"
        score = (he.payload or {}).get("actualScore") if he is not None else None
        clock = None
        match = db.get(Match, leg.get("matchId")) if leg.get("matchId") else None
        if match is not None and (match.payload or {}).get("experts"):
            leg["expertsCard"] = match.payload["experts"]  # мнения экспертов и вывод ИИ — в карточке события
        if status == "pending":
            start = match.start_time if match is not None else None
            if start is not None and start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            shown = _shown(match) if match is not None else {}
            if match is not None and (match.status == "live" or shown.get("status") == "live"):
                status, score, any_live = "live", shown.get("score"), True
                clock = shown.get("liveClock")
            elif match is not None and match.status == "upcoming" and start is not None and start <= utcnow():
                # живого счёта нет (матч не привязан к Olimpbet или данные устарели): начало прошло → «идёт»
                status, score, any_live = "live", None, True
            elif score in ("—", None):
                score = None
        leg["result"] = {"status": status, "actualScore": score, **({"clock": clock} if clock else {})}
        legs.append(leg)
    payload["legs"] = legs
    hx = db.get(HistoryExpress, f"hx-{report_id}")
    status = hx.status if hx is not None else "pending"
    if status == "pending" and any_live:
        status = "live"
    payload["result"] = {"status": status}
    return payload


def _with_ai(db: Session, version: ExpressReportVersion) -> JsonObject:
    """Версия отчёта + ИИ-объяснение, если оно прошло проверку (сама версия не меняется)."""
    explanation = latest_ok(db, version.id)
    return {**version.payload, "aiExplanation": explanation} if explanation else version.payload


class AccessGrantRequest(BaseModel):
    telegramId: int
    name: str | None = None


def _access_notify_granted(db: Session, settings: Settings, telegram_id: int) -> None:
    from app.services import notifications

    notifications.enqueue(db, key=f"access-granted:{telegram_id}:{utcnow().isoformat(timespec='minutes')}",
                          telegram_id=telegram_id, text="Вам открыт доступ к SPORTIQ.", deep_link=settings.webapp_url)
    db.commit()


@router.get("/access")
def access_list(user: AdminDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    """Кто имеет доступ: администраторы (.env), выданные доступы, ожидающие запросы из бота."""
    from app.services.access import listing

    return {**listing(db, settings), "me": user.telegram_id}


@router.post("/access")
def access_grant(body: AccessGrantRequest, user: AdminDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    from app.services.access import AccessError, grant, listing

    try:
        grant(db, settings, body.telegramId, user.telegram_id, body.name)
    except AccessError as exc:
        raise api_error(422, "access_error", str(exc)) from exc
    _access_notify_granted(db, settings, body.telegramId)
    return {**listing(db, settings), "me": user.telegram_id}


@router.delete("/access/{telegram_id}")
def access_revoke(telegram_id: int, user: AdminDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    from app.services.access import AccessError, listing, revoke

    try:
        revoke(db, settings, telegram_id)
    except AccessError as exc:
        raise api_error(422, "access_error", str(exc)) from exc
    return {**listing(db, settings), "me": user.telegram_id}


@router.post("/access/{telegram_id}/deny")
def access_deny(telegram_id: int, user: AdminDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    from app.services.access import deny, listing

    deny(db, telegram_id, user.telegram_id)
    return {**listing(db, settings), "me": user.telegram_id}


class CustomExpressRequest(BaseModel):
    date: str
    sports: list[str] = Field(min_length=1, max_length=5)
    legs: int = Field(default=3, ge=2, le=4)
    min_total: float = Field(default=3.0, alias="minTotal", ge=1.5, le=20)
    markets: list[str] = Field(default_factory=lambda: ["win", "total", "handicap"], min_length=1)
    risk: str = "balance"
    exclude: list[str] = Field(default_factory=list, max_length=50)

    model_config = {"populate_by_name": True}


@router.post("/expresses/custom")
def custom_express(body: CustomExpressRequest, user: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    """«Собрать свой экспресс» по параметрам пользователя (market-v1); сохраняется как «Мой экспресс №N»."""
    from app.services.custom_express import CustomExpressError, CustomParams, build_custom

    day = _iso_date(body.date, "date")
    try:
        report = build_custom(db, settings, CustomParams(date=day, sports=body.sports, legs=body.legs,
                                                         min_total=body.min_total, markets=tuple(body.markets),
                                                         risk=body.risk, exclude=tuple(body.exclude)),
                              owner_telegram_id=user.telegram_id)
    except CustomExpressError as exc:
        raise api_error(422, "no_express", str(exc)) from exc
    latest = _latest_version(report)
    return _with_results(db, report.id, latest.payload)


@router.post("/expresses/refresh-odds")
def expresses_refresh_odds(_: UserDep, db: DbDep, settings: SettingsDep, date: str) -> JsonObject:
    """Кнопка «Обновить» на вкладке «Экспрессы»: свежие кэфы 1xBet, Winline, Olimpbet по матчам экспрессов дня,
    которые ещё не начались, и пересчёт общего кэфа у каждой конторы."""
    from app.models import utcnow
    from app.services.lifecycle import refresh_express_odds
    from app.services.match_refresh import refresh_odds

    now = utcnow()
    reports = [r for r in db.scalars(select(ExpressReport).where(ExpressReport.date == date, ExpressReport.is_demo.is_(False)))
               if r.versions]
    upcoming: dict[str, list[ExpressReport]] = {}
    for r in reports:
        for leg in r.versions[-1].payload["legs"]:
            start = datetime.fromisoformat(leg["startTimeIso"].replace("Z", "+00:00"))
            if leg.get("status") != "cancelled" and start > now:
                upcoming.setdefault(leg["matchId"], []).append(r)
    refreshed: set[str] = set()
    for mid in upcoming:
        match = db.get(Match, mid)
        if match is not None and refresh_odds(db, settings, match, now)["refreshed"]:
            refreshed.add(mid)
    db.expire_all()
    updated, notes = [], []
    for r in reports:
        if not any(mid in refreshed for mid, rs in upcoming.items() if r in rs):
            continue
        changed, n = refresh_express_odds(db, settings, db.get(ExpressReport, r.id), now)
        if changed:
            updated.append(r.id)
        notes += [f"{r.title}: {x}" for x in n]
    db.commit()
    if not upcoming:
        message = "Все матчи экспрессов уже начались — коэффициенты не обновляются."
    elif not refreshed:
        message = "Коэффициенты свежие (обновлялись меньше минуты назад) или источник не ответил."
    else:
        message = f"Обновлено матчей: {len(refreshed)} из {len(upcoming)}; изменился общий кэф: {len(updated)}."
    return {"refreshedMatches": len(refreshed), "upcomingMatches": len(upcoming), "updated": updated,
            "notes": notes, "message": message}


@router.get("/expresses/{express_id}/legs/{match_id}/alternatives")
def express_leg_alternatives(express_id: str, match_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    """«⋯»: на что можно заменить событие — варианты с кэфом, шансом по рынку и общим кэфом экспресса."""
    from app.services.replace_leg import ReplaceError, alternatives

    try:
        return alternatives(db, settings, express_id, match_id)
    except ReplaceError as exc:
        raise api_error(422, "cannot_replace", str(exc)) from exc


@router.post("/expresses/{express_id}/legs/{match_id}/replace")
def express_replace_leg(express_id: str, match_id: str, _: UserDep, db: DbDep, settings: SettingsDep,
                        option: str | None = None) -> JsonObject:
    """«⋯» → «Заменить»: вместо события — выбранный вариант (option) или самый вероятный допустимый (новая версия)."""
    from app.services.replace_leg import ReplaceError, replace_leg

    try:
        report = replace_leg(db, settings, express_id, match_id, option=option)
    except ReplaceError as exc:
        raise api_error(422, "cannot_replace", str(exc)) from exc
    return _with_results(db, report.id, _latest_version(report).payload)


@router.delete("/expresses/{express_id}")
def custom_express_delete(express_id: str, _: UserDep, db: DbDep) -> JsonObject:
    from app.services.custom_express import CustomExpressError, delete_custom

    try:
        delete_custom(db, express_id)
    except CustomExpressError as exc:
        raise api_error(422, "cannot_delete", str(exc)) from exc
    return {"deleted": express_id}


def _share_payload(db: Session, settings: Settings, express_id: str) -> JsonObject:
    report = db.get(ExpressReport, express_id)
    if report is None or (report.is_demo and not include_demo(settings)):
        raise api_error(404, "not_found", "Экспресс не найден")
    latest = _latest_version(report)
    if latest is None:
        raise api_error(404, "not_found", "У экспресса нет версий")
    return _with_results(db, report.id, latest.payload)


def _card(db: Session, settings: Settings, express_id: str, fmt: str) -> Response:
    from app.services.share_card import render

    data = render(_share_payload(db, settings, express_id), settings.timezone_default, fmt, settings.media_dir)
    return Response(content=data, media_type="image/jpeg" if fmt == "jpeg" else "image/png",
                    headers={"Cache-Control": "private, max-age=60"})


@router.get("/expresses/{express_id}/card.png")
def express_card(express_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> Response:
    """Картинка экспресса для «Поделиться» в другие приложения (системное меню телефона)."""
    return _card(db, settings, express_id, "png")


@router.get("/share/{express_id}/{sig}.{ext}")
def express_card_public(express_id: str, sig: str, ext: str, db: DbDep, settings: SettingsDep) -> Response:
    """Публичная картинка экспресса по подписанной ссылке: её скачивает Telegram для пересылаемого сообщения.
    Без подписи (HMAC от SESSION_SECRET) — 404; другие экспрессы по ссылке не открыть."""
    import hmac

    from app.services.share_card import share_sig

    if ext not in ("jpg", "png") or not hmac.compare_digest(sig, share_sig(express_id, session_secret(settings))):
        raise api_error(404, "not_found", "Не найдено")
    return _card(db, settings, express_id, "jpeg" if ext == "jpg" else "png")


@router.post("/expresses/{express_id}/share")
def express_share(express_id: str, user: UserDep, db: DbDep, settings: SettingsDep, target: str = "telegram") -> JsonObject:
    """target=telegram — подготовить сообщение для окна Telegram «выберите чат» (WebApp.shareMessage);
    target=bot — прислать картинку пользователю в чат с ботом (оттуда «Переслать» в любые приложения);
    target=link — только ссылки на картинку."""
    from app.services import share_card as sc

    payload = _share_payload(db, settings, express_id)
    text = sc.caption(payload, settings.timezone_default)
    secret = session_secret(settings)
    jpeg = sc.render(payload, settings.timezone_default, "jpeg", settings.media_dir)
    ver, width, height = sc.fingerprint(jpeg)
    links = {"photoUrl": sc.public_url(settings.webapp_url, express_id, secret, "jpg", ver),
             "pngUrl": sc.public_url(settings.webapp_url, express_id, secret, "png", ver), "text": text}
    if target == "link":  # только ссылки на картинку (сохранение файла через Telegram)
        return links
    if not settings.bot_token:
        raise api_error(422, "share_error", "Бот не настроен — пересылка недоступна.")
    try:
        if target == "bot":
            png = sc.render(payload, settings.timezone_default, "png", settings.media_dir)
            sc.send_to_user(settings.bot_token, user.telegram_id, png, text, settings.webapp_url,
                            f"{payload['title']}.png")
            return {**links, "sent": True}
        return {**links, "preparedMessageId": sc.prepare_message(settings.bot_token, user.telegram_id,
                                                                 links["photoUrl"], text, width, height)}
    except sc.TelegramShareError as exc:
        raise api_error(502, "share_error", f"Не удалось подготовить пересылку: {exc}") from exc


@router.get("/expresses/{express_id}")
def express_detail(express_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    report = db.get(ExpressReport, express_id)
    if report is None or (report.is_demo and not include_demo(settings)):
        raise api_error(404, "not_found", "Экспресс не найден")
    latest = _latest_version(report)
    if latest is None:
        raise api_error(404, "not_found", "У экспресса нет версий")
    return {
        **_with_ai(db, latest),
        "versions": [
            {
                "version": v.version,
                "generatedAt": _as_utc(v.generated_at),
                "status": v.status,
                "isChanged": v.is_changed,
                "changeReason": v.change_reason,
                "analysisVersion": v.analysis_version,
            }
            for v in report.versions
        ],
    }


# --- matches --------------------------------------------------------------


@router.get("/matches")
def matches(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    date_from: str | None = None,
    date_to: str | None = None,
    sport: str | None = None,
    competition_id: str | None = None,
    gender: Annotated[str | None, Query(pattern="^(men|women)$")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
    cursor: str | None = None,
) -> Page[JsonObject]:
    stmt = select(Match).order_by(Match.start_time, Match.id)
    if gender:  # пол соревнования из каталога (раздел 8 ТЗ)
        stmt = stmt.join(Competition, Competition.id == Match.competition_id).where(Competition.gender == gender)
    if (d := _iso_date(date_from, "date_from")) is not None:
        stmt = stmt.where(Match.date >= d)
    if (d := _iso_date(date_to, "date_to")) is not None:
        stmt = stmt.where(Match.date <= d)
    if sport:
        stmt = stmt.where(Match.sport == sport)
    if competition_id:
        stmt = stmt.where(Match.competition_id == competition_id)
    if not include_demo(settings):
        stmt = stmt.where(Match.is_demo.is_(False))
    rows, next_cursor = _paginate(db, stmt, limit, cursor)
    return Page[JsonObject](items=[_shown(m) for m in rows], next_cursor=next_cursor)


def _shown(match: Match) -> JsonObject:
    """Карточка для показа: поверх данных поставщика — свежий живой счёт идущего матча (Olimpbet)."""
    from app.services.olimpbet_sync import live_overlay

    return live_overlay(match.payload or {}, match.status)


def _get_match(db: Session, settings: Settings, match_id: str) -> Match:
    match = db.get(Match, match_id)
    if match is None or (match.is_demo and not include_demo(settings)):
        raise api_error(404, "not_found", "Матч не найден")
    return match


@router.get("/matches/{match_id}")
def match_detail(match_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    return _shown(_get_match(db, settings, match_id))


@router.post("/matches/{match_id}/refresh")
def match_refresh(match_id: str, _: UserDep, db: DbDep, settings: SettingsDep, auto: bool = False) -> JsonObject:
    """Обновить всё, что источник даёт по матчу (кнопка «Обновить»); auto — при открытии карточки."""
    from app.services.match_refresh import refresh_match

    info = refresh_match(db, settings, _get_match(db, settings, match_id), auto=auto)
    db.expire_all()
    return {"match": _shown(_get_match(db, settings, match_id)), "refresh": info}


@router.get("/matches/{match_id}/reports")
def match_reports(match_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    payload = _get_match(db, settings, match_id).payload
    return {"matchId": match_id, "reports": payload.get("reports", {})}


@router.get("/matches/{match_id}/football")
def match_football_details(match_id: str, _: UserDep, db: DbDep, settings: SettingsDep,
                           all_player_stats: Annotated[bool, Query(alias="allPlayerStats")] = False) -> JsonObject:
    """Подробности футбольного матча из архива (статистика по таймам, составы, игроки, события,
    начальные/последние коэффициенты, показатели команд на момент начала). Только сохранённые данные."""
    from app.services.flashscore_sync import SPORTS, football_details

    match = _get_match(db, settings, match_id)
    details = football_details(db, match, all_player_stats=all_player_stats) if match.sport in SPORTS else None
    if details is None:
        return {"matchId": match_id, "available": False,
                "reason": "Подробные данные по этому матчу не импортированы (нужен сохранённый ответ Flashscore)."}
    return {"available": True, **details}


@router.get("/matches/{match_id}/odds")
def match_odds(match_id: str, _: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    from app.services.odds import odds_table

    match = _get_match(db, settings, match_id)
    payload = match.payload
    return {
        "matchId": match_id,
        "oddsHistory": payload.get("oddsHistory"),
        # все текущие котировки: рынки × букмекеры (по последнему ответу источника)
        "table": odds_table(db, match),
        # Объёмы денег — отдельно от коэффициентов (раздел 3 ТЗ)
        "bettingVolume": payload.get("bettingVolume"),
    }


# --- history --------------------------------------------------------------


def _history_stmt(model: type[HistoryExpress] | type[HistoryEvent], settings: Settings, date_from: str | None, date_to: str | None, status_filter: str | None) -> Select:
    stmt = select(model).order_by(model.date.desc(), model.id)
    if (d := _iso_date(date_from, "date_from")) is not None:
        stmt = stmt.where(model.date >= d)
    if (d := _iso_date(date_to, "date_to")) is not None:
        stmt = stmt.where(model.date <= d)
    if status_filter:
        stmt = stmt.where(model.status == status_filter)
    if not include_demo(settings):
        stmt = stmt.where(model.is_demo.is_(False))
    return stmt


@router.get("/history/expresses")
def history_expresses(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    date_from: str | None = None,
    date_to: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
    cursor: str | None = None,
) -> Page[JsonObject]:
    stmt = _history_stmt(HistoryExpress, settings, date_from, date_to, status_filter)
    rows, next_cursor = _paginate(db, stmt, limit, cursor)
    return Page[JsonObject](items=[r.payload for r in rows], next_cursor=next_cursor)


@router.get("/history/events")
def history_events(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    date_from: str | None = None,
    date_to: str | None = None,
    sport: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
    cursor: str | None = None,
) -> Page[JsonObject]:
    stmt = _history_stmt(HistoryEvent, settings, date_from, date_to, status_filter)
    if sport:
        stmt = stmt.where(HistoryEvent.sport == sport)
    rows, next_cursor = _paginate(db, stmt, limit, cursor)
    return Page[JsonObject](items=[r.payload for r in rows], next_cursor=next_cursor)


@router.get("/history/track-record")
def history_track_record(user: UserDep, db: DbDep, settings: SettingsDep) -> JsonObject:
    """«Учёт»: прошло и ожидалось по рынку, итог, замены; запасные варианты отбора — только администраторам."""
    from app.services.access import is_admin
    from app.services.track_record import track_record

    return track_record(db, settings, is_admin(settings, user.telegram_id))


@router.get("/history/summary")
def history_summary(
    _: UserDep,
    db: DbDep,
    settings: SettingsDep,
    date_from: str | None = None,
    date_to: str | None = None,
) -> JsonObject:
    result: JsonObject = {"dateFrom": date_from, "dateTo": date_to}
    for key, model in (("expresses", HistoryExpress), ("events", HistoryEvent)):
        sub = _history_stmt(model, settings, date_from, date_to, None).order_by(None).subquery()
        counts = db.execute(select(sub.c.status, func.count()).group_by(sub.c.status)).all()
        result[key] = summarize({status_: n for status_, n in counts})
    return result
