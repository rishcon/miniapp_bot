"""Каталог соревнований из раздела 4 ТЗ.

Включены (enabled=True) турниры, явно названные заказчиком.
Пункты, которые ТЗ требует уточнить, заведены с enabled=False и пометкой note —
они не попадают в прогнозы до согласования. Названия лиг сверяются с поставщиком
данных при заполнении provider_ids; покрытие (coverage) изначально не проверено.

Формат: (id, sport, name, country, country_code, gender, kind, enabled, note)
"""

from __future__ import annotations

CatalogRow = tuple[str, str, str, str, str | None, str, str, bool, str | None]

TBD = "Уточнить с заказчиком (раздел 4 ТЗ)"

FOOTBALL: list[CatalogRow] = [
    ("fb-eng-premier-league", "football", "Английская Премьер-лига", "Англия", "gb-eng", "men", "league", True, None),
    ("fb-eng-championship", "football", "Чемпионшип", "Англия", "gb-eng", "men", "league", True, None),
    ("fb-eng-league-one", "football", "Лига 1 (Англия)", "Англия", "gb-eng", "men", "league", True, None),
    ("fb-ger-bundesliga", "football", "Бундеслига", "Германия", "de", "men", "league", True, None),
    ("fb-ger-2-bundesliga", "football", "Вторая Бундеслига", "Германия", "de", "men", "league", True, None),
    ("fb-esp-la-liga", "football", "Примера", "Испания", "es", "men", "league", True, None),
    ("fb-esp-segunda", "football", "Сегунда", "Испания", "es", "men", "league", True, None),
    ("fb-ita-serie-a", "football", "Серия A", "Италия", "it", "men", "league", True, None),
    ("fb-ita-serie-b", "football", "Серия B", "Италия", "it", "men", "league", True, None),
    ("fb-ned-eredivisie", "football", "Эредивизи", "Нидерланды", "nl", "men", "league", True, None),
    ("fb-fra-ligue-1", "football", "Лига 1", "Франция", "fr", "men", "league", True, None),
    ("fb-fra-ligue-2", "football", "Лига 2", "Франция", "fr", "men", "league", True, None),
    ("fb-por-primeira", "football", "Примейра", "Португалия", "pt", "men", "league", True, None),
    ("fb-tur-super-lig", "football", "Суперлига", "Турция", "tr", "men", "league", True, None),
    ("fb-ksa-pro-league", "football", "Премьер-лига", "Саудовская Аравия", "sa", "men", "league", True, None),
    ("fb-rus-premier-league", "football", "Российская Премьер-лига", "Россия", "ru", "men", "league", True, None),
    ("fb-sui-super-league", "football", "Суперлига", "Швейцария", "ch", "men", "league", True, None),
    ("fb-usa-mls", "football", "MLS", "США", "us", "men", "league", True, None),
    ("fb-uefa-champions-league", "football", "Лига чемпионов", "Европа", "eu", "men", "international_club", True, None),
    ("fb-uefa-europa-league", "football", "Лига Европы", "Европа", "eu", "men", "international_club", True, None),
    ("fb-uefa-conference-league", "football", "Лига конференций", "Европа", "eu", "men", "international_club", True, None),
    ("fb-uefa-nations-league", "football", "Лига наций УЕФА", "Европа", "eu", "men", "national_team", True, None),
    ("fb-uefa-euro", "football", "Чемпионат Европы", "Европа", "eu", "men", "national_team", True, None),
    ("fb-afc-asian-cup", "football", "Кубок Азии", "Азия", None, "men", "national_team", True, None),
    ("fb-caf-afcon", "football", "Кубок африканских наций", "Африка", None, "men", "national_team", True, None),
    ("fb-conmebol-copa-america", "football", "Кубок Америки", "Америка", None, "men", "national_team", False, "Какие турниры Америки включать — " + TBD),
    ("fb-fifa-world-cup", "football", "Чемпионат мира", "Мир", None, "men", "national_team", True, None),
    ("fb-qualifiers", "football", "Квалификации турниров сборных", "Мир", None, "men", "national_team", False, "Квалификационные этапы — " + TBD),
]

HOCKEY: list[CatalogRow] = [
    ("hk-nhl", "hockey", "НХЛ", "США", "us", "men", "league", True, "Регулярный чемпионат и плей-офф"),
    ("hk-khl", "hockey", "КХЛ", "Россия", "ru", "men", "league", True, "Регулярный чемпионат и плей-офф"),
    ("hk-ahl", "hockey", "АХЛ", "США", "us", "men", "league", True, "Регулярный чемпионат и плей-офф"),
    ("hk-iihf-world-championship", "hockey", "Чемпионат мира", "Мир", None, "men", "national_team", True, None),
    ("hk-continental", "hockey", "Континентальные турниры сборных", "Мир", None, "men", "national_team", False, "Наличие и покрытие — " + TBD),
    ("hk-olympics", "hockey", "Зимние Олимпийские игры", "Мир", None, "men", "national_team", True, None),
]

