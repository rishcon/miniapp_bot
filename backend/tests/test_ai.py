"""ИИ-объяснения: схема, проверка фактов, кеш, лимиты — с подставным клиентом OpenAI."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.ai.explainer import (
    ExpressExplanation,
    LegExplanation,
    build_facts,
    explain_pending,
    explain_version,
    latest_ok,
    validate,
)
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.main import app
from app.models import AiExplanation, ExpressReport, ExpressReportVersion

DAY = "2026-12-09"


def leg(i: int) -> dict:
    return {
        "matchId": f"ai-m{i}", "sport": "football", "participantA": f"Home{i}", "participantB": f"Away{i}",
        "tournament": "Английская Премьер-лига", "startTimeIso": "2026-12-09T15:00:00Z",
        "outcomeText": f"Победа Home{i}", "gamePeriod": "Основное время", "odds": 1.75 + i / 100,
        "oddsQuote": {"bookmaker": "1xBet", "source": "API-Sports", "fetchedAt": "2026-12-09T02:00:00Z"},
        "status": "preliminary", "isChanged": False,
        "market": {"bookmakers": 6, "probabilityPct": 56.2, "minPct": 54.8, "maxPct": 57.2},
    }


PAYLOAD = {
    "id": "exp-ai-1", "title": "Экспресс №1", "date": DAY, "totalOdds": 3.13, "status": "preliminary", "isChanged": False,
    "legs": [leg(1), leg(2)], "limitations": ["Составы и травмы не анализировались: источники не подключены."],
    "verificationStages": [{"id": "st-recheck-ai-m1", "status": "scheduled", "scheduledAt": "2026-12-09T14:30:00Z", "note": "x"}],
}


def good_output() -> ExpressExplanation:
    return ExpressExplanation(
        summary="Экспресс из двух событий с общим коэффициентом 3.13. Отбор основан на оценке рынка, а не на собственной модели.",
        summary_fact_ids=["E.total", "E.method"],
        legs=[
            LegExplanation(match_id=f"ai-m{i}", explanation=f"Рынок оценивает исход примерно в 56.2%: так считают 6 букмекеров, разброс 54.8–57.2%.",
                           risks=["Разброс оценок букмекеров заметный."], fact_ids=[f"L{i}.market", f"L{i}.selection"])
            for i in (1, 2)
        ],
    )


class FakeOpenAI:
    def __init__(self, output: ExpressExplanation | None = None, refusal: str | None = None) -> None:
        self.output, self.refusal, self.calls = output, refusal, []
        self.responses = SimpleNamespace(parse=self._parse)

    def _parse(self, **kwargs):  # noqa: ANN003, ANN202
        self.calls.append(kwargs)
        content = [SimpleNamespace(type="refusal", refusal=self.refusal)] if self.refusal else []
        return SimpleNamespace(
            output_parsed=None if self.refusal else self.output, output=[SimpleNamespace(content=content)],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=300), model="gpt-test", status="completed", incomplete_details=None,
        )


@pytest.fixture()
def version():
    with SessionLocal() as db:
        _cleanup(db)
        report = ExpressReport(id="exp-ai-1", date=DAY, title="Экспресс №1", is_demo=False)
        db.add(report)
        v = ExpressReportVersion(report=report, version=1, generated_at=datetime(2026, 12, 9, 2, tzinfo=timezone.utc), status="preliminary",
                                 is_changed=False, total_odds=Decimal("3.13"), analysis_version="market-v1", payload=PAYLOAD)
        db.add(v)
        db.commit()
        vid = v.id
    yield vid
    with SessionLocal() as db:
        _cleanup(db)


def _cleanup(db) -> None:
    db.execute(delete(AiExplanation))
    db.execute(delete(ExpressReportVersion).where(ExpressReportVersion.report_id == "exp-ai-1"))
    db.execute(delete(ExpressReport).where(ExpressReport.id == "exp-ai-1"))
    db.commit()


def ai_settings(**kw) -> Settings:  # noqa: ANN003
    return Settings(**{**get_settings().model_dump(), "openai_api_key": "sk-test", "openai_model": "gpt-test", **kw})


def test_facts_are_numbered_and_complete() -> None:
    facts = build_facts(PAYLOAD)
    ids = [f["id"] for f in facts["facts"]]
    assert {"E.total", "E.method", "L1.odds", "L1.market", "L2.selection"} <= set(ids)
    assert not any(i.startswith("E.limit") or i.endswith((".recheck", ".status")) or i == "E.status" for i in ids)  # технику не передаём
    assert [l["match_id"] for l in facts["legs"]] == ["ai-m1", "ai-m2"]
    assert any("20:00" in f["text"] for f in facts["facts"] if f["id"] == "L1.match")  # время по Алматы


def test_validate_accepts_good_and_rejects_bad() -> None:
    facts = build_facts(PAYLOAD)
    assert validate(good_output(), facts) == []

    invented = good_output()
    invented.legs[0].explanation = "Команда выиграла 7 из 8 последних матчей при 63% владения."
    assert any("числа" in p for p in validate(invented, facts))

    unknown_ref = good_output()
    unknown_ref.legs[1].fact_ids = ["L9.form"]
    assert any("несуществующие" in p for p in validate(unknown_ref, facts))

    missing = good_output()
    missing.legs = missing.legs[:1]
    assert any("События не совпадают" in p for p in validate(missing, facts))

    promise = good_output()
    promise.summary = "Этот экспресс гарантированно зайдёт."
    assert any("обещание" in p for p in validate(promise, facts))

    blanks = good_output()  # пустые строки в рисках отбрасываются, остальной ответ принимается
    blanks.legs[0].risks = ["", *blanks.legs[0].risks, "  "]
    assert validate(blanks, facts) == [] and "" not in blanks.legs[0].risks
    only_blank = good_output()  # рисков нет совсем — не повод отклонять описание
    only_blank.legs[0].risks = ["", " "]
    assert validate(only_blank, facts) == []

    tech = good_output()
    tech.legs[0].explanation = "В фактах указано 1-е место у хозяев, учтены только матчи турниров каталога."
    assert any("технические слова" in p for p in validate(tech, facts))


def test_explain_ok_is_cached_and_exposed_in_api(version, auth_headers) -> None:
    fake = FakeOpenAI(good_output())
    s = ai_settings()
    with SessionLocal() as db:
        v = db.get(ExpressReportVersion, version)
        row = explain_version(db, v, s, client=fake)
        assert row.status == "ok" and row.input_tokens == 1200
        kwargs = fake.calls[0]
        assert kwargs["text_format"] is ExpressExplanation and kwargs["store"] is False
        assert kwargs["reasoning"] == {"effort": "medium"} and "L1.market" in kwargs["input"]
        # те же факты — повторного вызова нет
        explain_version(db, v, s, client=fake)
        assert len(fake.calls) == 1
        assert latest_ok(db, version)["legs"][0]["matchId"] == "ai-m1"

    res = TestClient(app).get(f"/api/v1/expresses?date={DAY}", headers=auth_headers)
    mine = next(x for x in res.json() if x["id"] == "exp-ai-1")  # в тот же день могут быть экспрессы других тестов
    assert mine["aiExplanation"]["summary"].startswith("Экспресс из двух")
    assert "проверен" in mine["aiExplanation"]["note"]


def test_rejected_and_refused_are_not_shown(version) -> None:
    bad = good_output()
    bad.legs[0].explanation = "Хозяева не проигрывают 12 матчей подряд."
    with SessionLocal() as db:
        v = db.get(ExpressReportVersion, version)
        row = explain_version(db, v, ai_settings(), client=FakeOpenAI(bad))
        assert row.status == "rejected" and row.output is not None  # сохранено для аудита
        assert latest_ok(db, version) is None
        db.execute(delete(AiExplanation))
        db.commit()
        row = explain_version(db, v, ai_settings(), client=FakeOpenAI(refusal="I can't help with that."))
        assert row.status == "refused" and latest_ok(db, version) is None


def test_no_key_and_daily_limit(version) -> None:
    with SessionLocal() as db:
        v = db.get(ExpressReportVersion, version)
        assert explain_version(db, v, ai_settings(openai_api_key="")) is None
        fake = FakeOpenAI(good_output())
        assert explain_version(db, v, ai_settings(ai_daily_call_limit=0), client=fake) is None
        assert fake.calls == []


def test_explain_pending_only_latest_version(version) -> None:
    fake = FakeOpenAI(good_output())
    with SessionLocal() as db:
        assert explain_pending(db, ai_settings(), client=fake, days_back=400) == 1
        assert explain_pending(db, ai_settings(), client=fake, days_back=400) == 0  # уже объяснено
        assert len(fake.calls) == 1


def test_reasoning_omitted_when_not_configured(version) -> None:
    fake = FakeOpenAI(good_output())
    with SessionLocal() as db:
        explain_version(db, db.get(ExpressReportVersion, version), ai_settings(openai_reasoning_effort=""), client=fake)
    assert "reasoning" not in fake.calls[0]


def test_fact_ids_removed_from_user_text() -> None:
    from app.ai.explainer import clean_text

    assert clean_text("Статус события предварительный (L1.status).") == "Статус события предварительный."
    assert clean_text("Риск (E.limit1, L2.market) остаётся.") == "Риск остаётся."
    assert clean_text("Коэффициент 1.75 у 1xBet.") == "Коэффициент 1.75 у 1xBet."


def test_rejected_answer_revalidated_under_current_rules(version, monkeypatch) -> None:  # noqa: ANN001
    """Ответ, отклонённый по устаревшему правилу (пустые строки в рисках), принимается при повторной проверке —
    без нового запроса к ИИ."""
    from app.ai import explainer

    blanks = good_output()
    blanks.legs[0].risks = ["", *blanks.legs[0].risks]
    with SessionLocal() as db:
        v = db.get(ExpressReportVersion, version)
        monkeypatch.setattr(explainer, "validate", lambda out, facts: ["risk: пустой текст"])  # старое строгое правило
        row = explain_version(db, v, ai_settings(), client=FakeOpenAI(blanks))
        assert row.status == "rejected"
        monkeypatch.undo()
        fake = FakeOpenAI(good_output())
        row = explain_version(db, v, ai_settings(), client=fake)
        assert row.status == "ok" and fake.calls == [] and latest_ok(db, version) is not None


def test_stance_marks_removed_from_risks() -> None:
    from app.ai.explainer import clean_output

    out = good_output()
    out.legs[0].risks = ["[против] Соперник выиграл 4 из 5."]
    assert clean_output(out).legs[0].risks == ["Соперник выиграл 4 из 5."]


def test_source_names_removed_from_user_text() -> None:
    from app.ai.explainer import clean_text

    assert clean_text("У Каролины не сыграют Элерс (по данным Flashscore) и Станковен.") == "У Каролины не сыграют Элерс и Станковен."
    assert clean_text("Коэффициент Winline.ru 1.55, у 1xBet.kz 1.45.") == "Коэффициент Winline 1.55, у 1xBet 1.45."
    assert clean_text("Травм нет по данным поставщика травм.") == "Травм нет."


def test_story_copied_to_match_card_and_kept_while_outcome_same(version) -> None:
    """Описание прогноза ИИ видно и в карточке матча; при смене исхода — пропадает."""
    from app.models import Match
    from app.services.express import update_match_prediction

    with SessionLocal() as db:
        db.execute(delete(Match).where(Match.id.in_(["ai-m1", "ai-m2"])))
        for i in (1, 2):
            db.add(Match(id=f"ai-m{i}", sport="football", competition_id="fb-eng-premier-league", date=DAY,
                         start_time=datetime(2026, 12, 9, 15, tzinfo=timezone.utc), status="scheduled", is_demo=False,
                         payload={"participantA": f"Home{i}", "participantB": f"Away{i}",
                                  "prediction": {"outcomeText": f"Победа Home{i}" if i == 1 else "Победа Away2"}}))
        db.commit()
        v = db.get(ExpressReportVersion, version)
        assert explain_version(db, v, ai_settings(), client=FakeOpenAI(good_output())).status == "ok"
        m1, m2 = db.get(Match, "ai-m1"), db.get(Match, "ai-m2")
        story = m1.payload["prediction"]["story"]
        assert story["text"].startswith("Рынок оценивает") and story["outcomeText"] == "Победа Home1"
        assert "story" not in m2.payload["prediction"]  # карточка показывает другой исход — не трогаем
        now = datetime(2026, 12, 9, 14, 30, tzinfo=timezone.utc)
        update_match_prediction(db, m1, {**leg(1), "outcomeType": "win"}, "recheck", now)
        assert m1.payload["prediction"]["story"]["text"] == story["text"]  # тот же исход — описание остаётся
        update_match_prediction(db, m1, {**leg(1), "outcomeType": "win", "outcomeText": "Ничья"}, "recheck", now)
        assert m1.payload["prediction"]["story"] is None
        db.execute(delete(Match).where(Match.id.in_(["ai-m1", "ai-m2"])))
        db.commit()


def test_prompt_has_sample_and_no_dates_rule() -> None:
    from app.ai.explainer import INSTRUCTIONS, PROMPT_VERSION

    assert PROMPT_VERSION == "express-v11"
    assert "остро нуждается в очках" in INSTRUCTIONS and "Не перечисляй даты" in INSTRUCTIONS
    assert "Не спорь сам с собой" in INSTRUCTIONS and "главный риск" in INSTRUCTIONS


def test_rejected_answer_retried_once_with_remarks(version) -> None:
    bad = good_output()
    bad.legs[0].explanation = "В данных указаны места команд."

    class Seq(FakeOpenAI):
        def __init__(self, outs):  # noqa: ANN001
            super().__init__(outs[0])
            self.outs = outs

        def _parse(self, **kw):  # noqa: ANN003, ANN202
            self.output = self.outs[len(self.calls)]
            return super()._parse(**kw)

    fake = Seq([bad, good_output()])
    with SessionLocal() as db:
        row = explain_version(db, db.get(ExpressReportVersion, version), ai_settings(), client=fake)
    assert row.status == "ok" and len(fake.calls) == 2 and row.input_tokens == 2400
    assert "технические слова" in fake.calls[1]["input"] and "Предыдущий ответ отклонён" in fake.calls[1]["input"]


def test_previous_explanation_shown_while_outcomes_same(version) -> None:
    """Новая версия без своего объяснения (лимит ИИ) показывает прежнее — пока события и исходы те же."""
    import copy

    with SessionLocal() as db:
        v1 = db.get(ExpressReportVersion, version)
        assert explain_version(db, v1, ai_settings(), client=FakeOpenAI(good_output())).status == "ok"
        same = ExpressReportVersion(report_id="exp-ai-1", version=2, generated_at=v1.generated_at, status="preliminary",
                                    is_changed=False, total_odds=v1.total_odds, analysis_version="market-v1",
                                    payload={**copy.deepcopy(PAYLOAD), "totalOdds": 3.2})
        changed_payload = copy.deepcopy(PAYLOAD)
        changed_payload["legs"][0]["outcomeText"] = "Ничья"
        changed = ExpressReportVersion(report_id="exp-ai-1", version=3, generated_at=v1.generated_at, status="preliminary",
                                       is_changed=True, total_odds=v1.total_odds, analysis_version="market-v1",
                                       payload=changed_payload)
        db.add_all([same, changed])
        db.commit()
        assert latest_ok(db, same.id)["legs"][0]["matchId"] == "ai-m1"
        assert latest_ok(db, changed.id) is None


class NoCreditsOpenAI:
    """OpenAI без средств на счёте: каждый вызов — 429 insufficient_quota."""

    def __init__(self) -> None:
        self.calls = 0
        self.responses = SimpleNamespace(parse=self._parse)

    def _parse(self, **kwargs):  # noqa: ANN003, ANN202
        import httpx
        import openai

        self.calls += 1
        raise openai.RateLimitError("Error code: 429 - You have no credits remaining.",
                                    response=httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com")),
                                    body=None)


def test_ai_failure_pauses_retries_and_is_not_counted(version) -> None:
    """07–08.12.2026: пустой счёт OpenAI → повтор каждую минуту, ошибки съели суточный лимит за час."""
    from app.ai.explainer import calls_today

    broke = NoCreditsOpenAI()
    with SessionLocal() as db:
        assert explain_pending(db, ai_settings(), client=broke, days_back=400) == 0
        assert broke.calls == 1
        assert explain_pending(db, ai_settings(), client=broke, days_back=400) == 0  # пауза после сбоя
        assert broke.calls == 1
        assert calls_today(db) == 0  # неоплаченная ошибка лимит не расходует
        db.query(AiExplanation).update({AiExplanation.created_at: datetime(2020, 1, 1)})
        db.commit()
        fake = FakeOpenAI(good_output())
        assert explain_pending(db, ai_settings(), client=fake, days_back=400) == 1  # пауза прошла — снова работает


def test_openrouter_adapter_translates_search_and_routing() -> None:
    """OpenRouter: тот же Responses API; поиск — openrouter:web_search, без include/store, только провайдеры
    со строгой схемой ответа, самый дешёвый."""
    from app.ai.explainer import _OpenRouterResponses

    seen = {}
    inner = SimpleNamespace(responses=SimpleNamespace(parse=lambda **kw: seen.update(kw) or "ok"), models=None)
    s = ai_settings(ai_provider="openrouter", openrouter_api_key="or-test", openrouter_model="deepseek/x")
    assert s.ai_key == "or-test" and s.ai_model == "deepseek/x" and s.ai_name == "OpenRouter"
    r = _OpenRouterResponses(inner, s)
    assert r.parse(model=s.ai_model, input="x", tools=[{"type": "web_search", "search_context_size": "low"}],
                   include=["web_search_call.action.sources"], store=False) == "ok"
    assert seen["tools"] == [{"type": "openrouter:web_search", "parameters": {"engine": "exa", "max_results": 5, "max_uses": 2}}]
    assert "include" not in seen and "store" not in seen
    assert seen["extra_body"]["provider"] == {"require_parameters": True, "sort": "price"}
    assert seen["model"] == "deepseek/x"


def test_truncated_answer_retried_without_reasoning(version) -> None:
    """Рассуждение съело лимит ответа (status=incomplete) — одна повторная попытка без рассуждения."""
    class Truncating(FakeOpenAI):
        def _parse(self, **kwargs):  # noqa: ANN003, ANN202
            if not self.calls:
                self.calls.append(kwargs)
                return SimpleNamespace(output_parsed=None, output=[SimpleNamespace(content=[])],
                                       usage=SimpleNamespace(input_tokens=1000, output_tokens=8000), model="m",
                                       status="incomplete", incomplete_details="max_output_tokens")
            return super()._parse(**kwargs)

    fake = Truncating(good_output())
    with SessionLocal() as db:
        row = explain_version(db, db.get(ExpressReportVersion, version), ai_settings(), client=fake)
        assert row.status == "ok" and len(fake.calls) == 2
        assert fake.calls[0]["reasoning"] == {"effort": "medium"} and fake.calls[1]["reasoning"] == {"effort": "low"}
        assert row.output_tokens == 8300  # учтены обе попытки
