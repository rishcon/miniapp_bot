"""«Почему этот исход»: пункты обоснования с числами и отметкой «за / против»."""

from __future__ import annotations

from app.ai.explainer import build_facts
from app.services import rationale


def rec(outcomes: str, scores: list[str]) -> list[dict]:
    return [{"outcome": o, "score": s, "opponent": "X", "date": "2026-11-0" + str(i)} for i, (o, s) in
            enumerate(zip(outcomes, scores), start=1)]


def leg(market: str, side: str, line: str | None = None, **kw) -> dict:
    base = {"matchId": "m1", "sport": "football", "participantA": "Арсенал", "participantB": "Челси",
            "outcomeText": "Победа Арсенал", "odds": 1.8,
            "selection": {"market": market, "side": side, "line": line, "period": "regular_time"},
            "market": {"bookmakers": 3, "probabilityPct": 55.4, "minPct": 54.0, "maxPct": 57.0},
            "oddsCompare": [{"bookmaker": "1xBet.kz", "odds": 1.8}, {"bookmaker": "Winline.ru", "odds": 1.75}]}
    base.update(kw)
    return base


CARD = {
    "recentA": rec("WWWLW", ["3:1", "2:0", "4:2", "0:1", "2:1"]),
    "recentB": rec("LWLLD", ["0:2", "1:0", "1:3", "0:1", "1:1"]),
    "standingsPositions": [{"side": "home", "position": 2}, {"side": "away", "position": 9}],
    "headToHead": [{"homeTeam": "Арсенал", "awayTeam": "Челси", "winner": "home"},
                   {"homeTeam": "Челси", "awayTeam": "Арсенал", "winner": "away"},
                   {"homeTeam": "Челси", "awayTeam": "Арсенал", "winner": "home"}],
    "oddsHistory": {"openingOdds": 1.95, "currentOdds": 1.80, "timeline": [{"outcomeLabel": "Победа Арсенал"}]},
}


def by_kind(points: list[dict]) -> dict[str, dict]:
    return {p["kind"]: p for p in points}


def test_win_rationale_counts_form_table_h2h_and_movement() -> None:
    p = by_kind(rationale.build(CARD, leg("win", "home")))
    assert p["market"]["stance"] == "for" and "55.4%" in p["market"]["text"] and "Winline 1.75" in p["market"]["text"]
    assert p["form"]["text"] == "Форма: Арсенал — 4 победы в 5 последних матчах, Челси — 1 из 5." and p["form"]["stance"] == "for"
    assert p["table"]["stance"] == "for" and "2-е место" in p["table"]["text"]
    assert p["h2h"]["text"] == "Очные встречи: Арсенал выиграл 2 из 3 последних." and p["h2h"]["stance"] == "for"
    assert p["movement"]["stance"] == "for" and "с 1.95 до 1.80" in p["movement"]["text"]
    # за гостей те же факты — доводы против
    q = by_kind(rationale.build(CARD, leg("win", "away", outcomeText="Победа Челси")))
    assert q["form"]["stance"] == "against" and q["table"]["stance"] == "against" and q["h2h"]["stance"] == "against"
    assert "movement" not in q  # движение относится к другому исходу


def test_total_and_handicap_compare_recent_scoring_with_line() -> None:
    over = by_kind(rationale.build(CARD, leg("total", "over", "2.5", outcomeText="Тотал больше (2.5)")))
    # Арсенал: в среднем (4+2+6+1+3)/5 = 3.2 гола на двоих, Челси: (2+1+4+1+2)/5 = 2.0 → среднее 2.6 — около линии
    assert "3.2" in over["scoring"]["text"] and "2.0" in over["scoring"]["text"] and over["scoring"]["stance"] == "neutral"
    assert over["form"]["stance"] == "neutral"  # форма не довод для тотала
    hc = by_kind(rationale.build(CARD, leg("handicap", "home", "-1.5", outcomeText="Фора Арсенал (-1.5)")))
    # разница: Арсенал (2+2+2−1+1)/5 = +1.2, Челси −0.8 → ожидаемая +1.0 у Арсенала, с форой −1.5 → −0.5: против
    assert "+1.2" in hc["margin"]["text"] and "-0.8" in hc["margin"]["text"] and hc["margin"]["stance"] == "against"
    plus = by_kind(rationale.build(CARD, leg("handicap", "away", "2.5", outcomeText="Фора Челси (+2.5)")))
    assert plus["margin"]["stance"] == "for"  # −1.0 + 2.5 > 0


