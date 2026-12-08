"""YouTube-прогнозы и вывод ИИ по мнениям экспертов (поддельные клиенты, без сети)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.db import SessionLocal
from app.models import ExpertTip, Match, SyncRun, YoutubeVideo
from app.providers.youtube import YouTubeAuthError, is_prediction_title, pick_track, transcript_from_json3
from app.services import expert_ai as ea
from app.services import experts as svc
from app.services.rationale import build
from tests.test_flashscore_odds import COMP, settings


def test_youtube_helpers() -> None:
    assert is_prediction_title("Барселона — Атлетико | Прогноз на матч Ла Лиги")
    assert is_prediction_title("NBA Picks Today 12/8 | Best Bets")
    assert not is_prediction_title("Овечкин прервал безголевую серию / Момент дня")
    data = {"events": [{"segs": [{"utf8": "Ребятушки,"}, {"utf8": " привет"}]}, {"segs": [{"utf8": ">> ставлю П1"}]}]}
    assert transcript_from_json3(data) == "Ребятушки, привет ставлю П1"
    info = {"subtitles": {}, "automatic_captions": {
        "en": [{"ext": "json3", "url": "u-en"}], "ru-orig": [{"ext": "vtt", "url": "x"}, {"ext": "json3", "url": "u-ru"}]}}
    assert pick_track(info) == ("ru-orig", "u-ru", True)
    assert pick_track({"subtitles": {"ru": [{"ext": "json3", "url": "m"}]}, "automatic_captions": info["automatic_captions"]}) == ("ru", "m", False)
    assert pick_track({}) is None


class FakeYT:
    def __init__(self, now: datetime, auth: bool = False) -> None:
        self.now, self.auth, self.requests = now, auth, 0

    def channel_videos(self, handle: str, limit: int = 8) -> list[dict]:
        self.requests += 1
        if self.auth:
            raise YouTubeAuthError("Sign in to confirm you're not a bot")
        return [{"id": "vid1", "title": "Хозяева Ю — Гости Ю | Прогноз на матч", "duration": 300, "channel": "Каппер"},
                {"id": "vid2", "title": "Момент дня: гол", "duration": 100, "channel": "Каппер"},
                {"id": "vid3", "title": "Старый прогноз", "duration": 300, "channel": "Каппер"}]

    def video(self, vid: str) -> dict:
        self.requests += 1
        old = vid == "vid3"
        return {"id": vid, "title": "t", "channel": "Каппер ТВ", "published": self.now - timedelta(days=5 if old else 0, hours=1),
                "duration": 300, "description": "", "lang": "ru-orig", "auto": True,
                "transcript": "" if vid == "vid0" else "Ставлю на победу гостей, Гости Ю в отличной форме"}


class FakeAI:
    """responses.parse → заданные ответы по очереди."""

    def __init__(self, *answers) -> None:
        self.answers, self.inputs = list(answers), []
        self.responses = self

    def parse(self, **kw):
        self.inputs.append(kw)
        return SimpleNamespace(output_parsed=self.answers.pop(0), usage=SimpleNamespace(input_tokens=100, output_tokens=20, cost=0.001))


def _match(db, mid: str, start: datetime) -> Match:
    m = Match(id=mid, sport="football", competition_id=COMP, date=start.date().isoformat(), start_time=start,
              status="upcoming", is_demo=False,
              payload={"id": mid, "participantA": "Хозяева Ю", "participantB": "Гости Ю", "periodScores": []})
    db.add(m)
    db.commit()
    return m


def test_videos_extract_verdict_card_and_points() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now + timedelta(hours=8)
    s = settings(youtube_enabled=True, youtube_channels="@kapper", openai_api_key="test", experts_verdict_min_opinions=2)
    with SessionLocal() as db:
        _match(db, "yt-m1", start)
        counts = ea.collect_videos(db, s, now, client=FakeYT(now))
        assert counts["with_text"] == 1 and counts["skipped"] == 2  # не прогноз и старый ролик
        assert db.get(YoutubeVideo, "vid2").status == "skipped" and db.get(YoutubeVideo, "vid1").status == "new"
        assert ea.collect_videos(db, s, now, client=FakeYT(now))["new"] == 0  # повторно не запрашиваются
        # ИИ: в ролике команды в обратном порядке, «П1» — про первую из ролика (Гости Ю) → победа гостей
        picks = ea.VideoPicks(picks=[
            ea.VideoPick(home="Гости Ю", away="Хозяева Ю", sport="football", pick="П1", odds=2.1, reasoning="Гости в форме."),
            ea.VideoPick(home="Хозяева Ю", away="Гости Ю", sport="football", pick="ТБ 2.5", reasoning="Обе забивают."),
            ea.VideoPick(home="Другие", away="Команды", sport="football", pick="П2", reasoning="—")])
        out = ea.extract_pending(db, s, client=FakeAI(picks))
        assert out == {"videos": 1, "linked": 2}
        tips = {t.pick_raw: t for t in db.query(ExpertTip).filter(ExpertTip.site == "youtube")}
        assert tips["П1"].selection["side"] == "away" and tips["П1"].match_id == "yt-m1" and float(tips["П1"].odds) == 2.1
        assert tips["П1"].author == "Каппер ТВ" and tips["П1"].url == "https://youtu.be/vid1"
        assert db.get(YoutubeVideo, "vid1").status == "done"
        # ещё мнение с сайта — за гостей
        db.add(ExpertTip(site="stavka", external_id="s1", sport="football", home="Хозяева Ю", away="Гости Ю",
                         start_time=start, pick_raw="one_x_two:w2", author="Пётр", author_stats={}, text="Гости сильнее",
                         selection={"market": "win", "period": "regular_time", "side": "away", "line": None}, match_id="yt-m1"))
        db.commit()
        # вывод ИИ: варианты по числу голосов — 1. победа гостей (2), 2. тотал больше (1)
        ai = FakeAI(ea.Verdict(choice=1, confidence="medium", summary="Большинство за гостей.",
                               arguments_for=["Гости в форме"], arguments_against=["Хозяева дома"]))
        assert ea.verdicts(db, s, client=ai, now=now) == {"ok": 1}
        assert "1. Победа Гости Ю — 2" in ai.inputs[0]["input"]
        row = db.query(ExpertTip).filter(ExpertTip.site == "ai").one()
        assert row.selection["side"] == "away" and row.extra["votes"] == 2 and row.extra["confidence"] == "medium"
        assert ea.verdicts(db, s, client=FakeAI(), now=now) == {"same": 1}  # входные мнения те же — без вызова
        assert db.query(SyncRun).filter(SyncRun.provider == "experts_ai").count() == 2
        # карточка и доводы события
        svc.refresh_cards(db, now)
        block = db.get(Match, "yt-m1").payload["experts"]
        assert block["count"] == 3 and block["ai"]["pick"] == "Победа Гости Ю"
        assert all(t["author"] != "ИИ по мнениям экспертов" for t in block["tips"])  # вывод ИИ — не голос
        leg = {"participantA": "Хозяева Ю", "participantB": "Гости Ю", "sport": "football",
               "selection": {"market": "win", "period": "regular_time", "side": "home", "line": None}}
        pts = {p["kind"]: p for p in build(db.get(Match, "yt-m1").payload, leg)}
        assert pts["experts_ai"]["stance"] == "against" and pts["experts"]["stance"] == "against"
        # матч сыгран 0:1 — вывод ИИ рассчитан как обычный прогноз
        m = db.get(Match, "yt-m1")
        m.status = "finished"
        m.payload = {**m.payload, "score": "0:1", "periodScores": [{"label": "Основное время", "home": 0, "away": 1}]}
        db.commit()
        svc.settle(db)
        assert db.query(ExpertTip).filter(ExpertTip.site == "ai").one().result == "won"
        assert svc.stats(db, start - timedelta(days=1), min_tips=1)["sites"]["ai"]["won"] == 1
        # общая тестовая БД: не оставлять прогнозы для других тестов статистики
        db.query(ExpertTip).filter(ExpertTip.match_id == "yt-m1").delete()
        db.commit()


def test_auth_error_marks_source_offline() -> None:
    now = datetime.now(timezone.utc)
    s = settings(youtube_enabled=True, youtube_channels="@a,@b")
    with SessionLocal() as db:
        counts = ea.collect_videos(db, s, now, client=FakeYT(now, auth=True))
        assert counts.get("authError")
        from app.models import DataSource

        assert db.get(DataSource, "youtube").status == "offline"


def test_ai_budget_is_separate() -> None:
    now = datetime.now(timezone.utc)
    s = settings(openai_api_key="test", experts_ai_daily_limit=1)
    with SessionLocal() as db:
        db.query(SyncRun).filter(SyncRun.provider == "experts_ai").delete()
        db.add(SyncRun(provider="experts_ai", sport="all", kind="expert_verdict", params={}, status="ok",
                       requests_made=1, started_at=now, finished_at=now))
        db.commit()
        assert not ea._ai_budget(db, s)


def test_request_limit_does_not_starve_later_channels() -> None:
    """Сначала списки всех каналов, затем ролики по очереди из каждого: лимит не съедается первым каналом."""
    from app.providers.youtube import YouTubeError

    now = datetime.now(timezone.utc)

    class Limited:
        def __init__(self) -> None:
            self.requests, self.fetched = 0, []

        def channel_videos(self, handle: str, limit: int = 8) -> list[dict]:
            self.requests += 1
            return [{"id": f"rr{handle[1]}{i}", "title": f"Матч {i} | Прогноз", "channel": handle} for i in range(4)]

        def video(self, vid: str) -> dict:
            if self.requests >= 5:
                raise YouTubeError("лимит запросов цикла")
            self.requests += 1
            self.fetched.append(vid)
            return {"id": vid, "title": "t", "channel": "К", "published": now, "duration": 1, "description": "",
                    "lang": "ru", "auto": False, "transcript": "Ставлю П1"}

    yt = Limited()
    s = settings(youtube_enabled=True, youtube_channels="@a,@b,@c")
    with SessionLocal() as db:
        ea.collect_videos(db, s, now, client=yt)
        assert yt.fetched == ["rra0", "rrb0"]  # 3 списка + по ролику из двух каналов
        assert db.get(YoutubeVideo, "rra1") is None  # не обработан — возьмём в следующем цикле
        db.query(YoutubeVideo).filter(YoutubeVideo.id.like("rr%")).delete(synchronize_session=False)
        db.commit()


def test_verdict_text_cleanup_and_language() -> None:
    assert ea.clean_text("Самый проходимый — №1 Фора Галатасарай (0). В пользу него [5] не проиграет.") == \
        "Самый проходимый — Фора Галатасарай (0). В пользу него не проиграет."
    assert ea.clean_text("самый убедительный — вариант 3: Тотал больше (5.5).") == "Самый убедительный — Тотал больше (5.5)."
    assert not ea.is_russian("Most voices point to Viking scoring at least twice")
    assert ea.is_russian("Большинство за победу «Барселоны»: серия побед, домашний «Камп Ноу» (Camp Nou).")
