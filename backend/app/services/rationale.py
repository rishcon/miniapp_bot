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


SQUAD_RATIO = 1.5  # стоимость состава в 1,5 раза больше — довод «за» исход этой стороны


def money(value: float) -> str:
    """Стоимость в евро: «€17,4 млн», «€120 млн», «€770 тыс.»."""
    if value >= 100_000_000:
        return f"€{value / 1e6:.0f} млн"
    if value >= 1_000_000:
        return f"€{value / 1e6:.1f} млн".replace(".", ",")
    return f"€{value / 1e3:.0f} тыс."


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


def _zone(note: str | None) -> str | None:
    if not note:
        return None
    return note.split(" - ")[-1].strip() if " - " in note else note.strip()


def motivation(card: dict[str, Any], names: dict[str, str]) -> list[str]:
    """Турнирная ситуация по таблице: место, очки, отрыв до соседней зоны (еврокубки, плей-офф, вылет)."""
    rows = [r for r in card.get("standings") or [] if r.get("position") and r.get("points") is not None]
    if not rows:
        return []
    groups: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r.get("group"), []).append(r)
    out = []
    for side, name in names.items():
        for grp in groups.values():
            grp = sorted(grp, key=lambda r: r["position"])
            idx = next((i for i, r in enumerate(grp) if _same(r.get("participant"), name)), None)
            if idx is None:
                continue
            me = grp[idx]
            text = f"{name} — {_place(me['position'])} место, {me['points']} " \
                   f"{_plural(int(me['points']), 'очко', 'очка', 'очков')} после {me.get('played') or '?'} матчей"
            my_zone = _zone(me.get("note"))
            parts = []
            if my_zone:
                parts.append(f"сейчас в зоне «{my_zone}»")
            up = next((r for r in reversed(grp[:idx]) if _zone(r.get("note")) and _zone(r.get("note")) != my_zone), None)
            if up is not None:
                gap = int(up["points"]) - int(me["points"])
                parts.append(f"до зоны «{_zone(up['note'])}» {gap} {_plural(gap, 'очко', 'очка', 'очков')}")
            down = next((r for r in grp[idx + 1:] if _zone(r.get("note")) and _zone(r.get("note")) != my_zone), None)
            if down is not None:
                gap = int(me["points"]) - int(down["points"])
                parts.append(f"запас над зоной «{_zone(down['note'])}» {gap} {_plural(gap, 'очко', 'очка', 'очков')}")
            if idx == 0:
                parts.append("лидер")
            elif idx > 0:
                gap = int(grp[0]["points"]) - int(me["points"])
                parts.append(f"от лидера {gap} {_plural(gap, 'очко', 'очка', 'очков')}")
            out.append(text + (": " + ", ".join(parts) if parts else "") + ".")
            break
    return out