# Волейбол: высшие лиги 11 стран, мужчины и женщины
_VB_LEAGUES = [
    # (код страны id, страна, flag, мужская лига, женская лига)
    ("rus", "Россия", "ru", "Суперлига", "Суперлига"),
    ("pol", "Польша", "pl", "PlusLiga", "Tauron Liga"),
    ("ger", "Германия", "de", "Бундеслига", "Бундеслига"),
    ("tur", "Турция", "tr", "Efeler Ligi", "Sultanlar Ligi"),
    ("bra", "Бразилия", "br", "Суперлига", "Суперлига"),
    ("arg", "Аргентина", "ar", "Высшая лига", "Высшая лига"),
    ("jpn", "Япония", "jp", "SV.League", "SV.League"),
    ("kor", "Южная Корея", "kr", "V-League", "V-League"),
    ("fra", "Франция", "fr", "Лига A", "Лига A"),
    ("esp", "Испания", "es", "Суперлига", "Суперлига"),
    ("ita", "Италия", "it", "SuperLega", "Серия A1"),
]

_GENDER_SUFFIX = {"men": "мужчины", "women": "женщины"}

VOLLEYBALL: list[CatalogRow] = []
for code, country, flag, men_name, women_name in _VB_LEAGUES:
    for gender, name in (("men", men_name), ("women", women_name)):
        cid = "vb-rus-superleague-men" if (code, gender) == ("rus", "men") else f"vb-{code}-top-{gender}"
        VOLLEYBALL.append((cid, "volleyball", f"{name} ({_GENDER_SUFFIX[gender]})", country, flag, gender, "league", True, "Название лиги сверить с поставщиком"))

for gender in ("men", "women"):
    g = _GENDER_SUFFIX[gender]
    VOLLEYBALL += [
        (f"vb-cev-champions-league-{gender}", "volleyball", f"Лига чемпионов ЕКВ ({g})", "Европа", "eu", gender, "international_club", True, None),
        (f"vb-cev-cup-{gender}", "volleyball", f"Кубок ЕКВ ({g})", "Европа", "eu", gender, "international_club", True, None),
        (f"vb-cev-challenge-cup-{gender}", "volleyball", f"Кубок вызова ЕКВ ({g})", "Европа", "eu", gender, "international_club", True, None),
        (f"vb-vnl-{gender}", "volleyball", f"Лига наций ({g})", "Мир", None, gender, "national_team", True, None),
        (f"vb-world-championship-{gender}", "volleyball", f"Чемпионат мира ({g})", "Мир", None, gender, "national_team", True, None),
        (f"vb-olympics-{gender}", "volleyball", f"Олимпийские игры ({g})", "Мир", None, gender, "national_team", True, None),
    ]
    for cont_id, cont_name in (("europe", "Европы"), ("asia", "Азии"), ("south-america", "Южной Америки"), ("africa", "Африки"), ("norceca", "NORCECA")):
        VOLLEYBALL.append((f"vb-continental-{cont_id}-{gender}", "volleyball", f"Чемпионат {cont_name} ({g})", "Мир", None, gender, "national_team", True, None))

# Мировая лига проводилась до 2017 года: без вымышленного действующего расписания
VOLLEYBALL.append(("vb-world-league-men", "volleyball", "Мировая лига (мужчины)", "Мир", None, "men", "national_team", False, "Исторический турнир, заменён Лигой наций; расписания нет"))

