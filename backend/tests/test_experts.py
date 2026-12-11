"""Мнения экспертов: перевод ставок, разбор сайтов, сбор, привязка, расчёт, сводка и доводы."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.db import SessionLocal
from app.models import ExpertTip, Match
from app.providers import experts as X
from app.services import experts as svc
from app.services.rationale import build
from tests.test_flashscore_odds import COMP, settings

NOW = datetime(2026, 12, 8, 7, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("raw,sport,expected", [
    ("П1", "football", ("win", "regular_time", "home", None)),
    ("П2 с ОТ", "hockey", ("win", "match", "away", None)),
    ("Победа 1", "football", ("win", "regular_time", "home", None)),
    ("Х", "football", ("win", "regular_time", "draw", None)),
    ("Результат матча Ничья", "football", ("win", "regular_time", "draw", None)),
    ("Х2", "football", ("double", "regular_time", "draw_away", None)),
    ("ТМ (3,5)", "football", ("total", "regular_time", "under", "3.5")),
    ("ТБ 7,5", "hockey", ("total", "regular_time", "over", "7.5")),
    ("Тотал (2.5) Б", "football", ("total", "regular_time", "over", "2.5")),
    ("Тотал голов Больше 2.5", "football", ("total", "regular_time", "over", "2.5")),
    ("Тотал больше 171,5", "basketball", ("total", "match", "over", "171.5")),
    ("Тотал матча по партиям Больше 3.5", "volleyball", ("total", "match", "over", "3.5")),
    ("Тотал по геймам меньше (21.5)", "tennis", ("total", "match_games", "under", "21.5")),
    ("ФОРА1 по геймам (-1.5)", "tennis", ("handicap", "match_games", "home", "-1.5")),
    ("ИТБ2 (1.5)", "football", ("individual_total", "regular_time", "away_over", "1.5")),
    ("ИТ2М 3", "hockey", ("individual_total", "regular_time", "away_under", "3")),
    ("Индивидуальный тотал 1 Больше (2)", "football", ("individual_total", "regular_time", "home_over", "2")),
    ("Тотал голов (Гости) Меньше 1.5", "football", ("individual_total", "regular_time", "away_under", "1.5")),
    ("Ф1 (-1,5)", "football", ("handicap", "regular_time", "home", "-1.5")),
    ("ФОРА2 (+2.5)", "football", ("handicap", "regular_time", "away", "2.5")),
    ("Обе забьют — да", "football", ("btts", "regular_time", "yes", None)),
    ("ОЗ — нет", "football", ("btts", "regular_time", "no", None)),
    ("Результат матча Гости Сити (победа)", "football", ("win", "regular_time", "away", None)),
    ("Победа с учетом форы Хозяевов (0)", "football", ("handicap", "regular_time", "home", "0")),
    ("Хозяевов (победа) или ничья", "football", ("double", "regular_time", "home_draw", None)),
    ("Победа Гостей Сити с форой (−2,5)", "football", ("handicap", "regular_time", "away", "-2.5")),
])
def test_parse_pick(raw: str, sport: str, expected: tuple) -> None:
    sel = X.parse_pick(raw, "Хозяевов", "Гости Сити", sport)
    assert sel is not None, raw
    assert (sel["market"], sel["period"], sel["side"], sel["line"]) == expected


@pytest.mark.parametrize("raw", ["Тотал (9.5) М (угловые)", "Точный счёт 2:2", "П1 и обе забьют", "Тотал 1-го тайма (1.5) Б",
                                 "ОЗ + ТБ 2,5 — да", "Тотал голов, 1-й период Меньше 1.5", "3 раунд начнётся",
                                 "Разница в счете Хозяевов (победа) в 10-13 очков", ""])
def test_parse_pick_rejects_unsupported(raw: str) -> None:
    assert X.parse_pick(raw, "Хозяевов", "Гости Сити", "football") is None


def test_stavka_codes() -> None:
    assert X.stavka_selection("one_x_two", "w2", "football")["side"] == "away"
    assert X.stavka_selection("one_two", "w1", "hockey")["period"] == "match"
    assert X.stavka_selection("handicap2", "-12_5", "basketball")["line"] == "-12.5"
    assert X.stavka_selection("total_t1_over", "1_5", "football")["side"] == "home_over"
    assert X.stavka_selection("corners_total_over", "9_5", "football") is None
    assert X.stavka_selection("w1_total_over_yes", "2_5", "football") is None


def test_dates_without_year() -> None:
    assert X.ru_date("12 декабря, 03:00 (+05)", X.MSK, NOW) == datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc)
    assert X.ru_date("08 дек 20:45", X.MSK, NOW) == datetime(2026, 12, 8, 17, 45, tzinfo=timezone.utc)
    assert X.ru_date("2 января, 18:00", X.ALMATY, NOW).year == 2027
    assert X.ru_date("Завершен", X.MSK, NOW) is None


# --- синтетические фрагменты страниц (по образцу HAR 08.12.2026) -----------------------------------------------


def br_json(start: datetime) -> dict:
    return {"data": [
        {"id": 1, "title": "Хозяевов — Гости Сити: прогноз и ставка Ивана Петрова", "event_title": "Хозяевов - Гости",
         "event_date": int(start.timestamp()), "events_count": 1, "bet": "П1", "bet_description": "",
         "published_at": int(NOW.timestamp()), "canonical": "https://bookmaker-ratings.ru/tips/x/",
         "tournament_title": "Лига", "sport_types": [{"api_name": "Футбол"}],
         "content": [{"type": "p", "child_nodes": [{"type": "text", "text": "Хозяева дома не проигрывают пять матчей подряд, "
                                                                                 "а у гостей травмирован основной вратарь. Беру победу хозяев."}]}],
         "author": {"first_name": "Иван", "last_name": "Петров", "forecaster_role": "expert",
                    "short_stats": {"wins": 30, "losses": 20, "returns": 2}}},
        {"id": 2, "title": "Экспресс дня", "events_count": 3, "bet": "Экспресс", "event_date": int(start.timestamp())},
    ], "pagination": {"page": 1, "limit": 50, "total": 2}}


def stavka_json(start: datetime) -> dict:
    return {"meta": {"total": 1}, "data": [
        {"id": "s_9", "slug": "x-tips", "type": "total_over", "outcome": "2_5", "rate": 1.9, "comment": "Обе атакуют",
         "predictorType": "expert", "createdAt": NOW.isoformat(), "predictor": {"username": "Пётр"},
         "match": {"sportSlug": "soccer", "matchDate": start.isoformat(), "league": {"name": "Лига"},
                   "teams": {"home": {"name": "Хозяевов"}, "away": {"name": "Гости Сити"}}}}]}


def legalbet_html(start_text: str) -> str:
    bet = ('<div class="exp-forecast__bet-container"><div class="exp-forecast__bet-title">Прогноз</div>'
           '<div class="exp-forecast__bet-text">{pick}</div><div class="exp-forecast__coefs-num">{odds}</div></div>')
    return ('<div class="exp-forecast exp-forecast--no-accordion"><a href="/expert/1/" class="exp-forecast__header-expert-box">'
            '<div class="icon-user-role expert">э</div><span class="exp-forecast__header-title">Анна Смирнова</span>'
            '<span class="c-green"><span class="c-green icon icon-plus exp-forecast__header-values-symbol"></span> 26</span>/'
            '<span class="c-grey"><span class="c-grey icon icon-equals exp-forecast__header-values-symbol"></span>2</span>/'
            '<span class="c-red"><span class="c-red icon icon-minus exp-forecast__header-values-symbol"></span> 28</span>/'
            '<span class="exp-forecast__values-increase"><span class="exp-forecast__values-increase-roi">ROI </span> '
            '<span class="c-red">-11.3%</span></span></a>'
            '<div class="exp-forecast__header-icon"><div class="icon icon-football"></div></div>'
            '<div class="exp-forecast__descr"><div class="round-logo-teams"><div class="round-logo-teams__text">'
            '<div class="round-logo-teams__teams ">Прогноз на матч Хозяевов — Гости Сити</div>'
            f'<div class="round-logo-teams__time">{start_text}</div></div></div>'
            '<a class="exp-forecast__descr-text-wrapper " href="/tips/prognoz-1/"><div class="exp-forecast__descr-text">'
            'Гости проиграли четыре выезда подряд... <span class="exp-forecast__descr-text-btn">Читать прогноз</span></div></a></div>'
            + bet.format(pick="ИТБ1(1,5)", odds="2.05") + bet.format(pick="Победа Хозяевов", odds="1.60")
            + '<div class="exp-forecast__tip-time"><span>Футбол</span><span>7 декабря, 16:06</span></div></div>')


def prognozist_html(start: datetime) -> str:
    return ('<article><div class="forecasts-list__item prognoz_item " data-sport="football">'
            '<div class="forecast-item__author-name"> Yura</div><span>ROI: <span class="negative-result">-22.91%</span></span>'
            '<span>Рейтинг: <span class="negative-result">-5.63</span></span>'
            f'<div id="news-id-77"><time datetime="{start.astimezone(X.MSK).isoformat()}" class="match_start">x</time>'
            '<a class="tip-match-link" href="/mc/football/x">Хозяевов - Гости Сити<span class="chev"></span></a>'
            '<div class="forecast-item__box-text">Тотал голов Меньше 2.5</div>'
            '<span class="forecast-item__box-rate">1.95</span>'
            '<div class="forecast-item__text">Обе команды забивают мало.</div></div>'
            f'<time class="date" datetime="{NOW.isoformat()}">Сегодня</time>'
            '<a class="js-block-close" href="/mc/football/x#prognoz-abc" style="display:block;"><i class="fa fa-link"></i></a>'
            '</div></article>')


def vprognoze_json(start: datetime) -> dict:
    msk = start.astimezone(X.MSK)
    months = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    html = ('<div class="v3-forecast-card v3-js-text-toggle">'
            '<a href="https://vprognoze.kz/forecast/football/x/555-a-b.html" class="v3-forecast-card-a"></a>'
            '<div class="v3-forecast-author-name-date"><div class="v3-forecast-author-name">Alex_KT</div>'
            f'<time class="v3-forecast-author-date" datetime="{NOW.isoformat()}"><span>1 ч</span></time></div>'
            '<div class="v3-forecast-author-bank__profit v3-forecast-author-bank__is-down">(-28%)</div>'
            f'<div class="v3-forecast-card-date"><span>{msk.day:02d} {months[msk.month - 1]}</span><span>{msk:%H:%M}</span></div>'
            '<div class="v3-forecast-card-commands" data-tooltip="Футбол. Лига"><span>Хозяевов - Гости Сити</span></div>'
            '<div class="v3-forecast-card-bets__item v3-forecast-card-bets__item_is-default">2.26</div>'
            '<div class="v3-forecast-card-bets__item"><span>П2</span></div>'
            '<div class="v3-forecast-card-bets__item v3-forecast-card-bets__item_is-default">5.0%</div>'
            '<div class="v3-forecast-card-description__text v3-content-typography"><p>Гости в форме.</p></div></div>')
    return {"data": html}


def test_site_parsers() -> None:
    start = NOW + timedelta(hours=10)
    br = X.parse_bookmaker_ratings(br_json(start))
    assert len(br) == 1 and br[0].home == "Хозяевов" and br[0].away == "Гости Сити" and br[0].author == "Иван Петров"
    assert br[0].author_stats == {"wins": 30, "losses": 20, "returns": 2} and "вратарь" in br[0].text
    st = X.parse_stavka(stavka_json(start))
    assert st[0].selection["market"] == "total" and float(st[0].odds) == 1.9 and st[0].sport == "football"
    lb = X.parse_legalbet(legalbet_html("8 декабря, 22:00 (+05)"), NOW)
    assert [t.pick_raw for t in lb] == ["ИТБ1(1,5)", "Победа Хозяевов"] and lb[0].home == "Хозяевов"
    assert lb[0].start == datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)
    assert lb[0].author_stats == {"wins": 26, "returns": 2, "losses": 28, "roi": -11.3} and lb[0].author_role == "expert"
    assert lb[0].url == "https://legalbet.kz/tips/prognoz-1/" and lb[0].external_id != lb[1].external_id
    pg = X.parse_prognozist(prognozist_html(start))
    assert pg[0].start == start and pg[0].author == "Yura" and pg[0].author_stats["roi"] == -22.91
    assert pg[0].url.endswith("#prognoz-abc") and pg[0].external_id == "77"
    vp = X.parse_vprognoze(vprognoze_json(start), NOW)
    assert vp[0].author == "Alex_KT" and vp[0].pick_raw == "П2" and float(vp[0].odds) == 2.26
    assert vp[0].start == start.replace(second=0) and vp[0].author_stats == {"monthProfitPct": -28.0}


def _transport(start: datetime) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "bookmaker-ratings.ru":
            return httpx.Response(200, json=br_json(start))
        if host == "stavka.tv":
            return httpx.Response(200, json=stavka_json(start))
        if host == "legalbet.kz" and path == "/tips/":
            return httpx.Response(200, text=legalbet_html(f"{(start + timedelta(hours=5)):%d} декабря, {(start + timedelta(hours=5)):%H:%M} (+05)"))
        if host == "legalbet.kz":
            return httpx.Response(200, json={"html": "", "done": True})
        if host == "prognozist.ru" and path == "/today/":
            return httpx.Response(200, text=prognozist_html(start))
        if host == "prognozist.ru":
            return httpx.Response(200, json={"content": "", "hide_show_btn": True})
        if host == "vprognoze.kz":
            return httpx.Response(403, text="forbidden")  # сайт закрыл доступ — остальные работают
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_collect_link_card_points_and_settle() -> None:
    start = (datetime.now(timezone.utc) + timedelta(hours=10)).replace(second=0, microsecond=0)
    s = settings(experts_enabled=True, experts_pages="bookmaker-ratings:1,stavka:1,legalbet:2,prognozist:2,vprognoze:1")
    with SessionLocal() as db:
        db.add(Match(id="exp-m1", sport="football", competition_id=COMP, date=start.date().isoformat(), start_time=start,
                     status="upcoming", is_demo=False,
                     payload={"id": "exp-m1", "participantA": "Хозяевов", "participantB": "Гости Сити", "periodScores": []}))
        db.commit()
        client = X.ExpertsClient(interval_sec=0, max_requests=20, transport=_transport(start))
        run = svc.collect(db, s, client=client)
        sites = run.details["sites"]
        assert sites["vprognoze"].get("error") and "error" not in sites["bookmaker-ratings"]
        assert run.details["linked"] == 5 and run.status == "ok"
        tips = db.query(ExpertTip).filter(ExpertTip.match_id == "exp-m1").all()
        assert len(tips) == 5
        card = db.get(Match, "exp-m1").payload
        block = card["experts"]
        assert block["count"] == 5 and block["sites"] == 4
        groups = {g["key"]: g["count"] for g in block["groups"]}
        # П1; ИТБ1(1,5) и победа хозяев одного автора legalbet — один голос; ТБ 2.5; ТМ 2.5
        assert groups == {"home": 2, "over": 1, "under": 1}
        assert block["tips"][0]["author"] == "Иван Петров"  # эксперт с текстом — первым
        # доводы для события «Победа Хозяевов»
        leg = {"participantA": "Хозяевов", "participantB": "Гости Сити", "sport": "football",
               "selection": {"market": "win", "period": "regular_time", "side": "home", "line": None}}
        pts = [p for p in build(card, leg) if p["kind"] in ("experts", "expert")]
        assert pts[0]["stance"] == "for" and "2 из 2" in pts[0]["text"]
        assert any(p["kind"] == "expert" and "вратарь" in p["text"] for p in pts)
        # повторный сбор — без дублей
        svc.collect(db, s, client=X.ExpertsClient(interval_sec=0, max_requests=20, transport=_transport(start)))
        assert db.query(ExpertTip).filter(ExpertTip.match_id == "exp-m1").count() == 5
        # матч сыгран 2:0
        m = db.get(Match, "exp-m1")
        m.status = "finished"
        m.payload = {**m.payload, "score": "2:0", "periodScores": [{"label": "Основное время", "home": 2, "away": 0}]}
        db.commit()
        assert svc.settle(db) == 5
        res = {t.pick_raw: t.result for t in db.query(ExpertTip).filter(ExpertTip.match_id == "exp-m1")}
        assert res == {"П1": "won", "total_over:2_5": "lost", "ИТБ1(1,5)": "won", "Победа Хозяевов": "won",
                       "Тотал голов Меньше 2.5": "won"}
        st = svc.stats(db, start - timedelta(days=1), min_tips=1)
        assert st["total"]["won"] == 4 and st["total"]["lost"] == 1


def test_tip_result_double_and_btts() -> None:
    m = Match(id="x", sport="football", status="finished", payload={"score": "1:1", "periodScores": [
        {"label": "Основное время", "home": 1, "away": 1}]})
    sel = lambda market, side: {"market": market, "period": "regular_time", "side": side, "line": None}  # noqa: E731
    assert svc.tip_result(m, sel("double", "home_draw")) == "won"
    assert svc.tip_result(m, sel("double", "home_away")) == "lost"
    assert svc.tip_result(m, sel("btts", "yes")) == "won"
    assert svc.tip_result(m, None) == "void"



def test_betmatchpoint_parsers():
    """BetMatchPoint: value-ставка важнее фаворита; без value — фаворит только >50%; ключ берётся из config.js."""
    from app.providers.experts import bmp_config, parse_bmp_events, parse_bmp_football

    assert bmp_config('const S={url:"https://abc123.supabase.co",key:"sb_publishable_XyZ-1"}') == \
        ("https://abc123.supabase.co", "sb_publishable_XyZ-1")
    assert bmp_config("nothing") is None
    matches = [{"id": 1, "kickoff": "2026-12-09T20:00:00+00:00", "status": "scheduled", "league": {"name": "Serie A"},
                "home": {"name": "Roma"}, "away": {"name": "Sporting"}},
               {"id": 2, "kickoff": "2026-12-09T20:00:00+00:00", "status": "scheduled", "league": {"name": "Serie A"},
                "home": {"name": "Lazio"}, "away": {"name": "Milan"}}]
    preds = [{"match_id": 1, "market_key": "1X2:1", "probability": 0.62, "best_price": 1.6, "is_value": False},
             {"match_id": 1, "market_key": "OU_2.5:under", "probability": 0.48, "best_price": 2.2, "edge": 0.05, "is_value": True},
             {"match_id": 2, "market_key": "1X2:1", "probability": 0.41, "best_price": 2.4, "is_value": False}]
    tips = parse_bmp_football(matches, preds, [{"match_id": 1, "note": "x", "note_i18n": '{"ru": "Дибала не сыграет."}'}])
    assert len(tips) == 1 and tips[0].selection == {"market": "total", "period": "regular_time", "side": "under", "line": "2.5"}
    assert "Дибала" in tips[0].text and tips[0].pick_raw == "Тотал меньше 2.5"
    ev = [{"id": 5, "start_at": "2026-12-09T17:00:00+00:00", "status": "scheduled", "home": "HIFK", "away": "Sport",
           "comp_name": "Liiga", "markets": '{"win": {"h": 0.53, "a": 0.25, "d": 0.22}, "best": {"h": 1.81}}'},
          {"id": 6, "start_at": "2026-12-09T17:00:00+00:00", "status": "scheduled", "home": "A", "away": "B",
           "markets": '{"win": {"h": 0.45, "a": 0.30, "d": 0.25}, "val": {"k": "a", "p": 0.30, "price": 3.6}}'}]
    out = parse_bmp_events(ev, "hockey")
    assert [(t.selection["side"], t.selection["period"]) for t in out] == [("home", "regular_time"), ("away", "regular_time")]