def _when(iso: Any) -> str:
    """Время по Алматы «13.12 07:05» для пометок об оценках; пусто, если не разобрать."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    try:
        return f"{datetime.fromisoformat(str(iso).replace('Z', '+00:00')).astimezone(ZoneInfo('Asia/Almaty')):%d.%m %H:%M}"
    except (TypeError, ValueError):
        return ""


def market_text(leg: dict[str, Any], odds: str) -> str:
    """Довод рынка. Оценка при выборе (market) и после смены кэфов (marketNow) показываются раздельно; исход,
    выбранный экспертами, не называется самым вероятным по рынку (13.12.2026, отчёт Codex)."""
    m, mn = leg.get("market") or {}, leg.get("marketNow") or {}
    if mn.get("probabilityPct") is not None:
        when = _when(mn.get("at"))
        head = f"Букмекеры оценивают этот исход примерно в {mn['probabilityPct']}%"
        if abs(mn["probabilityPct"] - m["probabilityPct"]) >= 0.5:
            head += f" ({'на ' + when + '; ' if when else ''}при выборе — {m['probabilityPct']}%)"
    elif mn:  # кэфы обновлялись, но свежей оценки нет (меньше двух контор с ценами за 3 ч)
        when = _when(m.get("at"))
        head = (f"При выборе{' (' + when + ')' if when else ''} букмекеры оценивали этот исход примерно в "
                f"{m['probabilityPct']}%, новее оценки нет")
    else:
        head = f"Букмекеры оценивают этот исход примерно в {m['probabilityPct']}%"
    if leg.get("pickedBy") == "experts":
        tail = "этот исход выбран по мнениям экспертов, а не как самый вероятный по рынку."
    elif mn:
        tail = "при выборе это был самый вероятный по рынку исход матча среди допустимых по правилам."
    else:
        tail = "это самый вероятный по рынку исход матча среди допустимых по правилам."
    return f"{head} (коэффициенты: {odds}) — {tail}"


def build(card: dict[str, Any], leg: dict[str, Any], sched: dict[str, dict[str, Any]] | None = None) -> list[dict[str, str]]:
    """Пункты обоснования события. card — карточка матча (payload), leg — событие экспресса,
    sched — отдых и перелёты сторон (`travel.schedule`)."""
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
        points.append(_point(market_text(leg, odds), FOR, "market"))
    sh = leg.get("sharp") or {}
    if sh.get("fairOdds"):
        edge = sh["edgePct"]
        verdict = f"наш кэф выгоднее честного на {edge:.1f}%" if edge >= 0 else f"наш кэф ниже честного на {abs(edge):.1f}%"
        when = ""
        if sh.get("stale") and sh.get("fetchedAt"):
            from datetime import datetime
            from zoneinfo import ZoneInfo

            try:
                t = datetime.fromisoformat(str(sh["fetchedAt"]).replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Almaty"))
                when = f" (оценка на {t:%d.%m %H:%M}, новее нет)"
            except ValueError:
                when = " (оценка устарела)"
        points.append(_point(
            f"Честная цена по {sh['book']}{when}: вероятность около {sh['probabilityPct']:.0f}%, честный кэф "
            f"{sh['fairOdds']:.2f} — {verdict} (кэф {float(leg.get('odds') or 0):.2f}).", FOR if edge >= 0 else NEUTRAL, "sharp"))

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
        elif market == "individual_total" and line is not None and "_" in str(sel.get("side")):
            team, dirn = str(sel["side"]).split("_", 1)
            opp = "away" if team == "home" else "home"
            over = dirn == "over"
            scored = [x for x, _ in sc[team]]
            conceded = [y for _, y in sc[opp]]
            margin_ = 0.25 * max(1.0, line ** 0.5)

            def lean(avg: float) -> str:
                if abs(avg - line) < margin_:
                    return NEUTRAL
                return FOR if (avg > line) == over else AGAINST

            n_over = sum(1 for x in scored if x > line)
            points.append(_point(
                f"Атака: {names[team]} — {sum(scored)} {unit} в {len(scored)} последних матчах "
                f"({mean(scored):.1f} за игру), больше {line:g} — в {n_over} из {len(scored)}; "
                f"ставка — {'больше' if over else 'меньше'} {line:g}.", lean(mean(scored)), "attack"))
            c_over = sum(1 for y in conceded if y > line)
            points.append(_point(
                f"Оборона соперника: {names[opp]} пропускает {mean(conceded):.1f} {unit} за игру "
                f"(больше {line:g} — в {c_over} из {len(conceded)} последних матчах).", lean(mean(conceded)), "defence"))
        elif market == "btts" and sel.get("side") in ("yes", "no"):
            def rate(items: list[tuple[int, int]], idx: int) -> float:
                return sum(1 for p_ in items if p_[idx] > 0) / len(items)

            p_home = (rate(sc["home"], 0) + rate(sc["away"], 1)) / 2  # хозяева забьют: их атака и оборона гостей
            p_away = (rate(sc["away"], 0) + rate(sc["home"], 1)) / 2
            est = p_home * p_away
            both = {s_: sum(1 for x, y in sc[s_] if x > 0 and y > 0) for s_ in ("home", "away")}
            yes = sel["side"] == "yes"
            stance = NEUTRAL
            if est >= 0.62 or est <= 0.38:
                stance = FOR if (est >= 0.62) == yes else AGAINST
            points.append(_point(
                f"Обе забивали: в матчах {a} — {both['home']} из {len(sc['home'])}, {b} — {both['away']} из "
                f"{len(sc['away'])}; {a} забивал в {round(rate(sc['home'], 0) * len(sc['home']))} из {len(sc['home'])}, "
                f"{b} — в {round(rate(sc['away'], 0) * len(sc['away']))} из {len(sc['away'])}.", stance, "btts"))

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

    # Турнирная ситуация (мотивация)
    for text in motivation(card, {"home": a, "away": b}):
        points.append(_point(f"Турнир: {text}", NEUTRAL, "motivation"))

    # Потери: кто не сыграет
    inj = card.get("injuries") or {}
    lost = {"home": inj.get("sideA") or [], "away": inj.get("sideB") or []} if inj else {}
    if inj:
        for s_, team in (("home", a), ("away", b)):
            players = lost[s_]
            if not players:
                continue
            names_txt = ", ".join(p_["name"] + (f" ({p_['reason'].lower()})" if p_.get("reason") else "") for p_ in players[:4])
            more = f" и ещё {len(players) - 4}" if len(players) > 4 else ""
            stance = NEUTRAL
            if side and market in ("win", "handicap"):
                other = "away" if s_ == "home" else "home"
                diff = len(players) - len(lost[other])
                if abs(diff) >= 2:
                    stance = AGAINST if (s_ == side) == (diff > 0) else FOR
            points.append(_point(f"Потери: у {team} не сыграют {len(players)} — {names_txt}{more}.", stance, "absences"))

    # Состав в цифрах: стоимость стартовых составов, возраст
    sq = (card.get("lineups") or {}).get("squad") or {}
    sh, sw = sq.get("home") or {}, sq.get("away") or {}
    if sh.get("value") and sw.get("value"):
        tag = " (вероятные составы)" if sh.get("predicted") or sw.get("predicted") else ""
        text = f"Состав{tag}: стоимость стартового состава {a} — {money(sh['value'])}, {b} — {money(sw['value'])}"
        if sh.get("age") and sw.get("age"):
            text += f"; средний возраст {sh['age']:.1f} и {sw['age']:.1f} года".replace(".", ",")
        stance = NEUTRAL
        if side and market in ("win", "handicap"):
            ratio = (sh if side == "home" else sw)["value"] / (sw if side == "home" else sh)["value"]
            stance = FOR if ratio >= SQUAD_RATIO else AGAINST if ratio <= 1 / SQUAD_RATIO else NEUTRAL
        points.append(_point(text + ".", stance, "squad"))

    # График: отдых и перелёты
    if sched:
        rest = {}
        for s_ in ("home", "away"):
            info = sched.get(s_)
            if not info:
                continue
            rest[s_] = info["restDays"]
            where = "на выезде" + (f" (с {info['lastOpponent']})" if info.get("lastOpponent") else "") if info["lastAway"] else "дома"
            text = f"График: {info['team']} — {info['restDays']} {_plural(info['restDays'], 'день', 'дня', 'дней')} отдыха, прошлый матч {where}"
            if info.get("km") is not None and info["km"] >= 50:
                text += f"; перелёт {info['fromCity']} → {info['toCity']} около {info['km']:,} км".replace(",", " ")
            if info["games7d"] >= 2:
                text += f"; {info['games7d']} {_plural(info['games7d'], 'матч', 'матча', 'матчей')} за последние 7 дней"
            stance = NEUTRAL
            tired = info["restDays"] <= 2 and (info.get("km") or 0) >= 1500
            if side and market in ("win", "handicap") and tired:
                stance = AGAINST if s_ == side else FOR
            points.append(_point(text + ".", stance, "schedule"))
        if len(rest) == 2 and side and market in ("win", "handicap") and abs(rest["home"] - rest["away"]) >= 2:
            fresher = "home" if rest["home"] > rest["away"] else "away"
            points.append(_point(f"У {names[fresher]} на {abs(rest['home'] - rest['away'])} "
                                 f"{_plural(abs(rest['home'] - rest['away']), 'день', 'дня', 'дней')} больше отдыха.",
                                 FOR if fresher == side else AGAINST, "rest_gap"))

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

    # 7. Отдых и нагрузка (сводка поставщика, если есть и своих данных о графике нет)
    fat = card.get("fatigueAndTravel") or {}
    if fat.get("summary") and not sched:
        points.append(_point(f"Отдых: {fat['summary'].rstrip('.')}.", NEUTRAL, "rest"))

    # 7a. Мнения экспертов с сайтов прогнозов (сколько за/против, по цитате с каждой стороны)
    from app.services.experts import leg_points

    points.extend(leg_points(card, leg))

    # 8. Новости из проверки ИИ (только со ссылкой на открытую страницу)
    findings = [f for f in ((leg.get("precheck") or {}).get("findings") or []) if not f.get("stale")]
    news = [f for f in findings if f.get("kind") != "context" and f.get("impact") in ("for", "against")]
    from app.services.pick_check import player_line

    for f in news[:3]:
        # Об игроке — строка из полей (команда, роль в ставке, статус), чтобы было видно, почему «за» или «против»
        text = player_line(f, names, market, sel.get("side"), sport)
        if text is None:
            text = f["statement"].rstrip(".")
            who = names.get(f.get("team") or "")
            if who and who.lower() not in text.lower():
                text = f"{who}: {text}"
        points.append({"kind": "news", "text": f"Новости: {text}.",
                       "stance": FOR if f["impact"] == "for" else AGAINST, "url": f.get("url") or ""})
    # 9. Контекст встречи (дерби, новый тренер, давление, что нужно команде) — из той же проверки ИИ
    for f in [f for f in findings if f.get("kind") == "context"][:2]:
        stance = {"for": FOR, "against": AGAINST}.get(f.get("impact"), NEUTRAL)
        points.append({"kind": "context", "text": f"Контекст: {f['statement'].rstrip('.')}.", "stance": stance,
                       "url": f.get("url") or ""})
    return points


# Доводы, которые сравнивают цифры команд с самой линией ставки (голы/очки против тотала, разница против форы,
# атака и оборона против индивидуального тотала, «обе забивали»). Форма и места в таблице линию не учитывают:
# у форы аутсайдера +15.5 они «против» всегда — поэтому на отбор не влияют.
STAT_KINDS = frozenset({"scoring", "margin", "attack", "defence", "btts"})


def stats_against(points: list[dict[str, str]]) -> list[str]:
    """Статистика команд явно против исхода: есть довод «против» по цифрам против линии и ни одного «за».
    Тогда событие не берётся — текст и ставка не должны спорить (11.12.2026). Возвращает тексты доводов
    «против» (пусто — можно брать)."""
    stat = [p for p in points if p.get("kind") in STAT_KINDS]
    if any(p["stance"] == FOR for p in stat):
        return []
    return [p["text"] for p in stat if p["stance"] == AGAINST]


def sync_sharp(match: Any, leg: dict[str, Any], now: Any = None) -> None:
    """Сравнение с честной ценой (Pinnacle) — по текущему кэфу события у конторы экспресса. Свежая оценка в
    карточке — вероятность и честный кэф обновляются; свежей нет — прежняя оценка остаётся с датой (stale),
    а отклонение пересчитывается к новому кэфу (11.12.2026: кэф 1.49 → 1.72, а в обосновании оставалось −3,4%)."""
    from app.services.sharp import fair_prob

    sel = leg.get("selection") or {}
    line = sel.get("line")
    fp = None
    try:
        fp = fair_prob(match, sel.get("market"), sel.get("period"), sel.get("side"), line)
    except Exception:  # noqa: BLE001
        fp = None
    old = leg.get("sharp")
    odds = float(leg.get("odds") or 0)
    if fp is not None:
        p_, book = fp
        fetched = ((match.payload or {}).get("sharp") or {}).get("fetchedAt")
        leg["sharp"] = {"book": book, "probabilityPct": round(p_ * 100, 1), "fairOdds": round(1 / p_, 2),
                        "edgePct": round((odds * p_ - 1) * 100, 1), "fetchedAt": fetched}
    elif old and old.get("probabilityPct"):
        p_ = old["probabilityPct"] / 100
        leg["sharp"] = {**old, "edgePct": round((odds * p_ - 1) * 100, 1), "stale": True,
                        "fetchedAt": old.get("fetchedAt") or ((match.payload or {}).get("sharp") or {}).get("fetchedAt")}


def attach(db: Any, legs: list[dict[str, Any]]) -> None:
    """Обоснование каждого события по актуальной карточке матча (на месте), с отдыхом и перелётами."""
    from datetime import timezone

    from app.models import Match
    from app.services import travel

    for leg in legs:
        m = db.get(Match, leg.get("matchId")) if leg.get("matchId") else None
        if m is None:
            continue
        sync_sharp(m, leg)
        sched = None
        try:
            start = m.start_time if m.start_time.tzinfo else m.start_time.replace(tzinfo=timezone.utc)
            if getattr(m, "sport", None) != "tennis":
                sched = travel.schedule(db, m.payload or {}, m.sport, start)
        except Exception:  # noqa: BLE001 — график не должен ломать обоснование
            sched = None
        leg["rationale"] = build(m.payload or {}, leg, sched)
