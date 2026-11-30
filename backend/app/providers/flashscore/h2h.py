"""История и очные встречи (`df_hh_1_<матч>`).

Структура (HAR 30.11.2026, 298 строк): KA — раздел («Итого», «<Хозяева> - Дома», «<Гости> - В гостях»),
KB — подраздел («Последние игры: <команда>», «Очные встречи»), KC... — строки матчей:
KC — время, KP — ID матча, KF/KI — турнир/сокращение, KH — страна, KJ/KK — хозяева/гости,
UQ/UO — ID команд, UE/UG — slug, KU/KT — голы хозяев/гостей, KL — счёт «как показано»,
KS — сторона «своей» команды (home/away), WIS — её результат (w/d/l; wo/lo — победа/поражение
в дополнительное время или по пенальти).
Проверено на трёх матчах с серией пенальти: KL = KX:KY плюс 1 победителю серии RPA:RPB
(Флитвуд — Арсенал 1:1, пен. 5:3 → KL 2:1, у Арсенала WIS=lo). KM — счёт основного времени
в скобках, REA/REB — встречаются только вместе с дополнительным временем (не расшифрованы).
Одна и та же игра повторяется в нескольких разделах — дубли устраняются по KP.
"""

from __future__ import annotations

from app.providers.flashscore.matches import status_from_codes
from app.providers.flashscore.models import H2HRow, MatchInfo, Score, TeamRef
from app.providers.flashscore.text_parser import parse_feed, to_int, to_ts

_KNOWN = {"KC", "KP", "KF", "KI", "KH", "KG", "KJ", "KK", "UQ", "UO", "UE", "UG", "FH", "FK", "KL", "KU", "KT",
          "KM", "KX", "KY", "RPA", "RPB", "WIS", "KS", "AC", "EC", "ED", "FJ", "FL"}


def _section(label: str | None) -> str:
    if not label:
        return "overall"
    low = label.lower()
    if "дома" in low or "home" in low:
        return "home"
    if "в гостях" in low or "away" in low:
        return "away"
    return "overall"


def _subsection(label: str | None) -> str:
    if label and ("очные" in label.lower() or "head" in label.lower()):
        return "h2h"
    return "last"


def parse_h2h(text: str) -> list[H2HRow]:
    rows: list[H2HRow] = []
    section = section_label = None
    sub_label: str | None = None
    for rec in parse_feed(text):
        if rec.head == "KA":
            section_label = rec.get("KA")
            section = _section(section_label)
        elif rec.head == "KB":
            sub_label = rec.get("KB")
        elif rec.head == "KC":
            d = rec.first_dict()
            x, y = to_int(d.get("KX")), to_int(d.get("KY"))
            score = Score(home=x if x is not None else to_int(d.get("KU")), away=y if y is not None else to_int(d.get("KT")),
                          pen_home=to_int(d.get("RPA")), pen_away=to_int(d.get("RPB")),
                          regular_home=x, regular_away=y, display=d.get("KL"))
            m = MatchInfo(
                id=d.get("KP") or "", start_ts=to_ts(d.get("KC")), status=status_from_codes("3", d.get("AC")),
                status_code="3", stage_code=d.get("AC"), stage_text=None,
                home=TeamRef(d.get("UQ"), d.get("KJ") or d.get("FH"), d.get("UE")),
                away=TeamRef(d.get("UO"), d.get("KK") or d.get("FK"), d.get("UG")), score=score,
                tournament_name=d.get("KF"), tournament_short=d.get("KI"), country_name=d.get("KH"),
                country_id=d.get("KG"), category="h2h",
                extra={k: v for k, v in d.items() if k not in _KNOWN and v != ""})
            rows.append(H2HRow(section=section or "overall", subsection=_subsection(sub_label),
                               section_label=section_label, subsection_label=sub_label, match=m,
                               perspective_side=d.get("KS"), perspective_result=d.get("WIS"),
                               perspective_team_id=d.get("UQ") if d.get("KS") == "home" else d.get("UO")))
    return rows


def unique_matches(rows: list[H2HRow]) -> list[MatchInfo]:
    seen: dict[str, MatchInfo] = {}
    for r in rows:
        if r.match.id and r.match.id not in seen:
            seen[r.match.id] = r.match
    return list(seen.values())
