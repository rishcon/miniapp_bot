"""«Почему этот исход» — понятное обоснование события экспресса из данных матча.

Отбор делает рынок (market-v1), а здесь собираются факты, которые объясняют выбор человеку: насколько исход
вероятен по оценке букмекеров, форма команд, места в таблице, средние голы/очки против линии, очные встречи,
движение коэффициента, отдых, новости из проверки ИИ. Каждый пункт — с числами и отметкой: за исход, против или
нейтрально. Ничего не выдумывается: нет данных — пункта нет. Эти же пункты получает ИИ как факты для текста.
"""

from __future__ import annotations

from statistics import mean
from typing import Any

FOR, AGAINST, NEUTRAL = "for", "against", "neutral"
RECENT = 5
UNITS = {"football": "гола", "hockey": "шайбы", "basketball": "очка"}  # средние по счёту матча (у волейбола счёт — партии)


def _pair(score: Any) -> tuple[int, int] | None:
    try:
        a, b = str(score).split(":")[:2]
        return int(a), int(b)
    except (ValueError, TypeError):
        return None


def _place(n: int) -> str:
    return f"{n}-е"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def _point(text: str, stance: str, kind: str) -> dict[str, str]:
    return {"kind": kind, "text": text, "stance": stance}


def _side(leg: dict[str, Any]) -> tuple[str, str | None]:
    """(рынок, сторона исхода: home/away или None для тотала)."""
    sel = leg.get("selection") or {}
    market, side = sel.get("market"), sel.get("side")
    return market, side if side in ("home", "away") else None


def _cmp(ours: float, theirs: float, margin: float = 1) -> str:
    if ours >= theirs + margin:
        return FOR
    if theirs >= ours + margin:
        return AGAINST
    return NEUTRAL