BASKETBALL: list[CatalogRow] = [
    ("bk-nba", "basketball", "НБА", "США", "us", "men", "league", True, None),
    ("bk-euroleague-men", "basketball", "Евролига (мужчины)", "Европа", "eu", "men", "international_club", True, None),
    ("bk-eurocup-men", "basketball", "Еврокубок (мужчины)", "Европа", "eu", "men", "international_club", True, None),
    ("bk-champions-league-men", "basketball", "Лига чемпионов (мужчины)", "Европа", "eu", "men", "international_club", True, None),
    ("bk-vtb-united-league", "basketball", "Единая лига ВТБ (мужчины)", "Россия", "ru", "men", "league", True, None),
    ("bk-euroleague-women", "basketball", "Евролига (женщины)", "Европа", "eu", "women", "international_club", False, "Женские международные эквиваленты — " + TBD),
    ("bk-eurocup-women", "basketball", "Еврокубок (женщины)", "Европа", "eu", "women", "international_club", False, "Женские международные эквиваленты — " + TBD),
    ("bk-esp-acb", "basketball", "Лига ACB (мужчины)", "Испания", "es", "men", "league", True, None),
    ("bk-esp-women", "basketball", "Лига Феменина (женщины)", "Испания", "es", "women", "league", True, None),
    ("bk-ita-serie-a-men", "basketball", "Серия A (мужчины)", "Италия", "it", "men", "league", True, None),
    ("bk-ita-a1-women", "basketball", "Серия A1 (женщины)", "Италия", "it", "women", "league", True, None),
    ("bk-rus-premier-league-women", "basketball", "Премьер-лига (женщины)", "Россия", "ru", "women", "league", True, None),
    ("bk-tur-bsl", "basketball", "Суперлига (мужчины)", "Турция", "tr", "men", "league", True, None),
    ("bk-tur-kbsl", "basketball", "Суперлига (женщины)", "Турция", "tr", "women", "league", True, None),
    ("bk-fra-elite", "basketball", "Элит (мужчины)", "Франция", "fr", "men", "league", True, None),
    ("bk-fra-lfb", "basketball", "LFB (женщины)", "Франция", "fr", "women", "league", True, None),
    ("bk-aus-nbl", "basketball", "NBL (мужчины)", "Австралия", "au", "men", "league", True, None),
    ("bk-aus-wnbl", "basketball", "WNBL (женщины)", "Австралия", "au", "women", "league", True, None),
]
for gender in ("men", "women"):
    g = _GENDER_SUFFIX[gender]
    BASKETBALL += [
        (f"bk-eurobasket-{gender}", "basketball", f"Чемпионат Европы ({g})", "Европа", "eu", gender, "national_team", True, None),
        (f"bk-americup-{gender}", "basketball", f"Чемпионат Америки ({g})", "Америка", None, gender, "national_team", True, None),
        (f"bk-asia-cup-{gender}", "basketball", f"Кубок Азии ({g})", "Азия", None, gender, "national_team", True, None),
        (f"bk-afrobasket-{gender}", "basketball", f"Чемпионат Африки ({g})", "Африка", None, gender, "national_team", True, None),
        (f"bk-world-cup-{gender}", "basketball", f"Чемпионат мира ({g})", "Мир", None, gender, "national_team", True, None),
        (f"bk-olympics-{gender}", "basketball", f"Олимпийские игры ({g})", "Мир", None, gender, "national_team", True, None),
    ]

# Теннис: только одиночный разряд для прогнозов; пары — контекст нагрузки
TENNIS: list[CatalogRow] = [
    ("tn-atp-masters-1000", "tennis", "ATP Masters 1000", "Мир", None, "men", "tour", True, "Одиночный разряд"),
    ("tn-atp-500", "tennis", "ATP 500", "Мир", None, "men", "tour", True, "Одиночный разряд"),
    ("tn-atp-250", "tennis", "ATP 250", "Мир", None, "men", "tour", True, "Одиночный разряд"),
    ("tn-atp-finals", "tennis", "Итоговый турнир ATP", "Мир", None, "men", "tour", True, "Одиночный разряд"),
    ("tn-wta-1000", "tennis", "WTA 1000", "Мир", None, "women", "tour", True, "Одиночный разряд"),
    ("tn-wta-500", "tennis", "WTA 500", "Мир", None, "women", "tour", True, "Одиночный разряд"),
    ("tn-wta-250", "tennis", "WTA 250", "Мир", None, "women", "tour", True, "Одиночный разряд"),
    ("tn-wta-finals", "tennis", "Итоговый турнир WTA", "Мир", None, "women", "tour", True, "Одиночный разряд"),
    ("tn-challenger", "tennis", "ATP Challenger", "Мир", None, "men", "tour", False, "Challenger — " + TBD),
    ("tn-itf", "tennis", "ITF", "Мир", None, "men", "tour", False, "ITF — " + TBD),
]
for slam_id, slam_name, flag, country in (
    ("australian-open", "Australian Open", "au", "Австралия"),
    ("roland-garros", "Ролан Гаррос", "fr", "Франция"),
    ("wimbledon", "Уимблдон", "gb", "Великобритания"),
    ("us-open", "US Open", "us", "США"),
):
    for gender in ("men", "women"):
        TENNIS.append((f"tn-{slam_id}-{gender}", "tennis", f"{slam_name} ({_GENDER_SUFFIX[gender]})", country, flag, gender, "tour", True, "Большой шлем, одиночный разряд"))
for gender in ("men", "women"):
    TENNIS.append((f"tn-olympics-{gender}", "tennis", f"Олимпийские игры ({_GENDER_SUFFIX[gender]})", "Мир", None, gender, "tour", True, "Одиночный разряд; дисциплины уточнить"))

CATALOG: list[CatalogRow] = FOOTBALL + HOCKEY + VOLLEYBALL + BASKETBALL + TENNIS
