"""Telegram-каналы прогнозистов: ссылки, отбор постов, разбор купона ИИ, режим наблюдения (без сети)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.models import DataSource, ExpertTip, SyncRun, TelegramPost
from app.providers.telegram import Post, TelegramAuthError, TelegramReader, parse_ref, parse_refs, session_path
from app.services import expert_ai as ea
from app.services import experts as svc
from app.services import telegram_experts as tg
from tests.test_expert_ai import FakeAI, _match
from tests.test_flashscore_odds import settings


def test_parse_ref_variants() -> None:
    assert parse_ref("https://t.me/game_begins7").kind == "username"
    assert parse_ref("https://t.me/game_begins7").value == "game_begins7"
    assert parse_ref("@game_begins7").value == "game_begins7"
    assert parse_ref("https://t.me/s/game_begins7").value == "game_begins7"
    inv = parse_ref("https://t.me/+QjfGfRlFsfIyZDUy")
    assert inv.kind == "invite" and inv.value == "QjfGfRlFsfIyZDUy"
    assert parse_ref("https://telegram.me/+R6d7-YptI4FjODE6").value == "R6d7-YptI4FjODE6"
    # «+» превратился в пробел (%20) при копировании ссылки
    assert parse_ref("https://t.me/%20C_FguwV4Kt5jNjYy").kind == "invite"
    assert parse_ref("https://t.me/%20C_FguwV4Kt5jNjYy").value == "C_FguwV4Kt5jNjYy"
    assert parse_ref("https://t.me/joinchat/AbCdEfGhIjKl").kind == "invite"
    assert len(parse_refs("https://t.me/a_chan, https://t.me/+xyzXYZ12345 ,")) == 2


def test_session_path_and_auth() -> None:
    assert session_path("telegram").endswith("telegram.session")
    assert session_path("/data/telegram.session") == "/data/telegram.session"
    with pytest.raises(TelegramAuthError):
        TelegramReader(0, "", "x.session")


def test_is_tip() -> None:
    assert tg.is_tip("Прогноз №67: Бавария П1 кэф 1.85", False)
    assert tg.is_tip("Ставим ТБ 2.5", False)
    assert tg.is_tip("", True)  # купон без подписи
    assert not tg.is_tip("Розыгрыш среди подписчиков! Подробности в закрепе", True)
    assert not tg.is_tip("Доброе утро, друзья", False)


class FakeReader:
    def __init__(self, posts, errors=None, auth=False) -> None:
        self.posts, self.errors, self.auth = posts, errors or {}, auth

    def fetch(self, refs, since, limit, want_photo):
        if self.auth:
            raise TelegramAuthError("нет входа")
        return self.posts, self.errors


def test_collect_extract_observe_only(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=6)
    s = settings(telegram_enabled=True, telegram_channels="https://t.me/kanal", media_dir=str(tmp_path),
                 openai_api_key="test", express_experts_enabled=True, experts_observe_sites="telegram")
    posts = [
        Post(channel_id=1, channel="Канал", ref="kanal", msg_id=10, date=now - timedelta(hours=1),
             text="Прогноз №5 ✅", photo=b"\xff\xd8jpeg", url="https://t.me/kanal/10"),
        Post(channel_id=1, channel="Канал", ref="kanal", msg_id=11, date=now - timedelta(hours=1),
             text="Розыгрыш подписок", photo=None, url="https://t.me/kanal/11"),
    ]
    with SessionLocal() as db:
        _match(db, "tg-m1", start)
        counts = tg.collect_posts(db, s, now, reader=FakeReader(posts))
        assert counts["new"] == 1 and counts["skipped"] == 1
        post = db.get(TelegramPost, "1:10")
        assert post.status == "new" and Path(post.image_path).exists()
        assert tg.collect_posts(db, s, now, reader=FakeReader(posts))["new"] == 0  # повторно не сохраняется
        assert db.get(DataSource, "telegram").status == "online"
        # ИИ читает картинку купона
        ai = FakeAI(ea.VideoPicks(picks=[
            ea.VideoPick(home="Хозяева Ю", away="Гости Ю", sport="football", pick="П2", odds=2.2, reasoning="Без пояснений")]))
        assert tg.extract_pending(db, s, client=ai) == {"posts": 1, "linked": 1}
        content = ai.inputs[0]["input"][0]["content"]
        assert content[1]["type"] == "input_image" and content[1]["image_url"].startswith("data:image/jpeg;base64,")
        post = db.get(TelegramPost, "1:10")
        assert post.status == "done" and post.image_path is None
        tip = db.query(ExpertTip).filter(ExpertTip.site == "telegram").one()
        assert tip.match_id == "tg-m1" and tip.selection["side"] == "away" and tip.author == "Канал"
        assert tip.url == "https://t.me/kanal/10"
        # наблюдение: в карточке видно, на отбор не влияет
        svc.refresh_cards(db, now)
        from app.models import Match

        assert db.get(Match, "tg-m1").payload["experts"]["count"] == 1
        assert svc.expert_picks(db, "tg-m1", min_opinions=1) == []
        sel = {"market": "win", "period": "regular_time", "side": "away", "line": None}
        assert svc.stances_for(db, {"tg-m1": ("football", sel)}, min_opinions=1) == {}
        db.query(ExpertTip).filter(ExpertTip.match_id == "tg-m1").delete()
        db.query(SyncRun).filter(SyncRun.kind == "telegram_extract").delete()
        db.delete(db.get(Match, "tg-m1"))  # общая тестовая БД: те же названия команд у других тестов
        db.commit()


def test_auth_error_offline(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    s = settings(telegram_enabled=True, telegram_channels="https://t.me/kanal", media_dir=str(tmp_path))
    with SessionLocal() as db:
        counts = tg.collect_posts(db, s, now, reader=FakeReader([], auth=True))
        assert counts.get("authError")
        assert db.get(DataSource, "telegram").status == "offline"


def test_provider_result_without_bookmaker() -> None:
    """Мнение эксперта о теннисе — без конторы: расчёт не падает (09–12.12 KeyError ронял цикл экспертов)."""
    from types import SimpleNamespace

    from app.services import flashscore_odds as fo

    with SessionLocal() as db:
        fm = SimpleNamespace(id=-1)
        orig = fo.match_sport, fo.is_swapped
        fo.match_sport, fo.is_swapped = (lambda db, fm: "tennis"), (lambda fm: False)
        try:
            assert fo.provider_result(db, fm, {"market": "win", "period": "match", "side": "home", "line": None}) is None
        finally:
            fo.match_sport, fo.is_swapped = orig
