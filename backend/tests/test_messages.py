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


def test_recheck_message_shows_summary_odds_change_lineup_and_news() -> None:
    hockey = {**LEG, "matchId": "m2", "sport": "hockey", "participantA": "Металлург", "participantB": "СКА",
              "outcomeText": "Фора СКА (+2.5)", "odds": 1.40}
    third = {**LEG, "matchId": "m3", "participantA": "А", "participantB": "Б", "odds": 1.60}
    old = {"totalOdds": 2.17, "legs": [LEG, hockey, third]}
    new = {"totalOdds": 2.12, "bookmaker": "Winline.ru", "status": "preliminary",
           "legs": [{**LEG, "odds": 1.52, "status": "confirmed", "recheckedAt": "x"},
                    {**hockey, "status": "preliminary", "recheckedAt": "x"},
                    {**third, "status": "preliminary", "recheckedAt": "x"}]}
    text = messages.rechecked(REPORT, old, new, "Asia/Almaty",
                              {"m2": ["Против ставки: СКА: Иванов (основной вратарь) — не сыграет (травма).",
                                      "В пользу ставки: Металлург: Петров — не сыграет.",
                                      "Важно: серьёзные новости против ставки — решите, оставлять ли это событие."]},
                              ["Экспресс переведён в Winline: общий кэф выше."])
    lines = text.splitlines()
    assert lines[0] == "🔄 <b>Экспресс №1 — проверка перед матчами</b>"
    assert lines[1] == ("Итог: изменился кэф со сборки — событие 1; новости против ставки — событие 2; "
                        "новости в пользу ставки — событие 2.")
    assert lines[2].startswith("❗ <b>Серьёзные новости против ставки — событие 2.</b>")
    assert "Общий кэф <b>2.17 → 2.12</b> — Winline (снизился)" in text
    assert "кэф <b>1.55 → 1.52</b> (снизился)" in text and "✅ Вышел официальный состав." in text
    assert "➖ Против ставки: СКА: Иванов (основной вратарь) — не сыграет (травма)." in text
    assert "➕ В пользу ставки: Металлург: Петров — не сыграет." in text
    assert "ещё не объявлен" not in text
    assert lines[lines.index("<b>3. А — Б</b>") + 3] == "✅ Без изменений."
    assert "ℹ️ Экспресс переведён в Winline" in text
    calm = messages.rechecked(REPORT, {"totalOdds": 1.55, "legs": [LEG]},
                              {"totalOdds": 1.55, "status": "preliminary", "legs": [{**LEG, "recheckedAt": "x"}]},
                              "Asia/Almaty", {}, [])
    assert calm.splitlines()[1] == "Итог: ничего важного не изменилось, экспресс в силе."


def test_results_messages() -> None:
    assert messages.leg_result(REPORT, LEG, "won", "3:1").splitlines()[0] == "✅ <b>Прошло</b> — Локомотив &lt;Нск&gt; — Кузбасс <b>3:1</b>"
    text = messages.express_result(REPORT, {"totalOdds": 3.07, "bookmaker": "1xBet.kz"}, "lost",
                                   [(LEG, "won", "3:1"), ({**LEG, "participantA": "А"}, "lost", "0:2")])
    assert text.splitlines()[0] == "❌ <b>Экспресс №1 не прошёл</b>" and "❌ А — Кузбасс <b>0:2</b>" in text


def test_news_lines_keep_only_people_news_without_sites() -> None:
    from app.services.lifecycle import news_lines

    f = {"stale": False, "impact": "for", "kind": "lineup", "player": None, "team": "home",
         "statement": "Официальный матч-центр опубликовал составы команд (протокол на vl-01.volley.ru)."}
    g = {"stale": False, "impact": "against", "kind": "injury", "player": "Бардаков", "team": "away", "status": "out",
         "playerRole": "основной защитник", "statement": "Бардаков травмирован и не сыграет."}
    h = {"stale": False, "impact": "for", "kind": "coach", "player": None, "team": "home",
         "statement": "Тренер подтвердил ротацию перед кубковым матчем."}
    old = {**g, "player": "Старый", "statement": "Давно известно."}
    assert news_lines([f, g, h, old], {"Давно известно."}, {"home": "Металлург", "away": "СКА"}) == [
        "Против ставки: СКА: Бардаков (основной защитник) — не сыграет (травма).",
        "В пользу ставки: Металлург: Тренер подтвердил ротацию перед кубковым матчем."]


def test_orient_fixes_ai_sides_for_player_news() -> None:
    """ИИ пометил потерю соперника «против» — правило ставит «за»; возвращение игрока соперника — «против»."""
    from app.services.pick_check import orient

    fs = [{"team": "away", "player": "Питерс", "status": "out", "kind": "injury", "impact": "against"},
          {"team": "away", "player": "Болмаро", "status": "available", "kind": "lineup", "impact": "for"},
          {"team": "home", "player": "Свой", "status": "doubtful", "kind": "injury", "impact": "for"},
          {"team": "both", "player": None, "status": "n/a", "kind": "context", "impact": "neutral"}]
    assert orient(fs, "win", "home") == 3
    assert [f["impact"] for f in fs] == ["for", "against", "against", "neutral"]
    assert fs[0]["impact_ai"] == "against"
    total = [{"team": "away", "player": "Х", "status": "out", "kind": "injury", "impact": "for"}]
    assert orient(total, "total", "under") == 0 and total[0]["impact"] == "for"  # тотал — оценка ИИ