def test_news_and_no_invented_points() -> None:
    news = {"findings": [{"impact": "against", "statement": "Сака пропустит матч.", "sourceName": "BBC", "url": "https://x/1"},
                         {"impact": "for", "statement": "Палмер травмирован.", "sourceName": "Sky", "url": "https://x/2", "stale": True}]}
    p = rationale.build({}, leg("win", "home", precheck=news))
    kinds = [x["kind"] for x in p]
    assert kinds == ["market", "news"]  # нет формы/таблицы — нет пунктов; устаревшая новость не берётся
    assert p[1]["stance"] == "against" and p[1]["url"] == "https://x/1"
    assert rationale.build({}, {"selection": {}}) == []  # совсем без данных — ничего не выдумывается


def test_rationale_points_become_ai_facts() -> None:
    lg = leg("win", "home", status="preliminary", startTimeIso="2026-12-05T18:00:00Z", tournament="АПЛ",
             gamePeriod="Основное время", oddsQuote={"bookmaker": "1xBet.kz", "fetchedAt": "2026-12-05T08:00:00Z"})
    lg["rationale"] = rationale.build(CARD, lg)
    facts = build_facts({"totalOdds": 3.1, "status": "preliminary", "legs": [lg], "limitations": []})["facts"]
    why = [f["text"] for f in facts if ".why" in f["id"]]
    assert why[1].startswith("[за] Форма: Арсенал — 4 победы")


def test_news_with_player_role_and_match_context() -> None:
    news = {"findings": [
        {"kind": "injury", "impact": "for", "team": "away", "player": "Петров", "playerRole": "основной вратарь",
         "statement": "Петров не сыграет из-за травмы.", "url": "https://x/1"},
        {"kind": "context", "impact": "neutral", "statement": "Это городское дерби.", "url": "https://x/2"},
        {"kind": "context", "impact": "for", "statement": "Гости сменили тренера, команда в кризисе.", "url": "https://x/3"},
    ]}
    p = rationale.build({}, leg("win", "home", precheck=news))
    texts = {x["kind"]: [y["text"] for y in p if y["kind"] == x["kind"]] for x in p}
    assert texts["news"] == ["Новости: Челси (соперник): Петров (основной вратарь) — не сыграет (травма)."]
    assert texts["context"] == ["Контекст: Это городское дерби.", "Контекст: Гости сменили тренера, команда в кризисе."]
    assert [x["stance"] for x in p if x["kind"] == "context"] == ["neutral", "for"]


def test_context_findings_never_veto_and_are_not_stale_by_kind() -> None:
    from datetime import datetime, timezone

    from app.services.pick_check import decide, is_stale

    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    ctx = {"team": "home", "kind": "context", "impact": "against", "severity": "high", "certainty": "confirmed",
           "statement": "Хозяева уже обеспечили первое место и могут дать отдых основным.", "published": "2026-12-02"}
    assert decide([ctx, dict(ctx)], [], now)[0] == "keep"
    assert is_stale(ctx, now) is False
    assert is_stale({**ctx, "published": "2026-11-20"}, now) is True


