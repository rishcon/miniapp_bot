"""Flashscore: разбор форматов, импорт HAR, сопоставление и карточка матча.

Все данные синтетические: формат повторяет сохранённые ответы (÷ ¬ ~ и GraphQL), но ID, команды и
значения выдуманы — оригинальные HAR в репозиторий не попадают.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ExternalEntityLink, Match, ProviderMatchLink, SourceDocument, StandingsSnapshot
from app.models.football import FootballMatch, MatchLineup, MatchPlayerStat, MatchTeamStat, OddsOpenLatest
from app.providers.flashscore import h2h, lineups, matches, odds, players, standings, statistics, text_parser
from app.providers.flashscore.graphql_parser import categorize
from app.providers.flashscore.har_importer import classify, read_har
from app.services import entity_matching as em
from app.services import flashscore_sync as fs

KICKOFF = datetime(2031, 3, 1, 15, 0, tzinfo=timezone.utc)
TS = int(KICKOFF.timestamp())
DAY = 86400

# --- синтетические ответы -------------------------------------------------------------------

HEADER = ("ZA÷АНГЛИЯ: Премьер-лига¬ZEE÷tplAAAA1¬ZB÷198¬ZY÷Англия¬ZC÷stgAAAA1¬ZE÷seaAAAA1¬"
          "ZL÷/football/england/premier-league/¬")


def ev(eid: str, start: int, home: tuple[str, str, str], away: tuple[str, str, str], ab: str, ac: str,
       score: tuple[int, int] | None = None, ht: tuple[int, int] | None = None, rnd: str = "Тур 1") -> str:
    s = f"AA÷{eid}¬AD÷{start}¬AB÷{ab}¬AC÷{ac}¬ER÷{rnd}¬PX÷{home[0]}¬AE÷{home[1]}¬WU÷{home[2]}¬JA÷ep{eid[:6]}H¬"
    s += f"PY÷{away[0]}¬AF÷{away[1]}¬WV÷{away[2]}¬JB÷ep{eid[:6]}A¬AK÷1¬"
    if score:
        s += f"AG÷{score[0]}¬AH÷{score[1]}¬"
    if ht:
        s += f"BC÷{ht[0]}¬BD÷{ht[1]}¬"
    return s


NORD = ("teamNOR1", "Норд Юнайтед", "nord-united")
SUD = ("teamSUD1", "Зюйд Сити", "sud-city")
WEST = ("teamWES1", "Вест Таун", "west-town")

RESULTS = "SA÷1¬~" + HEADER + "~" + "~".join([
    ev("matchR01", TS - 7 * DAY, NORD, WEST, "3", "3", (2, 0), (1, 0)),
    ev("matchR02", TS - 6 * DAY, WEST, SUD, "3", "3", (1, 1), (0, 1)),
    ev("matchR03", TS - 14 * DAY, SUD, NORD, "3", "3", (3, 1), (2, 0)),
]) + "~A1÷¬"
FIXTURES = "SA÷1¬~" + HEADER + "~" + "~".join([
    ev("matchCUR", TS, NORD, SUD, "1", "1", rnd="Тур 3"),
    ev("matchF02", TS + 7 * DAY, SUD, WEST, "1", "1", rnd="Тур 4"),
]) + "~A1÷¬"
PAGE = (f"<html><script>cjs.initialFeeds['results'] = {{\n data: `{RESULTS}`,\n}};\n"
        f"cjs.initialFeeds['fixtures'] = {{\n data: `{FIXTURES}`,\n}};</script></html>")

STANDINGS = (
    "PIU÷{\"teamNOR1\":\"nord-united\",\"teamSUD1\":\"sud-city\"}¬~TZ÷Таблица¬TZS÷Итого¬~"
    "HCI÷513¬HCT÷Место¬HCN÷#¬~"
    f"TR÷1¬TU÷q1¬TUC÷004682¬TN÷Зюйд Сити¬TI÷teamSUD1¬TM÷2¬TW÷1¬TDR÷1¬TL÷0¬TG÷4:2¬TP÷4¬TAP÷1.5¬~"
    f"LMS÷?¬LMU÷upcoming¬LME÷matchCUR¬LMH÷teamNOR1¬LMA÷teamSUD1¬LMC÷{TS - TS % DAY}¬LMJ÷Норд Юнайтед¬LMK÷Зюйд Сити¬~"
    f"LMS÷¬LMU÷w¬LME÷matchR03¬LMH÷teamSUD1¬LMA÷teamNOR1¬LMC÷{TS - 14 * DAY}¬LMF÷3¬LMG÷1¬LMJ÷Зюйд Сити¬LMK÷Норд Юнайтед¬~"
    "TR÷2¬TN÷Норд Юнайтед¬TI÷teamNOR1¬TM÷2¬TW÷1¬TDR÷0¬TL÷1¬TG÷3:3¬TP÷3¬~"
    "TR÷3¬TU÷r1¬TN÷Вест Таун¬TI÷teamWES1¬TM÷2¬TW÷0¬TDR÷¬TL÷1¬TG÷1:3¬TP÷1¬~"
    "TV÷q1|Проход дальше - Лига чемпионов|004682¬TV÷r1|Зона вылета|BD0000¬~TQ÷Правило равенства очков.¬~A1÷¬"
)
SUMMARY = (
    "AC÷1-й тайм¬IG÷1¬IH÷0¬~"
    "III÷inc00001¬IA÷1¬IB÷30'¬IE÷3¬INX÷1¬IOX÷0¬IF÷Нордов А.¬IM÷plN00001¬IK÷Гол¬IE÷8¬IF÷Пасов Б.¬IM÷plN00002¬IK÷Голевой пас¬~"
    "III÷inc00002¬IA÷2¬IB÷45+2'¬ID÷2¬IE÷1¬IF÷Зюйдов В.¬IM÷plS00001¬IK÷Желтая карточка¬IJ÷18¬IL÷Грубая игра¬~"
    "AC÷2-й тайм¬IG÷0¬IH÷1¬~"
    "III÷inc00003¬IA÷1¬IB÷60'¬IE÷6¬IF÷Пасов Б.¬IM÷plN00002¬IK÷Замена (выходит)¬IE÷7¬IF÷Запасов Г.¬IM÷plN00003¬IK÷Замена (уходит)¬~"
    "III÷inc00004¬IA÷2¬IB÷70'¬IE÷99¬IF÷Новый Д.¬IM÷plS00002¬IK÷Неизвестное событие¬~"
    "MIT÷REF¬MIV÷Судьин Е.¬MIT÷VEN¬MIV÷Стадион Север¬MIT÷TWN¬MIV÷Нордбург¬MIT÷ATT¬MIV÷40 500¬~A1÷¬"
)
TEAM_STATS = (
    "SE÷Матч¬~SF÷Главное¬~SD÷432¬SG÷Ожидаемые голы (xG)¬SH÷1.40¬SI÷0.70¬~SD÷12¬SG÷Владение мячом¬SH÷55%¬SI÷45%¬~"
    "SF÷Передачи¬~SD÷342¬SG÷Передачи¬SH÷85% (400/470)¬SI÷80% (300/375)¬~SD÷432¬SG÷Ожидаемые голы (xG)¬SH÷1.40¬SI÷0.70¬~"
    "SD÷999¬SG÷Новый показатель¬SH÷¬SI÷3¬~"
    "SE÷1-й тайм¬~SD÷432¬SG÷Ожидаемые голы (xG)¬SH÷0.90¬SI÷0.20¬~SE÷2-й тайм¬~SD÷432¬SG÷Ожидаемые голы (xG)¬SH÷0.50¬SI÷0.50¬~A1÷¬"
)
H2H = (
    "SA÷1¬~KA÷Итого¬~KB÷Последние игры: Норд Юнайтед¬~"
    f"KC÷{TS - 7 * DAY}¬KP÷matchR01¬KF÷Премьер-лига¬UQ÷teamNOR1¬UO÷teamWES1¬KJ÷Норд Юнайтед¬KK÷Вест Таун¬KL÷2:0¬KU÷2¬KT÷0¬WIS÷w¬KS÷home¬~"
    f"KC÷{TS - 30 * DAY}¬KP÷cupMAT01¬KF÷Кубок¬UQ÷teamNOR1¬UO÷teamCUP1¬KJ÷Норд Юнайтед¬KK÷Кубковый¬KL÷2:1¬KU÷2¬KT÷1¬"
    "KM÷(1:1)¬KX÷1¬KY÷1¬RPA÷4¬RPB÷3¬WIS÷wo¬KS÷home¬~"
    "KB÷Очные встречи¬~"
    f"KC÷{TS - 14 * DAY}¬KP÷matchR03¬KF÷Премьер-лига¬UQ÷teamSUD1¬UO÷teamNOR1¬KJ÷Зюйд Сити¬KK÷Норд Юнайтед¬KL÷3:1¬KU÷3¬KT÷1¬WIS÷l¬KS÷away¬~"
    f"KC÷{TS + 30 * DAY}¬KP÷matchFUT¬KF÷Премьер-лига¬UQ÷teamSUD1¬UO÷teamNOR1¬KJ÷Зюйд Сити¬KK÷Норд Юнайтед¬KL÷9:9¬KU÷9¬KT÷9¬KS÷away¬~"
    "KA÷Зюйд Сити - В гостях¬~KB÷Последние игры: Зюйд Сити¬~"
    f"KC÷{TS - 14 * DAY}¬KP÷matchR03¬KF÷Премьер-лига¬UQ÷teamSUD1¬UO÷teamNOR1¬KJ÷Зюйд Сити¬KK÷Норд Юнайтед¬KL÷3:1¬KU÷3¬KT÷1¬WIS÷w¬KS÷home¬~A1÷¬"
)


def _player(pid: str, name: str, number: str, roles: list[str] | None = None) -> dict:
    return {"id": pid, "participantId": pid, "fieldName": name, "listName": name, "number": number, "teamName": "Англия",
            "age": 25, "height": 180, "marketValue": 1000, "averageRating": 7.0, "rating": {"value": "7.1"},
            "participant": {"url": name.lower()}, "playerRoles": [{"title": r} for r in roles or []], "incidents": []}


LINEUPS = {"data": {"findEventById": {"id": "matchCUR", "eventParticipants": [
    {"id": "epmatchCH", "type": {"side": "HOME"}, "name": "Норд Юнайтед", "averageRating": "7.0", "lineup": {
        "players": [_player("plN00001", "Нордов", "9", ["Капитан"]), _player("plN00002", "Пасов", "8"),
                    _player("plN00004", "Вратарёв", "1", ["Вратарь"]), _player("plN00003", "Запасов", "14")],
        "formation": {"name": "4-3-3", "lines": [{"rows": [{"sortKey": 0, "playerIds": ["plN00004"]},
                                                          {"sortKey": 3, "playerIds": ["plN00002", "plN00001"]}]}]},
        "groups": [{"groupType": "STARTERS", "playerIds": ["plN00004", "plN00002", "plN00001"]},
                   {"groupType": "SUBSTITUTES", "playerIds": ["plN00003"]}],
        "coaches": {"players": [{"id": "coachN01", "name": "Тренеров Ж.", "listName": "Тренеров Ж."}]},
        "usedSubstitutions": [{"playerId": "plN00003", "playerOutId": "plN00002", "minute": "60'"}],
        "aggregatedStats": {"avgRating": 7.0}}},
    {"id": "epmatchCA", "type": {"side": "AWAY"}, "name": "Зюйд Сити", "lineup": {
        "players": [_player("plS00001", "Зюйдов", "5")], "formation": {"name": "4-4-2", "lines": []},
        "groups": [{"groupType": "STARTERS", "playerIds": ["plS00001"]}], "coaches": {"players": []},
        "usedSubstitutions": []}}]}}}
MISSING = {"data": {"findEventById": {"eventParticipants": [
    {"id": "epmatchCH", "type": {"side": "HOME"}, "lineup": {"missingPlayers": [
        {"reason": "Травма колена", "player": {"participantId": "plN00009", "name": "Травмов З.", "listName": "Травмов З."}}],
        "unsureMissingPlayers": []}},
    {"id": "epmatchCA", "type": {"side": "AWAY"}, "lineup": {"missingPlayers": [], "unsureMissingPlayers": []}}]}}}
PMS_META = {"data": {"findEventPMSById": {
    "teams": [{"id": "teamNOR1", "name": "Норд Юнайтед", "side": "HOME", "participant": {"threeCharName": "НОР"}},
              {"id": "teamSUD1", "name": "Зюйд Сити", "side": "AWAY", "participant": {"threeCharName": "ЗЮЙ"}}],
    "players": [{"participant": {"id": "plN00001", "name": "Нордов Андрей", "shortDisplayName": "Нордов А.", "url": "nordov"},
                 "teamId": "teamNOR1", "position": {"name": "Нападающий", "isGoalkeeper": False}, "inBaseLineup": True},
                {"participant": {"id": "plN00005", "name": "Скамейкин", "shortDisplayName": "Скамейкин", "url": "sk"},
                 "teamId": "teamNOR1", "position": {"name": "Защитник", "isGoalkeeper": False}, "inBaseLineup": False}],
    "stats": {"typeGroups": [{"label": "Удары", "types": [{"id": "GOALS"}, {"id": "EXPECTED_GOALS"}]}],
              "types": [{"id": "GOALS", "label": "Голы", "displayValueFormat": "COUNT"},
                        {"id": "EXPECTED_GOALS", "label": "xG", "displayValueFormat": "COUNT_TWO_DECIMAL_PLACES"},
                        {"id": "PASSES_ACCURACY", "label": "", "displayValueFormat": "PERCENTAGE"},
                        {"id": "MATCH_MINUTES_PLAYED", "label": "Минут", "displayValueFormat": "COUNT"}]}}}}
PMS_VALUES = {"data": {"findEventPMSById": {"stats": {"entries": [
    {"playerId": "plN00001", "typeId": "GOALS", "value": "1", "rawValue": "1"},
    {"playerId": "plN00001", "typeId": "EXPECTED_GOALS", "value": "0.54", "rawValue": "0.537"},
    {"playerId": "plN00001", "typeId": "PASSES_ACCURACY", "value": "81.25%", "rawValue": "0.8125"},
    {"playerId": "plN00001", "typeId": "MATCH_MINUTES_PLAYED", "value": "90", "rawValue": "90"},
    {"playerId": "plN00001", "typeId": "NEW_UNKNOWN_TYPE", "value": "3", "rawValue": "3"},
    {"playerId": "plN00005", "typeId": "MATCH_MINUTES_PLAYED", "value": "0", "rawValue": "0"},
    {"playerId": "plN00005", "typeId": "GOALS", "value": "0", "rawValue": "0"}]},
    "ratings": [{"participantId": "plN00001", "value": "8.1", "isBestRating": True}]}}}
ODDS = {"data": {"findOddsByEventId": {
    "settings": {"bookmakers": [{"bookmaker": {"id": 471, "name": "1xBet.kz"}}]},
    "odds": [
        {"bookmakerId": 471, "bettingType": "HOME_DRAW_AWAY", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "epmatchCH", "value": "2.1", "opening": "2.0", "active": True},
            {"eventParticipantId": None, "value": "3.4", "opening": "3.5", "active": True},
            {"eventParticipantId": "epmatchCA", "value": "3.3", "opening": "3.6", "active": True}]},
        {"bookmakerId": 471, "bettingType": "DOUBLE_CHANCE", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": None, "value": "1.3", "opening": "1.3"}]},
        {"bookmakerId": 471, "bettingType": "ASIAN_HANDICAP", "bettingScope": "FULL_TIME", "odds": [
            {"eventParticipantId": "epmatchCA", "value": "1.9", "opening": "1.8", "handicap": {"value": "0.75"}}]},
        {"bookmakerId": 471, "bettingType": "OVER_UNDER", "bettingScope": "FIRST_HALF", "odds": [
            {"value": "1.5", "opening": "1.6", "selection": "OVER", "handicap": {"value": "0.5"}}]}]}}}
SEASONS = {"data": {"getTournamentSeasons": {
    "requested": {"tournamentId": "seaAAAA1", "tournamentTemplateId": "tplAAAA1", "start": "2030", "end": "2031", "isCurrent": True,
                  "tournamentStages": {"requested": {"id": "stgAAAA1", "leagueNames": {"country": "Англия", "tournament": "Премьер-лига",
                                                                                        "stage": "Главный турнир"},
                                                     "tournamentStage": {"stageStartEstimated": TS - 200 * DAY,
                                                                         "stageEndEstimated": TS + 100 * DAY}}}},
    "other": [{"tournamentId": "seaOLD01", "start": "2029", "end": "2030", "isCurrent": False,
               "winners": [{"id": "teamSUD1", "name": "Зюйд Сити", "url": "sud-city"}],
               "tournamentStages": {"other": [{"id": "stgOLD01", "tournamentStageTypeId": 2}]}}]}}}


def _entry(url: str, body: str, mime: str = "text/plain", when: datetime | None = None) -> dict:
    return {"startedDateTime": (when or KICKOFF + timedelta(hours=3)).isoformat(),
            "request": {"method": "GET", "url": url, "headers": [{"name": "Cookie", "value": "SECRET_COOKIE=abc"},
                                                                 {"name": "Authorization", "value": "Bearer SECRET_TOKEN"}]},
            "response": {"status": 200, "headers": [{"name": "Set-Cookie", "value": "SESSION=SECRET_SET"}],
                         "content": {"mimeType": mime, "text": body}}}


def make_har(tmp: Path) -> Path:
    gq = "https://46.ds.lsapp.eu/pq_graphql?_hash={h}&eventId=matchCUR&projectId=46&token=SECRET_PARAM"
    entries = [
        _entry("https://www.flashscorekz.com/football/england/premier-league/", PAGE, "text/html; charset=UTF-8"),
        _entry("https://46.ds.lsapp.eu/pq_graphql?_hash=lph&tournamentId=seaAAAA1&projectId=46", json.dumps(SEASONS), "application/json"),
        _entry("https://46.flashscore.ninja/46/x/feed/to_seaAAAA1_stgAAAA1_1", STANDINGS),
        _entry("https://46.flashscore.ninja/46/x/feed/df_sui_1_matchCUR", SUMMARY),
        _entry("https://46.flashscore.ninja/46/x/feed/df_st_1_matchCUR", TEAM_STATS),
        _entry("https://46.flashscore.ninja/46/x/feed/df_hh_1_matchCUR", H2H),
        _entry(gq.format(h="dlie2"), json.dumps(LINEUPS), "application/json"),
        _entry(gq.format(h="dmpe2"), json.dumps(MISSING), "application/json"),
        _entry(gq.format(h="epmsse"), json.dumps(PMS_META), "application/json"),
        _entry(gq.format(h="epmsd"), json.dumps(PMS_VALUES), "application/json"),
        _entry("https://global.ds.lsapp.eu/odds/pq_graphql?_hash=oce&eventId=matchCUR&geoIpCode=KZ", json.dumps(ODDS), "application/json"),
        _entry("https://www.google-analytics.com/collect?x=1", "ignored"),
    ]
    path = tmp / "synthetic.har"
    path.write_text(json.dumps({"log": {"entries": entries}}, ensure_ascii=False), encoding="utf-8")
    return path


# --- разбор форматов --------------------------------------------------------------------------


def test_text_parser_keeps_repeated_keys_and_order() -> None:
    recs = text_parser.parse_feed("A÷1¬B÷x¬B÷y¬~~C÷¬")
    assert len(recs) == 2
    assert recs[0].all("B") == ["x", "y"] and recs[0].get("B") == "x"
    assert recs[1].get("C") == "" and text_parser.to_int("") is None and text_parser.to_float("1,5") == 1.5
    feeds = text_parser.embedded_feeds(PAGE)
    assert set(feeds) == {"results", "fixtures"}


def test_event_list_status_scores_and_unknown_fields() -> None:
    header, events = matches.parse_event_list(RESULTS, "results")
    assert header["ZEE"] == "tplAAAA1" and len(events) == 3
    e = events[0]
    assert (e.status, e.score.home, e.score.away, e.score.ht_home) == ("finished", 2, 0, 1)
    assert e.home.id == "teamNOR1" and e.extra == {"AK": "1"}  # нерасшифрованное поле не теряется
    assert matches.status_from_codes("1", "5") == "cancelled"
    assert matches.status_from_codes("1", "4") == "postponed"
    assert matches.status_from_codes("2", "12") == "live"
    assert matches.status_from_codes("3", "11") == "finished"


def test_standings_zones_form_and_missing_values() -> None:
    t = standings.parse_standings(STANDINGS)
    assert [r.position for r in t.rows] == [1, 2, 3]
    first = t.rows[0]
    assert first.zone_label == "Проход дальше - Лига чемпионов" and first.team.slug == "sud-city"
    assert first.next_match["eventId"] == "matchCUR" and first.form[0]["result"] == "W"
    assert first.extra.get("TAP") == "1.5"
    assert t.rows[2].draws is None  # пусто у поставщика → None, а не 0
    assert t.tiebreak_note == "Правило равенства очков."


def test_team_stats_periods_units_and_unknown_ids() -> None:
    lines = statistics.parse_team_stats(TEAM_STATS)
    uniq = statistics.unique_stats(lines)
    assert len(lines) == 7 and len(uniq) == 6  # xG в «Главное» и «Передачи» — одна строка
    passes = next(x for x in uniq if x.key == "passes")
    assert (passes.home_value, passes.home_success, passes.home_attempts, passes.unit) == (85.0, 400, 470, "percent")
    unknown = next(x for x in uniq if x.provider_id == "999")
    assert unknown.key == "sd_999" and unknown.home_value is None and unknown.away_value == 3.0
    assert {x.period for x in uniq} == {"match", "1st_half", "2nd_half"}
    assert next(x for x in uniq if x.key == "expected_goals").unit == "xg"


def test_summary_incidents_substitution_direction_and_info() -> None:
    incs, info, periods = matches.parse_summary(SUMMARY)
    goal = incs[0]
    assert goal.kind == "goal" and [p["role"] for p in goal.participants] == ["goal", "assist"]
    assert (goal.score_home, goal.score_away) == (1, 0)
    card = incs[1]
    assert card.minute == 45 and card.added_time == 2 and card.reason == "Грубая игра" and card.side == "away"
    sub = incs[2]
    assert sub.kind == "substitution"
    roles = {p["role"]: p["name"] for p in sub.participants}
    assert roles == {"sub_out": "Пасов Б.", "sub_in": "Запасов Г."}  # 6 — уходит, 7 — выходит
    assert incs[3].kind == "code_99"  # неизвестный код не выдаётся за известное событие
    assert info == {"referee": "Судьин Е.", "venue": "Стадион Север", "city": "Нордбург", "attendance": 40500}
    assert periods[0] == {"label": "1-й тайм", "home": 1, "away": 0}


def test_lineups_formation_roles_and_missing() -> None:
    lus = lineups.parse_lineups(LINEUPS)
    home = next(x for x in lus if x.side == "home")
    assert home.formation == "4-3-3" and home.status == "confirmed"
    by = {p.id: p for p in home.players}
    assert by["plN00001"].is_captain and by["plN00004"].is_goalkeeper and by["plN00004"].formation_line == 0
    assert by["plN00003"].group == "substitute" and by["plN00003"].sub_in_minute == "60'"
    assert by["plN00002"].sub_out_minute == "60'"
    assert by["coachN01"].group == "coach"
    miss = lineups.parse_missing_players(MISSING)
    assert miss["home"][0].reason == "Травма колена" and miss["away"] == []


def test_player_stats_percent_unknown_type_and_minutes() -> None:
    cat = players.stat_catalog(PMS_META)
    stats = players.parse_player_stats(PMS_VALUES, cat)
    acc = next(s for s in stats if s.type_id == "PASSES_ACCURACY")
    assert acc.value == 81.25 and acc.unit == "percent"
    unknown = next(s for s in stats if s.type_id == "NEW_UNKNOWN_TYPE")
    assert unknown.label is None and unknown.value == 3.0
    assert players.minutes_played(stats) == {"plN00001": 90, "plN00005": 0}
    assert players.parse_ratings(PMS_VALUES)["plN00001"]["rating"] == 8.1


def test_h2h_penalties_sections_and_dedup() -> None:
    rows = h2h.parse_h2h(H2H)
    assert len(rows) == 5
    cup = next(r for r in rows if r.match.id == "cupMAT01")
    assert (cup.match.score.home, cup.match.score.away, cup.match.score.pen_home, cup.match.score.display) == (1, 1, 4, "2:1")
    assert {r.subsection for r in rows} == {"last", "h2h"}
    away_section = [r for r in rows if r.section == "away"]
    assert away_section and away_section[0].perspective_team_id == "teamSUD1"
    assert len(h2h.unique_matches(rows)) == 4


def test_odds_selections_and_handicap_side() -> None:
    sides = {"epmatchCH": "home", "epmatchCA": "away"}
    q = odds.parse_odds(ODDS, sides)
    sel = {(x.market, x.selection) for x in q}
    assert ("HOME_DRAW_AWAY", "draw") in sel and ("DOUBLE_CHANCE", "home_or_away") in sel
    ah = next(x for x in q if x.market == "ASIAN_HANDICAP")
    assert ah.selection == "away" and ah.line == 0.75  # линия — с позиции участника ставки
    ou = next(x for x in q if x.market == "OVER_UNDER")
    assert (ou.selection, ou.scope, ou.line, ou.opening, ou.latest) == ("over", "FIRST_HALF", 0.5, 1.6, 1.5)


def test_graphql_categories_by_hash_and_root() -> None:
    assert categorize("dlie2", LINEUPS) == "lineups"
    assert categorize("changedHash", LINEUPS) == "lineups"
    assert categorize("changedHash", MISSING) == "missing_players"
    assert categorize(None, PMS_VALUES) == "player_stats_values"
    assert categorize(None, {"data": {"somethingNew": {}}}) == "unknown"


def test_har_import_strips_secrets(tmp_path: Path) -> None:
    docs = read_har(make_har(tmp_path))
    dump = json.dumps([(d.url, d.params, d.meta) for d in docs], ensure_ascii=False)
    for secret in ("SECRET_COOKIE", "SECRET_TOKEN", "SECRET_SET", "SECRET_PARAM", "geoIp"):
        assert secret not in dump
    cats = {d.category for d in docs}
    assert {"results", "fixtures", "standings", "summary", "lineups", "odds", "seasons"} <= cats
    assert not any("google-analytics" in d.url for d in docs)
    assert classify({"request": {"url": "https://46.flashscore.ninja/46/x/feed/df_st_1_x"}, "response": {"status": 404}}) == []


def test_name_matching_rules() -> None:
    assert em.names_compatible("Manchester City", "manchester city")
    assert not em.names_compatible("Manchester City", "Manchester United")
    assert em.names_compatible("newcastle utd", "Newcastle United")
    assert em.names_compatible("Nottingham Forest", "nottingham")
    assert not em.names_compatible("", "Arsenal")


# --- импорт целиком ---------------------------------------------------------------------------


def _api_match(db, mid: str, home: str, away: str, start: datetime, status: str = "upcoming") -> None:
    db.add(Match(id=mid, sport="football", competition_id="fb-eng-premier-league", date=start.date().isoformat(),
                 start_time=start, status=status, is_demo=False,
                 payload={"id": mid, "sport": "football", "participantA": home, "participantB": away, "status": status,
                          "provider": {"homeId": "901", "awayId": "902"}, "standings": [], "recentA": [], "recentB": [],
                          "headToHead": [], "sources": [], "lineups": {}, "news": []}))
    db.commit()


def test_full_import_links_cards_and_is_idempotent(tmp_path: Path, client, auth_headers) -> None:  # noqa: ANN001
    har = make_har(tmp_path)
    with SessionLocal() as db:
        # проект работает без Flashscore: подробностей нет, но ответ корректный
        _api_match(db, "as-fs-cur", "Nord United", "Sud City", KICKOFF + timedelta(minutes=5))
        res = client.get("/api/v1/matches/as-fs-cur/football", headers=auth_headers)
        assert res.status_code == 200 and res.json()["available"] is False

        report = fs.import_har(db, har)
        assert report["errors"] == []
        assert report["links"]["linked"] >= 1

        fm = db.scalar(select(FootballMatch).where(FootballMatch.external_id == "matchCUR"))
        assert fm.match_id == "as-fs-cur"
        assert db.scalar(select(ProviderMatchLink).where(ProviderMatchLink.external_id == "matchCUR")) is not None
        comp = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == "flashscore",
                                                          ExternalEntityLink.entity_type == "competition"))
        assert comp.internal_ref == "fb-eng-premier-league" and comp.status == "confirmed"
        api_team = db.scalar(select(ExternalEntityLink).where(ExternalEntityLink.provider == "api-sports",
                                                              ExternalEntityLink.external_id == "football:901"))
        assert api_team is not None and api_team.status == "confirmed"

        # будущий матч из H2H и сам текущий матч не попадают в предматчевую историю
        card = db.get(Match, "as-fs-cur").payload
        h2h_dates = [h["date"] for h in card["headToHead"]]
        assert h2h_dates and all(d < KICKOFF.date().isoformat() for d in h2h_dates)
        assert "9:9" not in json.dumps(card["headToHead"])
        assert card["recentA"][0]["source"] == "flashscore"
        assert any("пен." in r["score"] for r in card["recentA"])  # серия пенальти показана отдельно
        assert len(card["standings"]) == 3 and sum(r["isHighlighted"] for r in card["standings"]) == 2
        assert card["lineups"]["formationOrFormat"] == "4-3-3 — 4-4-2"
        assert "не подтверждено" in card["lineups"]["source"]  # состав получен после начала
        assert card["injuries"]["sideA"][0]["reason"] == "Травма колена"
        assert any(s["id"] == fs.DATA_SOURCE_ID for s in card["sources"])

        stats = db.scalars(select(MatchTeamStat).where(MatchTeamStat.football_match_id == fm.id)).all()
        assert {s.period for s in stats} == {"match", "1st_half", "2nd_half"}
        bench = db.scalar(select(MatchPlayerStat).where(MatchPlayerStat.football_match_id == fm.id,
                                                        MatchPlayerStat.stat_key == "GOALS", MatchPlayerStat.played.is_(False)))
        assert bench is not None  # не вышедший игрок помечен, его 0 не смешивается с реальными
        assert db.query(OddsOpenLatest).filter(OddsOpenLatest.football_match_id == fm.id).count() == 6
        n_docs = db.query(SourceDocument).count()
        n_snap = db.query(StandingsSnapshot).filter(StandingsSnapshot.source == "flashscore").count()
        assert "SECRET" not in json.dumps([d.params for d in db.scalars(select(SourceDocument))])

        again = fs.import_har(db, har)
        assert again["processed"] == 0 and again["unchanged"] >= 10
        assert db.query(SourceDocument).count() == n_docs
        assert db.query(StandingsSnapshot).filter(StandingsSnapshot.source == "flashscore").count() == n_snap
        assert db.query(MatchLineup).filter(MatchLineup.football_match_id == fm.id).count() == 2

        forced = fs.import_har(db, har, force=True)
        assert forced["errors"] == []
        assert db.query(FootballMatch).filter(FootballMatch.external_id == "matchCUR").count() == 1
        assert db.query(MatchLineup).filter(MatchLineup.football_match_id == fm.id).count() == 2  # без изменений — без новой версии

    res = client.get("/api/v1/matches/as-fs-cur/football", headers=auth_headers)
    body = res.json()
    assert body["available"] is True
    assert [p["id"] for p in body["teamStats"]["periods"]] == ["match", "1st_half", "2nd_half"]
    assert body["lineups"]["home"]["formation"] == "4-3-3"
    assert body["incidents"][0]["kind"] == "goal"
    assert body["metrics"]["home"]["form"]["last3"]["matches"] >= 1
    assert any(o["selection"] == "draw" for o in body["odds"])
    full = client.get("/api/v1/matches/as-fs-cur/football?allPlayerStats=true", headers=auth_headers).json()
    assert any("NEW_UNKNOWN_TYPE" in p["values"] for p in full["playerStats"]["players"])


def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    har = make_har(tmp_path)
    with SessionLocal() as db:
        before = db.query(SourceDocument).count()
        fs.import_documents(db, read_har(har), dry_run=True, force=True)
        assert db.query(SourceDocument).count() == before


def test_ai_facts_have_source_and_no_future(tmp_path: Path) -> None:
    from app.ai.explainer import build_facts

    with SessionLocal() as db:
        if db.get(Match, "as-fs-cur") is None:
            _api_match(db, "as-fs-cur", "Nord United", "Sud City", KICKOFF + timedelta(minutes=5))
            fs.import_har(db, make_har(tmp_path))
        match = db.get(Match, "as-fs-cur")
        facts = fs.football_facts(db, match, now=KICKOFF - timedelta(days=1))
        assert facts and all(f.get("source") for f in facts)
        assert not any("9:9" in f["text"] for f in facts)
        payload = {"totalOdds": 3.1, "status": "preliminary", "legs": [{
            "matchId": "as-fs-cur", "participantA": "Nord United", "participantB": "Sud City", "tournament": "АПЛ",
            "startTimeIso": KICKOFF.isoformat(), "outcomeText": "П1", "gamePeriod": "матч", "status": "preliminary",
            "odds": 2.1, "oddsQuote": {"bookmaker": "1xBet", "fetchedAt": KICKOFF.isoformat()}}]}
        built = build_facts(payload, matches={"as-fs-cur": {**match.payload, "footballFacts": facts}})
        ids = [f["id"] for f in built["facts"]]
        assert any(i.startswith("L1.stats") for i in ids) and any(i.startswith("L1.fbLimits") for i in ids)


def test_second_half_fields_and_first_half_derivation() -> None:
    from app.providers.flashscore.matches import parse_event_list

    feed = "SA÷1¬~" + HEADER + "~AA÷mHALF001¬AD÷1¬AB÷3¬AC÷3¬PX÷a¬AE÷A¬PY÷b¬AF÷B¬AG÷3¬AH÷0¬BC÷1¬BD÷0¬~A1÷¬"
    ev = parse_event_list(feed, "results")[1][0]
    # BC/BD — второй тайм (сверено с dsof); первый тайм = итог − второй
    assert (ev.score.sh_home, ev.score.sh_away, ev.score.ht_home, ev.score.ht_away) == (1, 0, 2, 0)
    et = parse_event_list(feed.replace("AC÷3", "AC÷10"), "results")[1][0]
    assert et.score.ht_home is None  # с доп. временем первый тайм не выводится


def test_prematch_parsers() -> None:
    from app.providers.flashscore import prematch

    form = {"data": {"findEventById": {"eventParticipants": [{
        "type": {"side": "HOME"}, "table": {"rows": [{"values": [{"label": "16."}]}], "tournamentStage": {"id": "stg"}},
        "participants": [{"participant": {"id": "t1", "lastEvents": [{
            "id": "e1", "startTime": 1, "parentParticipantWinner": {"winner": "lost"},
            "eventParticipants": [
                {"type": {"side": "HOME"}, "name": "X", "participants": [{"participant": {"id": "t2"}}],
                 "stats": [{"eventStageId": 74, "values": [{"value": "3"}]}, {"eventStageId": 12, "values": [{"value": "2"}]},
                           {"eventStageId": 13, "values": [{"value": "1"}]}]},
                {"type": {"side": "AWAY"}, "name": "Y", "participants": [{"participant": {"id": "t1"}}],
                 "stats": [{"eventStageId": 74, "values": [{"value": "0"}]}, {"eventStageId": 12, "values": [{"value": "0"}]},
                           {"eventStageId": 13, "values": [{"value": "0"}]}]}]}]}}]}]}}}
    f = prematch.parse_form_positions(form)["home"]
    assert f["position"] == 16 and f["last"][0]["score"] == [3, 0] and f["last"][0]["firstHalf"] == [2, 0]
    pred = {"data": {"findEventById": {"eventParticipants": [{"id": "ep", "type": {"side": "AWAY"}, "name": "Y", "predictedLineup": {
        "players": [{"id": "p1", "listName": "P", "number": "1", "playerRoles": [{"title": "Вратарь"}]}],
        "formation": {"name": "4-4-2", "lines": []}, "groups": [{"groupType": "PREDICTED_STARTERS", "playerIds": ["p1"]}],
        "coaches": {"players": []}}}]}}}
    lu = prematch.parse_predicted_lineups(pred)[0]
    assert lu.status == "predicted" and lu.formation == "4-4-2" and lu.players[0].group == "starter"
    ts = {"data": {"findEventTopScorersById": {"aggregatedStatsTypes": [{"id": "AVG_GOALS", "label": "Голы (ср.)"}], "teams": [{
        "eventParticipant": {"type": {"side": "HOME"}}, "aggregatedStatsEntries": [{"typeId": "AVG_GOALS", "value": "1.08",
                                                                                     "rawValue": "1.083333"}],
        "topScorers": [{"playerId": "p", "listName": "Рудони Д.", "goals": 3}]}]}}}
    t = prematch.parse_top_scorers(ts)["home"]
    assert t["season"]["AVG_GOALS"]["value"] == 1.083333 and t["topScorers"][0]["goals"] == 3


def test_unchanged_list_page_skips_full_relink(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    """Неизменившаяся страница турнира не запускает полный обход архива (держал блокировку SQLite ~15 с)."""
    docs = [d for d in read_har(make_har(tmp_path)) if d.category in fs.LIST_CATEGORIES]
    assert docs
    with SessionLocal() as db:
        fs.import_documents(db, docs, kind="test_import", refresh=False)
        calls: list[object] = []
        real = fs.link_fixtures
        monkeypatch.setattr(fs, "link_fixtures", lambda db_, ids: calls.append(ids) or real(db_, ids))
        report = fs.import_documents(db, docs, kind="test_import", refresh=False)
        assert report["processed"] == 0 and calls == []