def _same(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    a, b = a.lower().replace("ё", "е").strip(), b.lower().replace("ё", "е").strip()
    return a == b or a.startswith(b) or b.startswith(a)


def build(card: dict[str, Any], leg: dict[str, Any]) -> list[dict[str, str]]:
    """Пункты обоснования события. card — карточка матча (payload), leg — событие экспресса."""
    points: list[dict[str, str]] = []
    a, b = leg.get("participantA") or card.get("participantA"), leg.get("participantB") or card.get("participantB")
    market, side = _side(leg)
    sel = leg.get("selection") or {}
    line = float(sel["line"]) if sel.get("line") not in (None, "") else None
    sport = leg.get("sport") or card.get("sport")
    names = {"home": a, "away": b}
    ours = names.get(side) if side else None

    # 1. Рынок
    m = leg.get("market") or {}
    if m.get("probabilityPct") is not None:
        books = [c for c in leg.get("oddsCompare") or []]
        odds = ", ".join(f"{c['bookmaker'].split('.')[0]} {c['odds']:.2f}" for c in books) if books else f"{leg.get('odds', 0):.2f}"
        points.append(_point(
            f"Букмекеры оценивают этот исход примерно в {m['probabilityPct']}% (коэффициенты: {odds}) — это самый "
            f"вероятный по рынку исход матча среди допустимых по правилам.", FOR, "market"))

    recent = {"home": card.get("recentA") or [], "away": card.get("recentB") or []}

    # 2. Форма: победы в последних матчах
    form = {}
    for s in ("home", "away"):
        r = recent[s][:RECENT]
        if r:
            form[s] = (sum(1 for x in r if x.get("outcome") == "W"), len(r))
    if len(form) == 2:
        (wa, na), (wb, nb) = form["home"], form["away"]
        stance = NEUTRAL
        if side and market in ("win", "handicap"):
            other = "away" if side == "home" else "home"
            stance = _cmp(form[side][0] / form[side][1] * RECENT, form[other][0] / form[other][1] * RECENT, 1.5)
        points.append(_point(
            f"Форма: {a} — {wa} {_plural(wa, 'победа', 'победы', 'побед')} в {na} последних матчах, "
            f"{b} — {wb} из {nb}.", stance, "form"))

    # 3. Места в таблице
    pos: dict[str, int] = {}
    for row in card.get("standingsPositions") or []:
        if row.get("side") in ("home", "away") and row.get("position"):
            pos[row["side"]] = int(row["position"])
    if len(pos) < 2:
        for row in card.get("standings") or []:
            for s, name in names.items():
                if _same(row.get("participant") or row.get("team"), name) and row.get("position"):
                    pos[s] = int(row["position"])
    if len(pos) == 2:
        stance = NEUTRAL
        if side and market in ("win", "handicap"):
            other = "away" if side == "home" else "home"
            stance = _cmp(pos[other], pos[side], 2)  # меньше место — выше
        points.append(_point(f"Таблица: {a} — {_place(pos['home'])} место, {b} — {_place(pos['away'])}.", stance, "table"))

    # 4. Голы/очки в последних матчах против линии (футбол, хоккей, баскетбол; счёт — с позиции команды)
    unit = UNITS.get(sport or "")
    sc = {s: [p for p in (_pair(x.get("score")) for x in recent[s][:RECENT]) if p] for s in ("home", "away")}
    if unit and sc["home"] and sc["away"]:
        if market == "total" and line is not None:
            ta, tb = mean(x + y for x, y in sc["home"]), mean(x + y for x, y in sc["away"])
            avg = (ta + tb) / 2
            over = sel.get("side") == "over"
            stance = NEUTRAL
            if abs(avg - line) >= 0.25 * max(1.0, line ** 0.5):
                stance = FOR if (avg > line) == over else AGAINST
            points.append(_point(
                f"Результативность: в последних матчах {a} в среднем {ta:.1f} {unit} за игру на двоих с соперником, "
                f"у {b} — {tb:.1f}; линия тотала {line:g}.", stance, "scoring"))
        elif market == "handicap" and side and line is not None:
            da, db_ = mean(x - y for x, y in sc["home"]), mean(x - y for x, y in sc["away"])
            exp_home = (da - db_) / 2
            exp_ours = exp_home if side == "home" else -exp_home
            stance = NEUTRAL
            if abs(exp_ours + line) >= 0.5:
                stance = FOR if exp_ours + line > 0 else AGAINST
            points.append(_point(
                f"Разница в последних матчах: у {a} в среднем {da:+.1f} {unit} за игру, у {b} — {db_:+.1f}; "
                f"фора {ours} {line:+g}.", stance, "margin"))

    # 5. Очные встречи
    h2h = card.get("headToHead") or []
    if h2h and side:
        wins = n = 0
        for g in h2h[:RECENT]:
            home_is_a = _same(g.get("homeTeam"), a)
            home_is_b = _same(g.get("homeTeam"), b)
            if not (home_is_a or home_is_b):
                continue
            n += 1
            winner = g.get("winner")
            if winner in ("home", "away"):
                won_a = (winner == "home") == home_is_a
                if (side == "home") == won_a:
                    wins += 1
        if n:
            stance = NEUTRAL if market == "total" else (FOR if wins * 2 > n else AGAINST if wins * 2 < n else NEUTRAL)
            points.append(_point(f"Очные встречи: {ours} выиграл {wins} из {n} последних.", stance, "h2h"))

    # 6. Движение коэффициента
    hist = card.get("oddsHistory") or {}
    op, cur = hist.get("openingOdds"), hist.get("currentOdds")
    label = ((hist.get("timeline") or [{}])[0] or {}).get("outcomeLabel")
    if op and cur and (label is None or label == leg.get("outcomeText")) and abs(cur - op) / op >= 0.03:
        if cur < op:
            points.append(_point(f"Коэффициент снизился с {op:.2f} до {cur:.2f} — рынок всё больше верит в этот исход.",
                                 FOR, "movement"))
        else:
            points.append(_point(f"Коэффициент вырос с {op:.2f} до {cur:.2f} — рынок верит в исход меньше, чем вначале.",
                                 AGAINST, "movement"))

    # 7. Отдых и нагрузка
    fat = card.get("fatigueAndTravel") or {}
    if fat.get("summary"):
        points.append(_point(f"Отдых: {fat['summary'].rstrip('.')}.", NEUTRAL, "rest"))

    # 8. Новости из проверки ИИ (только со ссылкой на открытую страницу)
    for f in ((leg.get("precheck") or {}).get("findings") or [])[:3]:
        if f.get("impact") not in ("for", "against") or f.get("stale"):
            continue
        src = f.get("sourceName") or "источник"
        points.append({"kind": "news", "text": f"Новости ({src}): {f['statement']}",
                       "stance": FOR if f["impact"] == "for" else AGAINST, "url": f.get("url") or ""})
    return points


def attach(db: Any, legs: list[dict[str, Any]]) -> None:
    """Обоснование каждого события по актуальной карточке матча (на месте)."""
    from app.models import Match

    for leg in legs:
        m = db.get(Match, leg.get("matchId")) if leg.get("matchId") else None
        if m is not None:
            leg["rationale"] = build(m.payload or {}, leg)