def test_squad_value_point() -> None:
    """Стоимость стартовых составов: «за», если у нашей стороны в 1,5 раза дороже; для тотала — нейтрально."""
    card = {"participantA": "Тоттенхэм", "participantB": "Фулхэм",
            "lineups": {"squad": {"home": {"value": 420_000_000, "age": 26.4, "height": 184, "predicted": True},
                                  "away": {"value": 180_500_000, "age": 28.9, "height": 182, "predicted": False}}}}
    leg = {"participantA": "Тоттенхэм", "participantB": "Фулхэм", "sport": "football",
           "selection": {"market": "win", "side": "home", "line": None}}
    p = {x["kind"]: x for x in rationale.build(card, leg)}["squad"]
    assert p["text"] == ("Состав (вероятные составы): стоимость стартового состава Тоттенхэм — €420 млн, "
                         "Фулхэм — €180 млн; средний возраст 26,4 и 28,9 года.")
    assert p["stance"] == "for"
    leg["selection"] = {"market": "win", "side": "away", "line": None}
    assert {x["kind"]: x for x in rationale.build(card, leg)}["squad"]["stance"] == "against"
    leg["selection"] = {"market": "total", "side": "over", "line": 2.5}
    assert {x["kind"]: x for x in rationale.build(card, leg)}["squad"]["stance"] == "neutral"
    assert rationale.money(770_000) == "€770 тыс."


def test_player_news_stance_by_rule_for_totals_and_wins() -> None:
    """Жалоба заказчика: игрок вернулся в свою команду — а в экспрессе «против»; у тоталов «за/против» без смысла.
    «За/против» об игроках ставит правило, строка показывает команду, её роль в ставке и что это значит для счёта."""
    from app.services.pick_check import orient, player_line

    names = {"home": "Каролина", "away": "Айлендерс"}
    back = {"kind": "lineup", "team": "home", "player": "Свечников", "player_role": "нападающий",
            "status": "available", "impact": "against"}
    assert orient([back], "win", "home", "hockey") == 1 and back["impact"] == "for" and back["impact_ai"] == "against"
    assert player_line(back, names, "win", "home", "hockey") == \
        "Каролина (команда ставки): Свечников (нападающий) — вернулся, может сыграть"

    def fact(team: str, role: str | None, status: str = "out") -> dict:
        return {"kind": "injury", "team": team, "player": "Игрок", "player_role": role, "status": status, "impact": "for"}

    # тотал: нападающий выбыл — меньше голов (против «больше»), вратарь выбыл — больше голов (за «больше»)
    att, gk, unknown = fact("home", "лучший бомбардир"), fact("away", "основной вратарь"), fact("home", None)
    orient([att, gk, unknown], "total", "over", "football")
    assert (att["impact"], gk["impact"], unknown["impact"]) == ("against", "for", "neutral")
    assert player_line(att, names, "total", "over", "football").endswith("→ меньше голов")
    # «обе забьют — да»: атака одной из команд слабее — против
    att2 = fact("away", "нападающий")
    orient([att2], "btts", "yes", "football")
    assert att2["impact"] == "against"
    # индивидуальный тотал хозяев «меньше»: их нападающий выбыл — за; вратарь гостей выбыл — против;
    # нападающий гостей на голы хозяев не влияет
    own, opp_gk, opp_att = fact("home", "форвард"), fact("away", "вратарь"), fact("away", "нападающий")
    orient([own, opp_gk, opp_att], "individual_total", "home_under", "football")
    assert (own["impact"], opp_gk["impact"], opp_att["impact"]) == ("for", "against", "neutral")
    # «полузащитник» — не защитник: атакующий — меньше голов, опорный — роль не ясна
    am, dm = fact("home", "атакующий полузащитник"), fact("home", "опорный полузащитник")
    orient([am, dm], "total", "over", "football")
    assert (am["impact"], dm["impact"]) == ("against", "neutral")
    # баскетбол: любой выбывший игрок — меньше очков его команды
    guard = fact("home", "разыгрывающий защитник")
    orient([guard], "total", "under", "basketball")
    assert guard["impact"] == "for"
