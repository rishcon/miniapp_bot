"""Сообщения бота: одинаковая понятная структура (матч, вид спорта/турнир/время, ставка и кэф), HTML-экранирование."""

from __future__ import annotations

from types import SimpleNamespace

from app.bot.main import plain
from app.services import messages

LEG = {"matchId": "m1", "sport": "volleyball", "country": "Россия", "tournament": "Суперлига",
       "participantA": "Локомотив <Нск>", "participantB": "Кузбасс", "startTimeIso": "2026-12-03T12:00:00Z",
       "outcomeText": "Фора Локомотив (-12.5)", "odds": 1.55, "status": "preliminary"}
REPORT = SimpleNamespace(title="Экспресс №1", date="2026-12-03")


def test_built_message_is_structured_and_escaped() -> None:
    text = messages.built(REPORT, {"totalOdds": 3.07, "bookmaker": "1xBet.kz", "legs": [LEG]}, "Asia/Almaty",
                          "2026-12-03T11:30:00Z")
    lines = text.splitlines()
    assert lines[0] == "🆕 <b>Экспресс №1</b> на 3 декабря"
    assert lines[1] == "Общий кэф <b>3.07</b> — 1xBet"
    assert "<b>1. Локомотив &lt;Нск&gt; — Кузбасс</b>" in lines
    assert "Волейбол · Россия · Суперлига · 17:00" in lines  # время — по Алматы
    assert "Ставка: Фора Локомотив (-12.5) · кэф <b>1.55</b>" in lines
    assert "Проверка всех событий перед матчами — в 16:30." in lines and messages.REFRESH_TIP in lines
    assert plain(text).splitlines()[3] == "1. Локомотив <Нск> — Кузбасс"


def test_recheck_message_shows_odds_change_lineup_and_news() -> None:
    hockey = {**LEG, "matchId": "m2", "sport": "hockey", "participantA": "Металлург", "participantB": "СКА",
              "outcomeText": "Фора СКА (+2.5)", "odds": 1.40}
    old = {"totalOdds": 2.17, "legs": [LEG, hockey]}
    new = {"totalOdds": 2.12, "bookmaker": "Winline.ru", "status": "preliminary",
           "legs": [{**LEG, "odds": 1.52, "status": "confirmed", "recheckedAt": "x"},
                    {**hockey, "status": "preliminary", "recheckedAt": "x"}]}
    text = messages.rechecked(REPORT, old, new, "Asia/Almaty", {"m2": ["Против: вратарь травмирован.", "За: у хозяев нет капитана."]},
                              ["Экспресс переведён в Winline: общий кэф выше."])
    assert text.splitlines()[0] == "🔄 <b>Экспресс №1 — проверка перед матчами</b>"
    assert "Общий кэф <b>2.17 → 2.12</b> — Winline" in text
    assert "кэф <b>1.55 → 1.52</b>" in text and "✅ Официальный состав вышел." in text
    assert "⏳ Официальный состав ещё не объявлен." in text and "⚠️ Против: вратарь травмирован." in text and "➕ За: у хозяев нет капитана." in text
    assert "ℹ️ Экспресс переведён в Winline" in text


def test_results_messages() -> None:
    assert messages.leg_result(REPORT, LEG, "won", "3:1").splitlines()[0] == "✅ <b>Прошло</b> — Локомотив &lt;Нск&gt; — Кузбасс <b>3:1</b>"
    text = messages.express_result(REPORT, {"totalOdds": 3.07, "bookmaker": "1xBet.kz"}, "lost",
                                   [(LEG, "won", "3:1"), ({**LEG, "participantA": "А"}, "lost", "0:2")])
    assert text.splitlines()[0] == "❌ <b>Экспресс №1 не прошёл</b>" and "❌ А — Кузбасс <b>0:2</b>" in text


def test_news_lines_keep_only_people_news_without_sites() -> None:
    from app.services.lifecycle import news_lines

    f = {"stale": False, "impact": "for", "kind": "lineup", "player": None,
         "statement": "Официальный матч-центр опубликовал составы команд (протокол на vl-01.volley.ru)."}
    g = {"stale": False, "impact": "against", "kind": "injury", "player": "Бардаков", "statement": "Бардаков травмирован и не сыграет."}
    old = {**g, "player": "Старый", "statement": "Давно известно."}
    assert news_lines([f, g, old], {"Давно известно."}) == ["Против: Бардаков травмирован и не сыграет."]
