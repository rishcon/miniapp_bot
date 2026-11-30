"""Турнирная таблица Flashscore (`to_<турнир>_<стадия>_1`, `df_to_1_<матч>_1`).

Проверено по HAR (30.11.2026, АПЛ 2026/27, 20 команд):
- TR — место, TN/TI/TIU — команда, TM — игры, TW — победы, TDR — ничьи, TL — поражения,
  TG — «забито:пропущено», TP — очки; TPK = TP/TM (29/12 = 2.42) — очки за игру;
- TU/TUC — код и цвет зоны; легенда зон — запись TV «код|подпись|цвет»;
- TS÷1 — строки команд текущего матча (только в версии фида со страницы матча);
- LM* — матчи команды: LMU=upcoming — следующий, иначе w/d/l — результат; LME — ID, LMH/LMA — хозяева/гости,
  LMC — время, LMF/LMG — счёт хозяев/гостей, LMJ/LMK — названия;
- HCI/HCT/HCN — подписи колонок; TQ — правило при равенстве очков.
Значения TAP, TPF, NRM, TWR/TWO/TWP/TWA, TLR/TLO/TLP/TLA не расшифрованы и сохраняются в extra.
Таблицы «дома/в гостях» в сохранённых HAR не встречались.
"""

from __future__ import annotations

from typing import Any

from app.providers.flashscore.models import StandingRow, StandingsTable, TeamRef
from app.providers.flashscore.text_parser import parse_feed, to_int, to_ts

_ROW_KNOWN = {"TR", "TN", "TI", "TIU", "TM", "TW", "TDR", "TL", "TG", "TP", "TU", "TUC", "TS"}


def _goals(tg: str | None) -> tuple[int | None, int | None]:
    if not tg or ":" not in tg:
        return None, None
    a, b = tg.split(":", 1)
    return to_int(a), to_int(b)


def parse_standings(text: str) -> StandingsTable:
    recs = parse_feed(text)
    title = kind = note = None
    zones: list[dict[str, str]] = []
    columns: list[dict[str, str]] = []
    rows: list[StandingRow] = []
    slugs: dict[str, str] = {}
    logos: dict[str, str] = {}
    cur: StandingRow | None = None
    for rec in recs:
        head = rec.head
        if head == "IPI":
            logos.update(zip(rec.all("IPI"), rec.all("IPU"), strict=False))
        elif head == "PIU":
            import json

            try:
                slugs.update(json.loads(rec.get("PIU") or "{}"))
            except ValueError:
                pass
        elif head == "TZ":
            title, kind = rec.get("TZ"), rec.get("TZS")
        elif head == "HCI":
            columns.append({"id": rec.get("HCI") or "", "title": rec.get("HCT") or "", "short": rec.get("HCN") or ""})
        elif head == "TV":
            for v in rec.all("TV"):
                code, _, rest = v.partition("|")
                label, _, color = rest.rpartition("|")
                zones.append({"code": code, "label": label, "color": color})
        elif head == "TQ":
            note = rec.get("TQ")
        elif head == "TR":
            d = rec.first_dict()
            gf, ga = _goals(d.get("TG"))
            cur = StandingRow(
                position=to_int(d.get("TR")), team=TeamRef(d.get("TI"), d.get("TN")), played=to_int(d.get("TM")),
                wins=to_int(d.get("TW")), draws=to_int(d.get("TDR")), losses=to_int(d.get("TL")), goals_for=gf,
                goals_against=ga, points=to_int(d.get("TP")), zone_code=d.get("TU") or None, zone_color=d.get("TUC") or None,
                highlighted=d.get("TS") == "1",
                extra={k: v for k, v in d.items() if k not in _ROW_KNOWN and v != ""})
            rows.append(cur)
        elif head == "LMS" and cur is not None:
            d = rec.first_dict()
            item: dict[str, Any] = {"eventId": d.get("LME"), "homeId": d.get("LMH"), "awayId": d.get("LMA"),
                                    "startTs": to_ts(d.get("LMC")), "home": d.get("LMJ"), "away": d.get("LMK"),
                                    "homeScore": to_int(d.get("LMF")), "awayScore": to_int(d.get("LMG"))}
            if d.get("LMU") == "upcoming":
                cur.next_match = item
            else:
                item["result"] = {"w": "W", "d": "D", "l": "L"}.get(d.get("LMU") or "", "?")
                cur.form.append(item)
    labels = {z["code"]: z["label"] for z in zones}
    for r in rows:
        r.team.slug = slugs.get(r.team.id or "")
        r.team.logo = logos.get(r.team.id or "")
        r.zone_label = labels.get(r.zone_code or "")
    return StandingsTable(title=title, kind=kind, rows=rows, zones=zones, columns=columns, tiebreak_note=note)
