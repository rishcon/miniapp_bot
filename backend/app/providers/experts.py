"""Прогнозы экспертов и капперов с открытых страниц сайтов (этап 2 ТЗ, раздел 7).

Пять сайтов (форматы сверены по HAR пользователя 08.12.2026 и проверочным запросам с сервера без cookie):
• bookmaker-ratings.ru — JSON `/api/gateway/forecasts/?filter[period]=future` (автор, роль, победы/поражения,
  ставка «ТМ (3,5)», полный текст);
• stavka.tv — JSON `/api/v2/predictions/filter?predictorTypes[]=expert` (тип ставки кодом: one_x_two/w1,
  total_over/3_5…);
• legalbet.kz — HTML `/tips/` и `/_ajax/forecasts/?type=tips-list-v2` (1–2 ставки на прогноз, «+/=/−», ROI);
• prognozist.ru — HTML `/today/` и `/engine/ajax/posthistory.php` (рынок и ставка текстом, ROI, рейтинг);
• vprognoze.kz — JSON с HTML `/engine/ajax/controller.php?mod=fc_getforecasts_navigation` (ставка «ИТБ2 (1.5)»,
  доля банка, прибыль за месяц).

Разбор — без внешних библиотек (регулярные выражения по классам разметки); ставка переводится в рынки SPORTIQ
(`parse_pick`), непереводимая (угловые, карточки, точный счёт, комбинации) хранится только текстом.
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterator

import httpx

log = logging.getLogger(__name__)
PROVIDER = "experts"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
MSK = timezone(timedelta(hours=3))
ALMATY = timezone(timedelta(hours=5))
SITES = ("bookmaker-ratings", "stavka", "legalbet", "prognozist", "vprognoze", "betmatchpoint")
SITE_NAMES = {"bookmaker-ratings": "Рейтинг Букмекеров", "stavka": "Ставка ТВ", "legalbet": "Legalbet",
              "prognozist": "Прогнозист", "vprognoze": "Впрогнозе", "betmatchpoint": "BetMatchPoint"}
MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9,
          "окт": 10, "ноя": 11, "дек": 12}


class ExpertsBlocked(RuntimeError):
    """Сайт ответил отказом доступа (401/403/429) — до конца цикла к нему не обращаемся."""


@dataclass
class Tip:
    site: str
    external_id: str
    sport: str | None
    home: str
    away: str
    start: datetime | None
    pick_raw: str
    odds: Decimal | None = None
    market_raw: str = ""
    author: str = ""
    author_role: str = ""
    author_stats: dict[str, Any] = field(default_factory=dict)
    tournament: str = ""
    text: str = ""
    url: str = ""
    published_at: datetime | None = None
    selection: dict[str, Any] | None = None  # заполняет parse_pick


# --- общие помощники ---------------------------------------------------------------------------------------


def clean(s: str | None) -> str:
    """HTML → текст в одну строку."""
    if not s:
        return ""
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>", "\n", s, flags=re.I)
    s = html_lib.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\s*\n\s*", "\n", s)).strip()


def _num(s: Any) -> Decimal | None:
    try:
        d = Decimal(str(s).strip().replace(",", ".").replace("−", "-"))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _unix(v: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(v), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _near_year(day: int, month: int, hh: int, mm: int, tz: timezone, now: datetime) -> datetime | None:
    """Дата без года («12 декабря, 03:00») — год, при котором дата ближе всего к now."""
    best = None
    for year in (now.year - 1, now.year, now.year + 1):
        try:
            dt = datetime(year, month, day, hh, mm, tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            continue
        if best is None or abs((dt - now).total_seconds()) < abs((best - now).total_seconds()):
            best = dt
    return best


def ru_date(text: str, tz: timezone, now: datetime) -> datetime | None:
    """«12 декабря, 03:00 (+05)», «08 дек 20:45» → UTC. Явный сдвиг «(+05)» важнее tz."""
    m = re.search(r"(\d{1,2})\s+([а-яё]+)\.?,?\s+(\d{1,2}):(\d{2})", text.lower())
    if not m:
        return None
    month = MONTHS.get(m.group(2)[:3])
    if month is None:
        return None
    off = re.search(r"\(([+-])(\d{2})(?::?(\d{2}))?\)", text)
    if off:
        sign = 1 if off.group(1) == "+" else -1
        tz = timezone(sign * timedelta(hours=int(off.group(2)), minutes=int(off.group(3) or 0)))
    return _near_year(int(m.group(1)), month, int(m.group(3)), int(m.group(4)), tz, now)


def split_teams(text: str) -> tuple[str, str] | None:
    parts = re.split(r"\s+[—–-]\s+", clean(text), maxsplit=1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0].strip(), parts[1].strip()


SPORT_WORDS = {
    "football": "football", "soccer": "football", "футбол": "football",
    "hockey": "hockey", "ice-hockey": "hockey", "хоккей": "hockey",
    "basketball": "basketball", "баскетбол": "basketball",
    "tennis": "tennis", "теннис": "tennis",
    "volleyball": "volleyball", "волейбол": "volleyball",
}


def sport_of(word: str | None) -> str | None:
    return SPORT_WORDS.get((word or "").strip().lower())


def _blocks(html: str, marker: str) -> list[str]:
    """Куски разметки, начинающиеся с маркера (класса карточки прогноза)."""
    idx = [m.start() for m in re.finditer(re.escape(marker), html)]
    return [html[a:b] for a, b in zip(idx, idx[1:] + [len(html)])]


def _cls(block: str, cls: str, tag: str = r"[a-z0-9]+") -> list[str]:
    """Содержимое элементов с классом cls (без вложенных одноимённых тегов — для мелких полей достаточно)."""
    out = []
    for m in re.finditer(rf'<({tag})\b[^>]*class="(?:[^"]*\s)?{re.escape(cls)}(?:\s[^"]*)?"[^>]*>', block):
        name = m.group(1)
        end = block.find(f"</{name}>", m.end())
        if end < 0:
            continue
        inner = block[m.end():end]
        # вложенные одноимённые теги: расширяем до парного закрывающего
        depth = len(re.findall(rf"<{name}\b", inner))
        while depth and end >= 0:
            nxt = block.find(f"</{name}>", end + 1)
            if nxt < 0:
                break
            inner = block[m.end():nxt]
            end = nxt
            depth = len(re.findall(rf"<{name}\b", inner)) - (inner.count(f"</{name}>"))
        out.append(inner)
    return out


def _first(block: str, cls: str) -> str:
    found = _cls(block, cls)
    return clean(found[0]) if found else ""


# --- перевод ставки в рынки SPORTIQ --------------------------------------------------------------------------

_NUM = r"([+-]?\d+(?:[.,]\d+)?)"


def _tokens(name: str) -> list[str]:
    return [t for t in re.findall(r"[a-zа-яё0-9]+", name.lower().replace("ё", "е")) if len(t) >= 3]


def _hits(text: str, team: str) -> int:
    """Сколько слов названия команды упомянуто в тексте ставки (с учётом падежей: «Победа Дмитрия Бивола»)."""
    low = text.lower().replace("ё", "е")
    toks = [t for t in _tokens(team) if len(t) >= 4]
    n = sum(1 for t in toks if t[: max(4, len(t) - 2)] in low)
    return n + (2 if team.lower().replace("ё", "е") in low else 0)


def _team_side(text: str, home: str, away: str) -> str | None:
    h, a = _hits(text, home), _hits(text, away)
    if h > a:
        return "home"
    if a > h:
        return "away"
    return None


def default_period(sport: str | None, market: str, line: Decimal | None) -> str:
    if sport in ("football", "hockey"):
        return "regular_time"
    if sport == "volleyball":
        return "match_points" if market in ("total", "handicap") and line is not None and abs(line) > 10 else "match"
    if sport == "tennis":
        return "match_games" if market in ("total", "handicap") and line is not None and abs(line) > 5.5 else "match"
    return "match"


def _sel(sport: str | None, market: str, side: str, line: Decimal | None = None, period: str | None = None) -> dict[str, Any]:
    return {"market": market, "period": period or default_period(sport, market, line), "side": side,
            "line": str(line.normalize()) if line is not None else None}


_EXCLUDE = re.compile(
    r"углов|карточ|точн|тайм|период|четверт|\d\s*-?\s*(й|я|ом|ой)\s*(сет|парти)|раунд|полный бой|"
    r"\bи\b|\s\+\s|экспресс|\bчет\b|нечет|фол|удар|офсайд|пенальти|автогол|минут|разниц|в\s*\d+\s*-\s*\d+")


def parse_pick(raw: str, home: str, away: str, sport: str | None, market_raw: str = "") -> dict[str, Any] | None:
    """«П1», «ТМ (3,5)», «ИТБ2 (1.5)», «Ф1 (-1.5)», «1Х», «Обе забьют — да», «Тотал (2.5) Б», «Победа 1»,
    «Победа Бивола», «Университарио (победа)», «Победа с учетом форы Галатасарай (0)», «Тотал голов (Сахалин)
    Меньше 6» → {market, period, side, line}. None — ставку не перевести (угловые, карточки, точный счёт,
    комбинации, таймы, периоды)."""
    text = f"{market_raw} {raw}".strip()
    low = text.lower().replace("ё", "е").replace("х", "x").replace(",", ".").replace("−", "-").replace("–", "-").replace("—", "-")
    low = re.sub(r"\s+", " ", low).strip()
    if not low or _EXCLUDE.search(low):
        return None
    with_ot = bool(re.search(r"\bот\b|овертайм|включая|\(от\)", low))
    period = "match" if with_ot and sport in ("hockey", "football") else None
    if "по геймам" in low:
        period = "match_games"
    elif re.search(r"по (партиям|сетам)", low):
        period = "match"
    elif "по очкам" in low and sport == "volleyball":
        period = "match_points"
    side_by_name = _team_side(text, home, away)
    # компактные обозначения
    m = re.fullmatch(r"(?:п|w|победа)\s*([12])(?:\s*\(?(?:с\s*)?от\)?)?", low)
    if m:
        return _sel(sport, "win", "home" if m.group(1) == "1" else "away", period=period)
    if re.fullmatch(r"(?:результат матча\s*)?(x|ничья)", low):
        return _sel(sport, "win", "draw")
    m = re.fullmatch(r"(1x|x1|x2|2x|12)", low)
    if m:
        return _sel(sport, "double", {"1x": "home_draw", "x1": "home_draw", "x2": "draw_away", "2x": "draw_away",
                                      "12": "home_away"}[m.group(1)])
    # индивидуальный тотал: «ИТБ2 (1.5)», «ИТ2М 3», «Индивидуальный тотал 1 Больше (2)», «Инд. тотал Аль-Ахли больше 2»,
    # «Тотал голов (Сахалин) Меньше 6»
    m = (re.search(r"\bит\s*([бм])\s*([12])\s*\(?\s*" + _NUM, low)
         or re.search(r"\bит\s*([12])\s*([бм])\s*\(?\s*" + _NUM, low))
    if m:
        a, b, v = m.groups()
        team, dirn = (b, a) if a in "бм" else (a, b)
        return _sel(sport, "individual_total", ("home" if team == "1" else "away") + ("_over" if dirn == "б" else "_under"),
                    _num(v), period)
    m = re.search(r"(?:индивидуальный|инд\.?)\s*тотал\s*([12])\s*(больше|меньше|б|м)\s*\(?\s*" + _NUM, low)
    if m:
        team, dirn, v = m.groups()
        return _sel(sport, "individual_total", ("home" if team == "1" else "away") + ("_over" if dirn[0] == "б" else "_under"),
                    _num(v), period)
    m = re.search(r"(?:индивидуальный|инд\.?)\s*тотал\b.*?(больше|меньше)\s*\(?\s*" + _NUM, low) or \
        re.search(r"тотал[^(]*\([^)0-9]+\)\s*(больше|меньше)\s*\(?\s*" + _NUM, low)
    if m:
        if side_by_name is None:
            return None
        dirn, v = m.groups()
        return _sel(sport, "individual_total", side_by_name + ("_over" if dirn == "больше" else "_under"), _num(v), period)
    m = re.search(r"забьет\W*(да|нет)\b", low)
    if m and "обе" not in low:
        if side_by_name is None:
            return None
        return _sel(sport, "individual_total", side_by_name + ("_over" if m.group(1) == "да" else "_under"), Decimal("0.5"), period)
    # тотал: «ТМ (3,5)», «ТБ 2,5», «Тотал больше 8,5», «Тотал (2.5) Б», «Тотал голов Больше 2.5», «Тотал по геймам меньше (21.5)»
    m = (re.search(r"\bт\s*([бм])\s*\(?\s*" + _NUM, low)
         or re.search(r"тотал[^0-9(]*?(больше|меньше)\s*\(?\s*" + _NUM, low))
    if m:
        dirn, v = m.groups()
        return _sel(sport, "total", "over" if dirn[0] == "б" else "under", _num(v), period)
    m = re.search(r"тотал[^0-9(]*\(\s*" + _NUM + r"\s*\)\s*(б|м|больше|меньше)\b", low)
    if m:
        v, dirn = m.groups()
        return _sel(sport, "total", "over" if dirn[0] == "б" else "under", _num(v), period)
    # фора: «Ф1 (-1.5)», «Фора 1 (-1)», «ФОРА2 (+2.5)», «ФОРА1 по геймам (-1.5)»
    m = (re.search(r"\bф\s*([12])\s*\(?\s*" + _NUM, low)
         or re.search(r"фора\s*([12])\b[^0-9(+-]*\(?\s*" + _NUM, low))
    if m:
        team, v = m.groups()
        return _sel(sport, "handicap", "home" if team == "1" else "away", _num(v), period)
    m = re.search(r"обе\s*(?:команды\s*)?забьют\W*(да|нет)?|\bоз\W*(да|нет)\b", low)
    if m:
        ans = m.group(1) or m.group(2) or "да"
        return _sel(sport, "btts", "yes" if ans == "да" else "no")
    # словами, с названием команды
    side = side_by_name
    if side is None:
        return None
    if re.search(r"\bфор(а|ы|ой|у)\b", low):
        nums = re.findall(r"\(\s*" + _NUM + r"\s*\)", low) or re.findall(_NUM + r"\s*$", low)
        line = _num(nums[-1]) if nums else None
        return _sel(sport, "handicap", side, line, period) if line is not None else None
    if re.search(r"или ничья|не проиграет|двойной шанс", low):
        return _sel(sport, "double", "home_draw" if side == "home" else "draw_away")
    if re.search(r"основное время", low) and sport in ("hockey", "basketball"):
        period = "regular_time"
    if re.search(r"побед|выигра|результат|исход|\bп[12]\b", low):
        return _sel(sport, "win", side, period=period)
    return None


STAVKA_TYPES = {"total_over": ("total", "over"), "total_under": ("total", "under"),
                "total_t1_over": ("individual_total", "home_over"), "total_t1_under": ("individual_total", "home_under"),
                "total_t2_over": ("individual_total", "away_over"), "total_t2_under": ("individual_total", "away_under"),
                "handicap1": ("handicap", "home"), "handicap2": ("handicap", "away")}


def stavka_selection(kind: str, outcome: str, sport: str | None) -> dict[str, Any] | None:
    outcome = str(outcome)
    if kind in ("one_x_two", "one_two"):
        side = {"w1": "home", "w2": "away", "x": "draw"}.get(outcome)
        if side is None:
            return None
        period = "match" if kind == "one_two" and sport in ("hockey", "football") else None
        return _sel(sport, "win", side, period=period)
    if kind == "double_chance":
        side = {"x1": "home_draw", "1x": "home_draw", "x2": "draw_away", "2x": "draw_away", "12": "home_away"}.get(outcome)
        return _sel(sport, "double", side) if side else None
    if kind == "both_to_score" and outcome in ("yes", "no"):
        return _sel(sport, "btts", outcome)
    if kind in STAVKA_TYPES:
        line = _num(outcome.replace("_", "."))
        if line is None:
            return None
        market, side = STAVKA_TYPES[kind]
        return _sel(sport, market, side, line)
    return None


# --- разбор сайтов --------------------------------------------------------------------------------------------


def parse_bookmaker_ratings(data: dict[str, Any]) -> list[Tip]:
    tips = []
    for p in data.get("data") or []:
        if (p.get("events_count") or 1) != 1 or not p.get("bet"):
            continue  # экспрессы автора не берём
        head = (p.get("title") or "").split(":")[0]
        teams = split_teams(head) or split_teams(p.get("event_title") or "")
        if not teams:
            continue
        a = p.get("author") or {}
        st = a.get("short_stats") or {}
        sport = sport_of(((p.get("sport_types") or [{}])[0] or {}).get("api_name"))
        text = clean(" ".join(_br_text(n) for n in p.get("content") or []))
        tips.append(Tip(
            site="bookmaker-ratings", external_id=str(p["id"]), sport=sport, home=teams[0], away=teams[1],
            start=_unix(p.get("event_date")), pick_raw=str(p["bet"]).strip(), market_raw=p.get("bet_description") or "",
            author=" ".join(x for x in (a.get("first_name"), a.get("last_name")) if x).strip(),
            author_role=a.get("forecaster_role") or "",
            author_stats={k: st.get(k) for k in ("wins", "losses", "returns") if st.get(k) is not None},
            tournament=p.get("tournament_title") or "", text=text,
            url=p.get("canonical") or "", published_at=_unix(p.get("published_at"))))
    return tips


def _br_text(node: Any) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text") or ""
        inner = " ".join(_br_text(c) for c in node.get("child_nodes") or [])
        return inner + ("\n" if node.get("type") in ("p", "h2", "h3", "li") else "")
    return ""


def parse_stavka(data: dict[str, Any]) -> list[Tip]:
    tips = []
    for p in data.get("data") or []:
        m = p.get("match") or {}
        teams = m.get("teams") or {}
        home, away = (teams.get("home") or {}).get("name"), (teams.get("away") or {}).get("name")
        if not home or not away:
            continue
        sport = sport_of(m.get("sportSlug"))
        who = p.get("predictor") or {}
        tips.append(Tip(
            site="stavka", external_id=str(p["id"]), sport=sport, home=home, away=away, start=_iso(m.get("matchDate")),
            pick_raw=f"{p.get('type')}:{p.get('outcome')}", odds=_num(p.get("rate")),
            author=(who.get("username") or "").strip(), author_role=p.get("predictorType") or "",
            tournament=((m.get("league") or {}).get("name") or ""), text=clean(p.get("comment") or ""),
            url=f"https://stavka.tv/predictions/{p.get('slug')}" if p.get("slug") else "",
            published_at=_iso(p.get("createdAt")),
            selection=stavka_selection(str(p.get("type")), str(p.get("outcome")), sport)))
    return tips


LEGALBET_ICONS = {"football": "football", "football-gates": "football", "hockey": "hockey", "basketball": "basketball", "tennis": "tennis",
                  "volleyball": "volleyball"}


def parse_legalbet(html: str, now: datetime) -> list[Tip]:
    tips = []
    for block in _blocks(html, 'class="exp-forecast exp-forecast'):
        teams = split_teams(re.sub(r"^Прогноз на (матч|бой|игру)\s+", "", _first(block, "round-logo-teams__teams")))
        if not teams:
            continue
        icon = re.search(r'exp-forecast__header-icon">\s*<div class="icon icon-([a-z-]+)', block)
        sport = LEGALBET_ICONS.get(icon.group(1)) if icon else None
        link = (re.search(r'class="round-logo-teams[^"]*"\s+href="([^"]+)"', block)
                or re.search(r'class="exp-forecast__descr-text-wrapper\s*"\s+href="([^"]+)"', block))
        url = ("https://legalbet.kz" + link.group(1)) if link and link.group(1).startswith("/") else (link.group(1) if link else "")
        role = re.search(r'class="icon-user-role ([a-z-]+)"', block)
        nums = re.findall(r"icon-(plus|equals|minus)[^<]*</span>\s*([0-9]+)", block)
        stats: dict[str, Any] = {{"plus": "wins", "equals": "returns", "minus": "losses"}[k]: int(v) for k, v in nums}
        roi = re.search(r"ROI\s*</span>\s*<span[^>]*>\s*([+-]?[0-9.,]+)%", block)
        if roi:
            stats["roi"] = float(roi.group(1).replace(",", "."))
        author = _first(block, "exp-forecast__header-title")
        text = re.sub(r"\s*Читать прогноз\s*$", "", _first(block, "exp-forecast__descr-text")).rstrip(".… ")
        start = ru_date(_first(block, "round-logo-teams__time"), ALMATY, now)
        times = [clean(x) for x in re.findall(r"<span>([^<]+)</span>", "".join(_cls(block, "exp-forecast__tip-time")))]
        published = ru_date(times[-1], ALMATY, now) if times else None
        key = (link.group(1) if link else f"{teams[0]}-{teams[1]}") + "|" + author
        for i, bet in enumerate(_cls(block, "exp-forecast__bet-container")):
            pick = _first(bet, "exp-forecast__bet-text")
            if not pick:
                continue
            tips.append(Tip(site="legalbet", external_id=f"{key}|{i}"[:120], sport=sport, home=teams[0], away=teams[1],
                            start=start, pick_raw=pick, odds=_num(_first(bet, "exp-forecast__coefs-num")), author=author,
                            author_role=role.group(1) if role else "", author_stats=stats, text=text, url=url,
                            published_at=published))
    return tips


def parse_prognozist(html: str) -> list[Tip]:
    tips = []
    for block in _blocks(html, 'class="forecasts-list__item prognoz_item'):
        name = re.search(r'class="tip-match-link"[^>]*>(.*?)<span', block, re.S)
        teams = split_teams(name.group(1)) if name else None
        if not teams:
            continue
        sport = sport_of((re.search(r'data-sport="([^"]+)"', block) or [None, None])[1])
        start = re.search(r'<time datetime="([^"]+)" class="match_start"', block)
        published = re.search(r'<time class="date" datetime="([^"]+)"', block)
        post = re.search(r'id="news-id-(\d+)"', block)
        roi = re.search(r"ROI:\s*<span[^>]*>\s*([+-]?[0-9.,]+)%", block)
        rating = re.search(r"Рейтинг:\s*<span[^>]*>\s*([+-]?[0-9.,]+)", block)
        stats: dict[str, Any] = {}
        if roi:
            stats["roi"] = float(roi.group(1).replace(",", "."))
        if rating:
            stats["rating"] = float(rating.group(1).replace(",", "."))
        box = _first(block, "forecast-item__box-text")
        link = re.search(r'href="(/mc/[^"#]+#prognoz-[a-z0-9]+)"[^>]*>\s*<i class="fa fa-link"', block)
        text = clean("".join(_cls(block, "forecast-item__text")))
        tips.append(Tip(site="prognozist", external_id=post.group(1) if post else f"{teams[0]}-{teams[1]}", sport=sport,
                        home=teams[0], away=teams[1], start=_iso(start.group(1)) if start else None, pick_raw=box,
                        odds=_num(_first(block, "forecast-item__box-rate")), author=_first(block, "forecast-item__author-name"),
                        author_stats=stats, text=text, url=("https://prognozist.ru" + link.group(1)) if link else "",
                        published_at=_iso(published.group(1)) if published else None))
    return tips


def prognozist_last_date(html: str) -> int | None:
    """Время публикации последнего прогноза на странице — продолжение ленты (posthistory.php)."""
    found = re.findall(r'<time class="date" datetime="([^"]+)"', html)
    dt = _iso(found[-1]) if found else None
    return int(dt.timestamp()) if dt else None


def parse_vprognoze(data: dict[str, Any], now: datetime) -> list[Tip]:
    html = data.get("data") or ""
    tips = []
    for block in _blocks(html, 'class="v3-forecast-card v3-js-text-toggle'):
        teams = split_teams(_first(block, "v3-forecast-card-commands"))
        if not teams:
            continue
        url = (re.search(r'class="v3-forecast-card-a"', block) and re.search(r'<a href="([^"]+)" class="v3-forecast-card-a"', block))
        url_s = url.group(1) if url else ""
        sp = re.search(r"/forecast/([a-z-]+)/", url_s)
        fid = re.search(r"/(\d+)-[^/]*\.html", url_s)
        date = _first(block, "v3-forecast-card-date")
        bets = [clean(x) for x in _cls(block, "v3-forecast-card-bets__item")]
        odds = _num(bets[0]) if bets else None
        pick = bets[1] if len(bets) > 1 else ""
        profit = re.search(r"\(([+-]?[0-9.,]+)%\)", _first(block, "v3-forecast-author-bank__profit") or "")
        published = re.search(r'class="v3-forecast-author-date" datetime="([^"]+)"', block)
        tour = re.search(r'v3-forecast-card-commands" data-tooltip="([^"]+)"', block)
        if not pick:
            continue
        tips.append(Tip(site="vprognoze", external_id=fid.group(1) if fid else url_s[-60:], sport=sport_of(sp.group(1) if sp else None),
                        home=teams[0], away=teams[1], start=ru_date(date, MSK, now), pick_raw=pick, odds=odds,
                        author=_first(block, "v3-forecast-author-name"),
                        author_stats={"monthProfitPct": float(profit.group(1).replace(",", "."))} if profit else {},
                        tournament=html_lib.unescape(tour.group(1)) if tour else "",
                        text=clean("".join(_cls(block, "v3-forecast-card-description__text"))), url=url_s,
                        published_at=_iso(published.group(1)) if published else None))
    return tips


# --- сеть -------------------------------------------------------------------------------------------------------


# --- BetMatchPoint (модель на коэффициентах; данные приложения из Supabase, ключ — из их config.js) ---------------

BMP_APP = "https://app.betmatchpoint.com"
BMP_MIN_P = 0.5  # без value-ставки берём исход модели, только если он вероятнее 50%
BMP_FOOTBALL_KEYS = {"1X2:1": ("win", "home", None), "1X2:X": ("win", "draw", None), "1X2:2": ("win", "away", None),
                     "OU_2.5:over": ("total", "over", "2.5"), "OU_2.5:under": ("total", "under", "2.5"),
                     "OU_3.5:over": ("total", "over", "3.5"), "OU_3.5:under": ("total", "under", "3.5"),
                     "OU_4.5:under": ("total", "under", "4.5"), "OU_1.5:over": ("total", "over", "1.5")}
BMP_SIDE = {"h": "home", "a": "away", "d": "draw"}
BMP_SPORT = {"hockey": "hockey", "volley": "volleyball"}


def bmp_config(js: str) -> tuple[str, str] | None:
    """Адрес Supabase и публичный ключ из config.js приложения (в коде ключ не хранится)."""
    url = re.search(r"https://[a-z0-9]+\.supabase\.co", js)
    key = re.search(r"sb_publishable_[A-Za-z0-9_-]+", js) or re.search(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", js)
    return (url.group(), key.group()) if url and key else None


def _bmp_pick_text(market: str, side: str, line: str | None) -> str:
    if market == "total":
        return f"Тотал {'больше' if side == 'over' else 'меньше'} {line}"
    return {"home": "П1", "draw": "Ничья", "away": "П2"}[side]


def _bmp_note(notes: list[dict[str, Any]]) -> str:
    out = []
    for n in notes:
        i18n = n.get("note_i18n")
        if isinstance(i18n, str):
            try:
                i18n = json.loads(i18n)
            except ValueError:
                i18n = {}
        text = (i18n or {}).get("ru") or (i18n or {}).get("en") or n.get("note") or ""
        if text:
            out.append(clean(text))
    return " ".join(out)


def parse_bmp_football(matches: list[dict[str, Any]], preds: list[dict[str, Any]],
                       notes: list[dict[str, Any]]) -> list[Tip]:
    """Один прогноз на матч: value-ставка модели (вероятнее, чем по лучшему кэфу), иначе самый вероятный исход 1X2 (>50%)."""
    by_match: dict[int, list[dict[str, Any]]] = {}
    for p in preds:
        if p.get("market_key") in BMP_FOOTBALL_KEYS and p.get("probability") is not None:
            by_match.setdefault(p["match_id"], []).append(p)
    tips = []
    for m in matches:
        if m.get("status") not in (None, "scheduled", "not_started", "NS", "upcoming"):
            continue
        rows = by_match.get(m["id"]) or []
        value = [p for p in rows if p.get("is_value")]
        main = [p for p in rows if p["market_key"].startswith("1X2:") and p["probability"] > BMP_MIN_P]
        pick = max(value, key=lambda p: p.get("edge") or 0) if value else (max(main, key=lambda p: p["probability"]) if main else None)
        if pick is None:
            continue
        market, side, line = BMP_FOOTBALL_KEYS[pick["market_key"]]
        home, away = (m.get("home") or {}).get("name"), (m.get("away") or {}).get("name")
        if not home or not away:
            continue
        kind = "value-ставка" if pick.get("is_value") else "самый вероятный исход"
        text = (f"Модель BetMatchPoint ({kind}): вероятность {pick['probability'] * 100:.0f}%, честный кэф "
                f"{pick.get('fair_odds') or '—'}, лучший кэф {pick.get('best_price') or '—'}.")
        extra = _bmp_note([n for n in notes if n.get("match_id") == m["id"]])
        tips.append(Tip(site="betmatchpoint", external_id=f"fb-{m['id']}-{pick['market_key']}", sport="football",
                        home=home, away=away, start=_iso(m.get("kickoff")),
                        pick_raw=_bmp_pick_text(market, side, line), odds=_num(pick.get("best_price")),
                        author="BetMatchPoint", author_role="model", tournament=(m.get("league") or {}).get("name") or "",
                        text=(text + (" " + extra if extra else ""))[:4000], url=BMP_APP,
                        selection=_sel("football", market, side, Decimal(line) if line else None)))
    return tips


def parse_bmp_events(rows: list[dict[str, Any]], sport: str) -> list[Tip]:
    """Хоккей, волейбол, баскетбол: value-исход победителя, иначе фаворит модели (>50%)."""
    tips = []
    for ev in rows:
        if ev.get("status") not in (None, "scheduled", "not_started", "NS", "upcoming"):
            continue
        mk = ev.get("markets")
        if isinstance(mk, str):
            try:
                mk = json.loads(mk)
            except ValueError:
                continue
        if not isinstance(mk, dict):
            continue
        win = mk.get("win") or {}
        val = mk.get("val") or {}
        if val.get("k") in BMP_SIDE:
            k, p, price, kind = val["k"], val.get("p"), val.get("price"), "value-ставка"
        elif win:
            k, p = max(win.items(), key=lambda x: x[1] or 0)
            price, kind = (mk.get("best") or {}).get(k), "самый вероятный исход"
            if (p or 0) <= BMP_MIN_P:
                continue
        else:
            continue
        side = BMP_SIDE[k]
        if side == "draw" and sport != "hockey":
            continue
        start = _iso(ev.get("start_at") or ev.get("tipoff"))
        text = f"Модель BetMatchPoint ({kind}): вероятность {float(p or 0) * 100:.0f}%, лучший кэф {price or '—'}."
        tips.append(Tip(site="betmatchpoint", external_id=f"{sport}-{ev['id']}-{side}", sport=sport,
                        home=ev.get("home") or "", away=ev.get("away") or "", start=start,
                        pick_raw=_bmp_pick_text("win", side, None), odds=_num(price), author="BetMatchPoint",
                        author_role="model", tournament=ev.get("comp_name") or (ev.get("league") or "").upper(),
                        text=text, url=BMP_APP, selection=_sel(sport, "win", side)))
    return tips


class ExpertsClient:
    """Обычные запросы без cookie, пауза между запросами, лимит на цикл, стоп по сайту после отказа доступа."""

    def __init__(self, interval_sec: float = 2.0, max_requests: int = 30, transport: httpx.BaseTransport | None = None,
                 sleep: Any = time.sleep) -> None:
        self.http = httpx.Client(headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}, timeout=25,
                                 follow_redirects=True, transport=transport)
        self.interval, self.max_requests, self.requests = interval_sec, max_requests, 0
        self._sleep, self._last = sleep, 0.0

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> "ExpertsClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _get(self, method: str, url: str, **kw: Any) -> httpx.Response:
        if self.requests >= self.max_requests:
            raise ExpertsBudget("лимит запросов цикла")
        wait = self.interval - (time.monotonic() - self._last)
        if wait > 0 and self._last:
            self._sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        r = self.http.request(method, url, **kw)
        if r.status_code in (401, 403, 429):
            raise ExpertsBlocked(f"{url.split('/')[2]}: HTTP {r.status_code}")
        r.raise_for_status()
        return r

    def fetch(self, site: str, now: datetime, pages: int) -> Iterator[Tip]:
        """Прогнозы сайта (первые `pages` страниц ленты)."""
        if site == "bookmaker-ratings":
            for page in range(1, pages + 1):
                data = self._get("GET", "https://bookmaker-ratings.ru/api/gateway/forecasts/",
                                 params={"filter[period]": "future", "sort": "feed", "page": page, "limit": 50}).json()
                yield from parse_bookmaker_ratings(data)
                pg = data.get("pagination") or {}
                if page * (pg.get("limit") or 50) >= (pg.get("total") or 0):
                    break
        elif site == "stavka":
            for page in range(pages):
                data = self._get("GET", "https://stavka.tv/api/v2/predictions/filter",
                                 params={"limit": 50, "offset": page * 50, "sort": "newest", "rateMin": 1, "rateMax": 100,
                                         "predictorTypes[]": "expert"}).json()
                yield from parse_stavka(data)
                if (page + 1) * 50 >= ((data.get("meta") or {}).get("total") or 0):
                    break
        elif site == "legalbet":
            yield from parse_legalbet(self._get("GET", "https://legalbet.kz/tips/").text, now)
            for page in range(2, pages + 1):
                r = self._get("GET", "https://legalbet.kz/_ajax/forecasts/",
                              params={"type": "tips-list-v2", "page": page, "limit": 40,
                                      "route": "intell_forecast.list.firstpage", "routeParams": "[]"},
                              headers={"X-Requested-With": "XMLHttpRequest", "Referer": "https://legalbet.kz/tips/"})
                data = r.json()
                yield from parse_legalbet(data.get("html") or "", now)
                if data.get("done"):
                    break
        elif site == "prognozist":
            html = self._get("GET", "https://prognozist.ru/today/").text
            yield from parse_prognozist(html)
            last = prognozist_last_date(html)
            for page in range(1, pages):
                if last is None:
                    break
                filters = {"type": {}, "author": {}, "content": {}, "roi_over": {}, "roi_under": {}, "rate_over": None,
                           "rate_under": None, "date_filter": "today", "sort": "post_date"}
                r = self._get("POST", "https://prognozist.ru/engine/ajax/posthistory.php",
                              data={"action": "GeneratePost", "last_post_date": last, "user_page": "", "allow_cat": "forecast",
                                    "allow_sport": 0, "allow_sport_league": 0, "is_main_page": 0, "plus_posts": 0,
                                    "is_feed": 0, "page_num": page - 1, "filters": json.dumps(filters, separators=(",", ":")),
                                    "use_default_page": 0, "skin": "d"},
                              headers={"X-Requested-With": "XMLHttpRequest", "Referer": "https://prognozist.ru/today/"})
                data = r.json()
                chunk = data.get("content") or ""
                yield from parse_prognozist(chunk)
                last = int(data["last_post_date"]) if str(data.get("last_post_date") or "").isdigit() else prognozist_last_date(chunk)
                if data.get("hide_show_btn") or not chunk:
                    break
        elif site == "betmatchpoint":
            yield from self._betmatchpoint(now)
        elif site == "vprognoze":
            for page in range(1, pages + 1):
                data = self._get("GET", "https://vprognoze.kz/engine/ajax/controller.php",
                                 params={"mod": "fc_getforecasts_navigation", "category": "/forecast/", "cat": "all",
                                         "page": page},
                                 headers={"Referer": "https://vprognoze.kz/forecast/"}).json()
                yield from parse_vprognoze(data, now)


    def _betmatchpoint(self, now: datetime) -> Iterator[Tip]:
        cfg = bmp_config(self._get("GET", f"{BMP_APP}/config.js").text)
        if cfg is None:
            raise ValueError("BetMatchPoint: не найден адрес или ключ в config.js")
        base, key = cfg
        hdr = {"apikey": key, "Authorization": f"Bearer {key}", "Origin": BMP_APP, "Referer": BMP_APP + "/",
               "Accept-Profile": "public"}
        frm, to = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), (now + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def rest(table: str, params: list[tuple[str, str]]) -> list[dict[str, Any]]:
            data = self._get("GET", f"{base}/rest/v1/{table}", params=params, headers=hdr).json()
            return data if isinstance(data, list) else []

        matches = rest("matches", [("select", "id,kickoff,status,league:leagues(code,name),"
                                              "home:teams!matches_home_team_id_fkey(id,name),away:teams!matches_away_team_id_fkey(id,name)"),
                                   ("kickoff", f"gte.{frm}"), ("kickoff", f"lt.{to}"), ("order", "kickoff.asc")])
        ids = [m["id"] for m in matches]
        preds: list[dict[str, Any]] = []
        notes: list[dict[str, Any]] = []
        for i in range(0, len(ids), 60):
            chunk = ",".join(str(x) for x in ids[i:i + 60])
            preds += rest("v_latest_predictions", [("select", "match_id,market_key,probability,fair_odds,best_price,edge,is_value"),
                                                   ("match_id", f"in.({chunk})"),
                                                   ("market_key", "in.(" + ",".join(BMP_FOOTBALL_KEYS) + ")")])
            notes += rest("team_context", [("select", "match_id,team_id,note,note_i18n"), ("match_id", f"in.({chunk})"),
                                           ("note", "not.is.null")])
        yield from parse_bmp_football(matches, preds, notes)
        for code, sport in BMP_SPORT.items():
            rows = rest("sport_events", [("select", "*"), ("sport", f"eq.{code}"), ("start_at", f"gte.{frm}"),
                                         ("start_at", f"lt.{to}"), ("order", "start_at.asc")])
            yield from parse_bmp_events(rows, sport)
        yield from parse_bmp_events(rest("basket_games", [("select", "*"), ("tipoff", f"gte.{frm}"), ("tipoff", f"lt.{to}"),
                                                          ("order", "tipoff.asc")]), "basketball")


class ExpertsBudget(RuntimeError):
    pass
