"""Проверка кандидатов перед сборкой: факты ИИ только со ссылкой на открытую страницу, ИИ может только снять событие."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import delete

from app.ai.precheck import Finding, PrecheckResult, verify
from app.db import SessionLocal
from app.models import ExpressItem, ExpressReport, ExpressReportVersion, Match, PickCheck
from app.services.express import build_expresses
from app.services.flashscore_odds import mirror_to_snapshots
from app.services.gameday import game_day_iso
from app.services.pick_check import decide
from tests.test_flashscore_odds import MARKET, add_quotes, make_match, settings

KICK = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)


def finding(**kw) -> Finding:
    base = dict(team="home", kind="injury", player="Игрок", statement="Игрок травмирован и пропустит матч.",
                impact="against", impact_reason="Лидер атаки хозяев.", severity="high", certainty="confirmed",
                source_url="https://news.example.com/club/injury-123", source_name="Example", published="2026-12-04")
    base.update(kw)
    return Finding(**base)


def test_verify_keeps_only_opened_pages_and_fresh_news() -> None:
    sources = [{"url": "https://www.news.example.com/club/injury-123/", "title": "t"}]
    res = PrecheckResult(summary="", findings=[
        finding(),
        finding(source_url="https://invented.example.org/story"),
        finding(source_url="https://news.example.com/"),
        finding(published="2026-10-01"),
        finding(statement="Хозяева гарантированно проиграют."),
    ])
    accepted, dropped = verify(res, sources + [{"url": "https://news.example.com/", "title": ""}], KICK)
    assert len(accepted) == 1  # www и слеш в конце не мешают сверке
    reasons = {d["dropReason"] for d in dropped}
    assert reasons == {"ссылки нет среди страниц, открытых при поиске", "ссылка на главную страницу сайта, а не на публикацию",
                       "публикация старше 10 дней до матча", "обещание результата"}


def test_decide_rules() -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    high = finding().model_dump()  # опубликовано 2026-12-04 — свежее
    medium = finding(severity="medium").model_dump()
    rumour = finding(certainty="speculation").model_dump()
    favour = finding(impact="for").model_dump()
    old = finding(published="2026-11-25").model_dump()
    undated = finding(published=None).model_dump()
    other = finding(kind="other").model_dump()
    rest = {"impact": "against", "severity": "medium", "text": "Отдых 2 дня"}
    assert decide([high], [], now)[0] == "veto"
    assert decide([medium], [], now)[0] == "keep"
    assert decide([medium], [rest], now)[0] == "veto"
    assert decide([rumour, favour], [], now)[0] == "keep"  # слухи и факты «за» событие не снимают
    assert decide([old], [], now)[0] == "keep"  # давно известно — уже в коэффициентах
    assert decide([undated], [], now)[0] == "keep" and decide([undated], [rest], now)[0] == "veto"  # без даты — medium
    assert decide([other], [], now)[0] == "keep"  # «другое» не бывает важным
    assert decide([other, other, medium], [], now)[0] == "keep"  # прошлые счета и статистика не считаются


class FakeOpenAI:
    """Ответ responses.parse: страница открыта при поиске; «плохой» матч получает травму лидера."""

    def __init__(self, bad_team: str) -> None:
        self.bad_team, self.calls = bad_team, []
        self.responses = SimpleNamespace(parse=self.parse)

    def parse(self, **kw):
        self.calls.append(kw["input"])
        assert kw["tools"][0]["type"] == "web_search"
        url = f"https://news.example.com/m/{len(self.calls)}"
        findings = [finding(source_url=url, published="2026-12-05")] if self.bad_team in kw["input"] else []
        return SimpleNamespace(
            model="fake", status="completed", usage=SimpleNamespace(input_tokens=100, output_tokens=50),
            output=[SimpleNamespace(type="web_search_call", action=SimpleNamespace(sources=[SimpleNamespace(url=url, title="")]))],
            output_parsed=PrecheckResult(findings=findings, summary="Проверено."))


def test_build_replaces_vetoed_leg_and_caches_checks() -> None:
    _build_with_bad_news(veto=True)


def test_build_warns_only_by_default() -> None:
    """С 10.12.2026 серьёзные доводы ИИ «против» не снимают событие — оно остаётся с предупреждением."""
    _build_with_bad_news(veto=False)


def _build_with_bad_news(veto: bool) -> None:
    now = KICK - timedelta(hours=10)
    day = game_day_iso(KICK)
    with SessionLocal() as db:
        versions = db.query(ExpressReportVersion.id).filter(ExpressReportVersion.report_id.like(f"exp-{day}-%"))
        db.execute(delete(ExpressItem).where(ExpressItem.version_id.in_(versions)))
        db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id.like(f"exp-{day}-%")))
        db.execute(delete(ExpressReport).where(ExpressReport.id.like(f"exp-{day}-%")))
        db.query(Match).filter(Match.date == day, Match.is_demo.is_(False)).update({"date": "1999-01-01"})
        fms = []
        for i in range(4):
            fm = make_match(db, f"PCK{'V' if veto else 'W'}{i}", KICK + timedelta(minutes=15 * i))
            db.get(Match, fm.match_id).date = day
            add_quotes(db, fm, now, MARKET)
            mirror_to_snapshots(db, fm)
            fms.append(fm)
        db.commit()
        bad = db.get(Match, fms[0].match_id).payload["participantA"]
        fake = FakeOpenAI(bad)
        s = settings(express_max_per_day=1, openai_api_key="test", ai_precheck_veto=veto)
        reports = build_expresses(db, s, day, now, client=fake)
        assert len(reports) == 1
        payload = reports[0].versions[-1].payload
        legs = {leg["matchId"] for leg in payload["legs"]}
        if not veto:
            from app.services.messages import built

            assert fms[0].match_id in legs and payload.get("rejectedCandidates", []) == []
            warned = next(leg for leg in payload["legs"] if leg["matchId"] == fms[0].match_id)
            assert warned["precheck"]["verdict"] == "veto"
            assert "только предупреждение" in payload["verificationStages"][1]["note"]
            assert "серьёзные новости против" in built(reports[0], payload, "Asia/Almaty", None)
            db.rollback()
            return
        assert fms[0].match_id not in legs  # снятое событие заменено
        assert [r["matchId"] for r in payload["rejectedCandidates"]] == [fms[0].match_id]
        assert all(leg["precheck"]["verdict"] == "keep" and leg["precheck"]["aiUsed"] for leg in payload["legs"])
        assert payload["verificationStages"][1]["id"] == "st-precheck"
        rejected = payload["rejectedCandidates"][0]["precheck"]["findings"][0]
        assert rejected["url"].startswith("https://news.example.com/") and rejected["severity"] == "high"
        assert db.query(PickCheck).filter(PickCheck.match_id == fms[0].match_id).count() == 1
        db.rollback()


def test_old_injury_in_fresh_report_does_not_veto() -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    daily = finding(published="2026-12-04", first_reported="2026-11-10").model_dump()
    assert decide([daily], [], now)[0] == "keep"


def test_doubtful_and_balanced_losses_do_not_veto() -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    doubtful = finding(status="doubtful").model_dump()
    out = finding(status="out").model_dump()
    rival_out = finding(team="away", status="out", impact="for").model_dump()
    assert decide([doubtful], [], now)[0] == "keep"
    assert decide([out], [], now)[0] == "veto"
    assert decide([out, rival_out], [], now)[0] == "keep"  # обе команды потеряли лидера


def test_only_doubtful_mediums_do_not_veto() -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    d1 = finding(status="doubtful", severity="medium", player="A").model_dump()
    d2 = finding(status="doubtful", severity="high", player="B").model_dump()
    out = finding(status="out", severity="medium", player="C").model_dump()
    assert decide([d1, d2], [], now)[0] == "keep"
    assert decide([d1, out], [], now)[0] == "veto"


def test_truncated_ai_answer_does_not_break_research() -> None:
    """Обрезанный JSON (pydantic ValidationError) — проверка без ИИ с пометкой, без исключения: сборка продолжается."""
    from app.ai.precheck import research
    from app.config import get_settings

    class Truncated:
        def __init__(self) -> None:
            self.responses = SimpleNamespace(parse=self.parse)

        def parse(self, **kw):
            return PrecheckResult.model_validate_json('{"findings": [{"status":')

    out = research(get_settings(), {"home": "A", "away": "B", "sport": "football", "outcome": "П1",
                                    "startTimeIso": "2026-12-08T20:00:00Z"}, client=Truncated())
    assert out["status"] == "error" and "не по схеме" in out["problems"][0]


def test_openrouter_low_reasoning_means_no_reasoning() -> None:
    from app.ai.explainer import _OpenRouterResponses
    from app.config import get_settings

    adapted = _OpenRouterResponses(None, get_settings())._adapt({"model": "m", "reasoning": {"effort": "low"}})
    assert adapted["reasoning"] == {"enabled": False}
    kept = _OpenRouterResponses(None, get_settings())._adapt({"model": "m", "reasoning": {"effort": "medium"}})
    assert kept["reasoning"] == {"effort": "medium"}


def test_known_absences_do_not_veto_and_team_is_fixed():
    """Потеря уже в списке отсутствующих Flashscore — рынок её учёл: показывается, но событие не снимает.
    Игрок из списка соперника переносится к сопернику."""
    from types import SimpleNamespace

    from app.services.pick_check import decide, mark_known

    match = SimpleNamespace(payload={"injuries": {"sideA": [{"name": "Ренч Д."}, {"name": "Ламин Ямаль"}],
                                                  "sideB": [{"name": "Осимхен В."}]}})
    base = {"kind": "injury", "status": "out", "impact": "against", "severity": "high", "certainty": "confirmed",
            "published": "2026-12-08", "statement": "не сыграет"}
    findings = [dict(base, team="home", player="Девин Ренш"), dict(base, team="home", player="Ламин Ямаль"),
                dict(base, team="home", player="Виктор Осимхен")]
    assert mark_known(findings, match) == 3
    assert findings[2]["team"] == "away" and findings[2]["team_ai"] == "home"
    assert decide(findings, [], datetime(2026, 12, 8, 12, tzinfo=timezone.utc))[0] == "keep"
    short = [dict(base, team="away", player="Дезире Дуэ")]  # фамилия из 3 букв
    match.payload["injuries"]["sideB"].append({"name": "Дуэ Д."})
    assert mark_known(short, match) == 1
    fresh = [dict(base, team="home", player="Новый Игрок")]
    assert mark_known(fresh, match) == 0
    assert decide(fresh, [], datetime(2026, 12, 8, 12, tzinfo=timezone.utc))[0] == "veto"
