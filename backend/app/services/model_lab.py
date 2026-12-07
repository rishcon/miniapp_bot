"""Лаборатория моделей (эксперимент, на рабочий отбор НЕ влияет).

Сравнивает на ОДНИХ И ТЕХ ЖЕ исходах:
  market   — вероятность 1xBet без маржи на начальных коэффициентах (доступна до матча);
  recal    — тот же рынок, перекалиброванный (сдвиг и наклон логарифма шансов) — без новых данных;
  model    — model-v1 (рейтинги по архиву на момент матча);
  blend    — смешивание рынка и model-v1 (как в model_eval);
  stats    — рынок + статистические признаки на момент матча (отдых, плотность графика, форма, разница мячей,
             форма дома/в гостях, очки за игру в сезоне, результативность против линии тотала);
  full     — рынок + model-v1 + признаки;
  closing  — последние коэффициенты 1xBet (справочно: до сборки экспресса их ещё нет).

Разбиение строго по времени (игровой день): обучение < train_end ≤ проверка (подбор регуляризации) < test_start ≤ тест.
Тест используется один раз — для итоговых цифр; параметры по нему не подбираются.

Защита от утечки:
  • признаки и рейтинги считаются проходом по архиву в порядке начала матчей; признаки матча берутся ДО учёта
    его результата; матчи с тем же временем начала учитываются только после всех прогнозов этого времени;
  • последние коэффициенты (почти закрытие линии) в признаки не входят — только как справочная модель и для CLV;
  • котировки Winline.ru исключены: во Flashscore они заморожены (active=false) и выглядели бы «устаревшей ценой»,
    по которой нельзя было поставить, — это завышало итоги бэктеста на последних коэффициентах.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competition
from app.models.football import FootballMatch, OddsOpenLatest
from app.services import model_v1 as mv
from app.services.backtest import _quotes
from app.services.gameday import game_day_iso
from app.services.odds import fair_probabilities

TZ = ZoneInfo("Asia/Almaty")
SPORTS = ("football", "hockey", "basketball", "volleyball")
EXCLUDED_BOOKS = ("Winline.ru",)
LEG_MIN, LEG_MAX = 1.40, 2.10
SCALE = {"football": 1.0, "hockey": 1.0, "basketball": 10.0, "volleyball": 1.0}   # разница счёта
TOT_SCALE = {"football": 1.0, "hockey": 1.0, "basketball": 10.0, "volleyball": 1.0}
LAMBDAS = (0.3, 3.0, 30.0, 300.0)


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _logit(p: float) -> float:
    p = _clip(p, 1e-4, 1 - 1e-4)
    return math.log(p / (1 - p))


def _sig(x: float) -> float:
    if x < -30:
        return 1e-13
    if x > 30:
        return 1 - 1e-13
    return 1 / (1 + math.exp(-x))


# --- признаки на момент матча --------------------------------------------------------------------------

@dataclass
class TeamState:
    last: datetime | None = None
    recent: deque = field(default_factory=lambda: deque(maxlen=10))  # (time, pts_share, gd, total, is_home)
    times: deque = field(default_factory=lambda: deque(maxlen=12))
    season: dict = field(default_factory=lambda: defaultdict(lambda: [0.0, 0]))  # season → [pts_share, games]


def _feat_team(st: TeamState, at: datetime, home: bool, season_key: Any) -> dict[str, float | None]:
    rest = None if st.last is None else (at - st.last).total_seconds() / 86400
    n7 = sum(1 for t in st.times if 0 < (at - t).total_seconds() <= 7 * 86400)
    last5 = list(st.recent)[-5:]
    venue = [r for r in st.recent if r[4] == home][-5:]
    s = st.season.get(season_key)
    return {
        "rest": None if rest is None else min(rest, 14.0),
        "n7": float(n7),
        "form": sum(r[1] for r in last5) / len(last5) if len(last5) >= 3 else None,
        "gd": sum(r[2] for r in last5) / len(last5) if len(last5) >= 3 else None,
        "tot": sum(r[3] for r in last5 if r[3] is not None) / max(1, sum(r[3] is not None for r in last5))
        if sum(r[3] is not None for r in last5) >= 3 else None,
        "venue": sum(r[1] for r in venue) / len(venue) if len(venue) >= 3 else None,
        "ppg": s[0] / s[1] if s and s[1] >= 3 else None,
    }


def _sport_matches(db: Session, sport: str) -> list[FootballMatch]:
    """Тот же отбор матчей, что у model_v1.build_predictions (турниры каталога + матчи вне каталога известных команд)."""
    comps = {c.id for c in db.scalars(select(Competition).where(Competition.sport == sport))}
    allm = list(db.scalars(select(FootballMatch).where(FootballMatch.source == "flashscore",
                                                       FootballMatch.home_team_id.is_not(None),
                                                       FootballMatch.away_team_id.is_not(None))
                           .order_by(FootballMatch.start_time, FootballMatch.id)))
    known = {t for m in allm if m.competition_id in comps for t in (m.home_team_id, m.away_team_id)}
    return [m for m in allm if m.start_time is not None and (m.competition_id in comps
            or (m.competition_id is None and m.home_team_id in known and m.away_team_id in known))]


def point_in_time_features(db: Session, sport: str, wanted: set[int]) -> dict[int, dict[str, dict]]:
    teams: dict[int, TeamState] = defaultdict(TeamState)
    out: dict[int, dict[str, dict]] = {}
    matches = _sport_matches(db, sport)
    i = 0
    while i < len(matches):
        j = i
        t0 = _utc(matches[i].start_time)
        while j < len(matches) and _utc(matches[j].start_time) == t0:
            j += 1
        group = matches[i:j]
        for m in group:  # сначала признаки всех матчей этого времени, потом их результаты
            if m.id in wanted:
                sk = (m.competition_id or m.tournament_name, m.season_id)
                out[m.id] = {"home": _feat_team(teams[m.home_team_id], t0, True, sk),
                             "away": _feat_team(teams[m.away_team_id], t0, False, sk)}
        for m in group:
            if m.status != "finished" or m.home_score is None or m.away_score is None:
                continue
            reg = mv._scores(m, sport)
            hs, as_ = int(m.home_score), int(m.away_score)
            if sport == "football":
                ph = 1.0 if hs > as_ else 0.5 if hs == as_ else 0.0   # доля «очков»: победа 1, ничья ½, поражение 0
            else:
                ph = 1.0 if hs > as_ else 0.0 if hs < as_ else 0.5
            gd = (reg[0] - reg[1]) if reg else (hs - as_)
            tot = (reg[0] + reg[1]) if reg else None
            if sport == "volleyball":
                tot = None  # счёт по партиям; тотал очков не восстанавливается
            sk = (m.competition_id or m.tournament_name, m.season_id)
            for tid, pts, d, home in ((m.home_team_id, ph, gd, True), (m.away_team_id, 1 - ph, -gd, False)):
                st = teams[tid]
                st.recent.append((t0, pts, d, tot, home))
                st.times.append(t0)
                st.last = t0
                s = st.season[sk]
                s[0] += pts
                s[1] += 1
        i = j
    return out


# --- набор исходов --------------------------------------------------------------------------------------

def _book_probs(quotes, book_prefix: str = "1xBet") -> tuple[dict, dict]:
    qs = [q for q in quotes if q.bookmaker.startswith(book_prefix)]
    fair = fair_probabilities(qs)
    return fair, {(q.market, q.period, q.side, q.line): q for q in qs}


def _row_features(sport: str, market: str, side: str, line: float | None, f: dict[str, dict]) -> dict[str, float]:
    h, a = f["home"], f["away"]
    out: dict[str, float] = {}
    if market in ("win", "handicap"):
        s = 1.0 if side == "home" else -1.0

        def diff(k: str, scale: float = 1.0, cap: float = 3.0) -> float:
            if h.get(k) is None or a.get(k) is None:
                return 0.0
            return _clip(s * (h[k] - a[k]) / scale, -cap, cap)

        out["rest"] = diff("rest", 7.0, 1.0)
        out["n7"] = diff("n7", 3.0, 1.0)
        out["form"] = diff("form")
        out["gd"] = diff("gd", SCALE[sport])
        out["venue"] = diff("venue")
        out["ppg"] = diff("ppg")
        out["miss"] = float(any(h.get(k) is None or a.get(k) is None for k in ("form", "ppg")))
    elif market == "total" and line is not None:
        s = 1.0 if side == "over" else -1.0
        tots = [x["tot"] for x in (h, a) if x.get("tot") is not None]
        out["tot"] = _clip(s * (sum(tots) / len(tots) - line) / TOT_SCALE[sport], -3, 3) if len(tots) == 2 else 0.0
        out["n7sum"] = _clip(s * ((h["n7"] + a["n7"]) - 2.0) / 3.0, -2, 2)
        out["miss"] = float(len(tots) < 2)
    return out


WIN_FEATS = ("rest", "n7", "form", "gd", "venue", "ppg", "miss")
TOT_FEATS = ("tot", "n7sum", "miss")


def collect(db: Session, since: date, until: date | None = None) -> list[dict[str, Any]]:
    start = datetime.combine(since, time(0), TZ).astimezone(timezone.utc)
    end = datetime.combine(until, time(0), TZ).astimezone(timezone.utc) if until else datetime.now(timezone.utc)
    out: list[dict[str, Any]] = []
    for sport in SPORTS:
        comps = {c.id for c in db.scalars(select(Competition).where(Competition.sport == sport, Competition.enabled.is_(True)))}
        fms = [fm for fm in db.scalars(select(FootballMatch).where(
            FootballMatch.source == "flashscore", FootballMatch.status == "finished",
            FootballMatch.start_time >= start, FootballMatch.start_time < end,
            FootballMatch.id.in_(select(OddsOpenLatest.football_match_id).where(OddsOpenLatest.result.is_not(None)))))
            if fm.competition_id in comps]
        ids = {fm.id for fm in fms}
        preds = mv.build_predictions(db, sport, ids)
        feats = point_in_time_features(db, sport, ids)
        rows_by: dict[int, list[OddsOpenLatest]] = defaultdict(list)
        idl = sorted(ids)
        for k in range(0, len(idl), 500):
            for r in db.scalars(select(OddsOpenLatest).where(OddsOpenLatest.football_match_id.in_(idl[k:k + 500]))
                                .order_by(OddsOpenLatest.fetched_at.desc(), OddsOpenLatest.id.desc())):
                if r.bookmaker not in EXCLUDED_BOOKS:
                    rows_by[r.football_match_id].append(r)
        for fm in fms:
            st = _utc(fm.start_time)
            q_open, results = _quotes(rows_by[fm.id], sport, "opening", st)
            q_close, _ = _quotes(rows_by[fm.id], sport, "latest", st)
            fo, qo = _book_probs(q_open)
            fc, qc = _book_probs(q_close)
            pred = preds.get(fm.id)
            f = feats.get(fm.id)
            for key, q in qo.items():
                market, period, side, line = key
                if not q.selectable or side == "draw" or market not in ("win", "total", "handicap"):
                    continue
                if line is not None and abs(line) % 1 != 0.5:
                    continue
                res = results.get((q.bookmaker, market, period, side, line))
                po = fo.get((q.bookmaker, market, period, side, line))
                qcl = qc.get(key)
                pc = fc.get((qcl.bookmaker, market, period, side, line)) if qcl else None
                if res not in ("won", "lost") or po is None or pc is None:
                    continue
                pmod = pred.prob(market, period, side, line) if pred else None
                if pmod is not None and not (0.0 < pmod < 1.0):
                    pmod = None
                ln = None if line is None else float(line)
                out.append({
                    "sport": sport, "match": fm.id, "day": game_day_iso(st), "comp": fm.competition_id,
                    "market": market, "period": period, "side": side, "line": ln,
                    "odds_open": float(q.value), "odds_close": float(qcl.value),
                    "p_open": po, "p_close": pc, "pmod": pmod, "y": 1 if res == "won" else 0,
                    "x": _row_features(sport, market, side, ln, f) if f else None,
                })
    return out


# --- логистическая регрессия с L2 (без numpy) ----------------------------------------------------------

def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [bv] for row, bv in zip(a, b)]
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[piv] = m[piv], m[i]
        if abs(m[i][i]) < 1e-12:
            return [0.0] * n
        for r in range(n):
            if r != i and m[r][i] != 0.0:
                fct = m[r][i] / m[i][i]
                m[r] = [x - fct * y for x, y in zip(m[r], m[i])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit_logistic(xs: list[list[float]], ys: list[int], lam: float, prior: list[float], penalize: list[bool],
                 iters: int = 40) -> list[float]:
    """Максимум правдоподобия с L2-штрафом к априорным весам (prior: рынок как есть — вес 1 у logit рынка)."""
    w = prior[:]
    n = len(w)
    for _ in range(iters):
        g = [0.0] * n
        hs = [[0.0] * n for _ in range(n)]
        for x, y in zip(xs, ys):
            p = _sig(sum(wi * xi for wi, xi in zip(w, x)))
            r = y - p
            v = p * (1 - p)
            for i in range(n):
                if x[i] == 0.0:
                    continue
                g[i] += r * x[i]
                vi = v * x[i]
                for j in range(n):
                    if x[j] != 0.0:
                        hs[i][j] += vi * x[j]
        for i in range(n):
            if penalize[i]:
                g[i] -= lam * (w[i] - prior[i])
                hs[i][i] += lam
            else:
                hs[i][i] += 1e-6
        step = _solve(hs, g)
        w = [wi + si for wi, si in zip(w, step)]
        if max(abs(s) for s in step) < 1e-8:
            break
    return w


def design(r: dict[str, Any], kind: str) -> list[float] | None:
    """Вектор признаков модели kind. Отдельные свободный член и наклон для тоталов и «стороны» (победа/фора)."""
    L = _logit(r["p_open"])
    tot = r["market"] == "total"
    base = [0.0 if tot else 1.0, 1.0 if tot else 0.0, L]
    if kind == "recal":  # только перекалибровка рынка (наклон и сдвиг) — без новых данных
        return base
    if kind == "blend":
        if r["pmod"] is None:
            return None
        return base + [_logit(r["pmod"]) - L]
    if kind in ("stats", "full"):
        x = r["x"] or {}
        side = [0.0 if tot else x.get(k, 0.0) for k in WIN_FEATS]
        tots = [x.get(k, 0.0) if tot else 0.0 for k in TOT_FEATS]
        v = base + side + tots
        if kind == "full":
            if r["pmod"] is None:
                return None
            v = v + [_logit(r["pmod"]) - L]
        return v
    return None


def _prior(kind: str, n: int) -> tuple[list[float], list[bool]]:
    prior = [0.0, 0.0, 1.0] + [0.0] * (n - 3)
    penal = [True] * n
    return prior, penal


# --- метрики ------------------------------------------------------------------------------------------

def logloss(ps: Iterable[float], ys: Iterable[int]) -> float:
    ps, ys = list(ps), list(ys)
    return -sum(math.log(_clip(p if y else 1 - p, 1e-9, 1)) for p, y in zip(ps, ys)) / max(1, len(ps))


def brier(ps: Iterable[float], ys: Iterable[int]) -> float:
    ps, ys = list(ps), list(ys)
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / max(1, len(ps))


def calibration(ps: list[float], ys: list[int], bins: int = 10) -> tuple[float, list[dict[str, Any]]]:
    buckets: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for p, y in zip(ps, ys):
        buckets[min(bins - 1, int(p * bins))].append((p, y))
    table, ece = [], 0.0
    for b in sorted(buckets):
        xs = buckets[b]
        mp = sum(p for p, _ in xs) / len(xs)
        my = sum(y for _, y in xs) / len(xs)
        ece += len(xs) / len(ps) * abs(mp - my)
        table.append({"bin": f"{b * 100 // bins}–{(b + 1) * 100 // bins}%", "n": len(xs), "pred": round(mp, 4),
                      "obs": round(my, 4)})
    return ece, table


def paired_bootstrap(rows: list[dict[str, Any]], a: str, b: str, reps: int = 1000, seed: int = 7) -> dict[str, float]:
    """Разница logloss (b − a) с 95% интервалом; ресэмплинг по матчам (исходы одного матча зависимы)."""
    by: dict[int, list[float]] = defaultdict(list)
    for r in rows:
        la = -math.log(_clip(r[a] if r["y"] else 1 - r[a], 1e-9, 1))
        lb = -math.log(_clip(r[b] if r["y"] else 1 - r[b], 1e-9, 1))
        by[r["match"]].append(lb - la)
    groups = list(by.values())
    if not groups:
        return {}
    rnd = random.Random(seed)
    n_rows = sum(len(g) for g in groups)
    point = sum(sum(g) for g in groups) / n_rows
    stats = []
    for _ in range(reps):
        s = c = 0
        for _ in range(len(groups)):
            g = groups[rnd.randrange(len(groups))]
            s += sum(g)
            c += len(g)
        stats.append(s / c)
    stats.sort()
    return {"delta": round(point, 5), "low": round(stats[int(0.025 * reps)], 5), "high": round(stats[int(0.975 * reps)], 5)}


def strategy(rows: list[dict[str, Any]], key: str | None, mode: str, thr: float = 0.0) -> dict[str, Any]:
    """Одна ставка на матч по начальному кэфу 1xBet в диапазоне 1.40–2.10.
    mode: market — самый вероятный по рынку исход (как market-v1); agree/disagree — то же, но модель key согласна/против;
          value — исход с наибольшим перевесом p_key·кэф − 1 > thr; top — самый вероятный по модели key."""
    by: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if LEG_MIN <= r["odds_open"] <= LEG_MAX:
            by[r["match"]].append(r)
    picks = []
    for rs in by.values():
        if mode in ("market", "agree", "disagree"):
            ok = [r for r in rs if r["odds_open"] * r["p_open"] >= 0.95]
            if not ok:
                continue
            best = max(ok, key=lambda r: r["p_open"])
            if mode == "agree" and not best[key] >= best["p_open"]:
                continue
            if mode == "disagree" and not best[key] < best["p_open"]:
                continue
        elif mode == "value":
            best = max(rs, key=lambda r: r[key] * r["odds_open"])
            if best[key] * best["odds_open"] - 1 <= thr:
                continue
        elif mode == "top":
            ok = [r for r in rs if r["odds_open"] * r[key] >= 0.95]
            if not ok:
                continue
            best = max(ok, key=lambda r: r[key])
        else:
            raise ValueError(mode)
        picks.append(best)
    return pick_stats(picks)


def pick_stats(picks: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(picks)
    if not n:
        return {"bets": 0}
    won = sum(p["y"] for p in picks)
    prof = [(p["odds_open"] - 1) if p["y"] else -1.0 for p in picks]
    roi = sum(prof) / n
    se = math.sqrt(max(0.0, sum(x * x for x in prof) / n - roi * roi) / n)
    clv = sum(_logit(p["p_close"]) - _logit(p["p_open"]) for p in picks) / n
    beat = sum(p["odds_open"] > p["odds_close"] for p in picks) / n
    return {"bets": n, "hit": round(won / n, 4), "expected": round(sum(p["p_open"] for p in picks) / n, 4),
            "avgOdds": round(sum(p["odds_open"] for p in picks) / n, 3), "roi": round(roi, 4), "roiSe": round(se, 4),
            "clvLogit": round(clv, 4), "beatClose": round(beat, 4)}


# --- эксперимент ---------------------------------------------------------------------------------------

def run(db: Session, since: date, train_end: date, test_start: date, until: date | None = None,
        rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = rows if rows is not None else collect(db, since, until)
    te_s, tr_e = test_start.isoformat(), train_end.isoformat()
    split = {"train": [r for r in rows if r["day"] < tr_e], "val": [r for r in rows if tr_e <= r["day"] < te_s],
             "test": [r for r in rows if r["day"] >= te_s]}
    report: dict[str, Any] = {"split": {"since": since.isoformat(), "trainEnd": tr_e, "testStart": te_s,
                                        "days": {k: [min((r["day"] for r in v), default=None),
                                                     max((r["day"] for r in v), default=None)] for k, v in split.items()},
                                        "rows": {k: len(v) for k, v in split.items()},
                                        "matches": {k: len({r["match"] for r in v}) for k, v in split.items()}},
                              "sports": {}}
    for sport in (*SPORTS, "all"):
        sel = (lambda r: True) if sport == "all" else (lambda r, s=sport: r["sport"] == s)
        tr = [r for r in split["train"] if sel(r)]
        va = [r for r in split["val"] if sel(r)]
        te = [r for r in split["test"] if sel(r)]
        rep: dict[str, Any] = {"rows": {"train": len(tr), "val": len(va), "test": len(te)},
                               "matches": {"train": len({r["match"] for r in tr}), "val": len({r["match"] for r in va}),
                                           "test": len({r["match"] for r in te})}}
        if len(tr) < 300 or len(va) < 150 or len(te) < 150:
            rep["note"] = "мало данных для обучения и проверки"
            report["sports"][sport] = rep
            continue
        chosen: dict[str, Any] = {}
        for kind in ("recal", "blend", "stats", "full"):
            trk = [(design(r, kind), r["y"]) for r in tr]
            trk = [(x, y) for x, y in trk if x is not None]
            vak = [(design(r, kind), r["y"]) for r in va]
            vak = [(x, y) for x, y in vak if x is not None]
            if len(trk) < 300 or len(vak) < 150:
                continue
            prior, penal = _prior(kind, len(trk[0][0]))
            best = None
            for lam in LAMBDAS:
                w = fit_logistic([x for x, _ in trk], [y for _, y in trk], lam, prior, penal)
                ll = logloss([_sig(sum(a * b for a, b in zip(w, x))) for x, _ in vak], [y for _, y in vak])
                if best is None or ll < best[0]:
                    best = (ll, lam)
            lam = best[1]
            # итоговая модель — обучение + проверка с выбранной регуляризацией; тест не участвует
            allk = trk + vak
            w = fit_logistic([x for x, _ in allk], [y for _, y in allk], lam, prior, penal)
            chosen[kind] = {"lambda": lam, "valLogloss": round(best[0], 5), "weights": [round(x, 4) for x in w]}
            for r in te:
                x = design(r, kind)
                r[f"p_{kind}"] = None if x is None else _sig(sum(a * b for a, b in zip(w, x)))
            for r in va:   # для выбора порога стратегии «по перевесу» — по проверочной выборке
                x = design(r, kind)
                r[f"p_{kind}_val"] = None if x is None else _sig(sum(a * b for a, b in zip(w, x)))
        rep["fit"] = chosen
        # одинаковая выборка: исходы, у которых есть все модели
        keys = ["p_open", "pmod", *(f"p_{k}" for k in chosen), "p_close"]
        same = [r for r in te if all(r.get(k) is not None for k in keys)]
        rep["same"] = {"rows": len(same), "matches": len({r["match"] for r in same}), "metrics": {}}
        names = {"p_open": "market", "p_recal": "recal", "pmod": "model", "p_blend": "blend", "p_stats": "stats", "p_full": "full",
                 "p_close": "closing"}
        for k in keys:
            ps, ys = [r[k] for r in same], [r["y"] for r in same]
            ece, cal = calibration(ps, ys)
            rep["same"]["metrics"][names[k]] = {"logloss": round(logloss(ps, ys), 5), "brier": round(brier(ps, ys), 5),
                                                "ece": round(ece, 4), "calibration": cal}
            if k != "p_open":
                rep["same"]["metrics"][names[k]]["vsMarket"] = paired_bootstrap(same, "p_open", k)
            if k in ("p_blend", "p_stats", "p_full") and "p_recal" in keys:
                rep["same"]["metrics"][names[k]]["vsRecal"] = paired_bootstrap(same, "p_recal", k)
        # без требования model-v1 (тоталы волейбола, ранние матчи) — рынок против stats
        st_rows = [r for r in te if r.get("p_stats") is not None]
        if st_rows:
            rep["statsAll"] = {"rows": len(st_rows), "market": round(logloss([r["p_open"] for r in st_rows], [r["y"] for r in st_rows]), 5),
                               "stats": round(logloss([r["p_stats"] for r in st_rows], [r["y"] for r in st_rows]), 5),
                               "vsMarket": paired_bootstrap(st_rows, "p_open", "p_stats")}
        # стратегии на тесте
        strat: dict[str, Any] = {"marketV1": strategy(te, None, "market")}
        for k in ("pmod", "p_full", "p_stats", "p_blend"):
            sub = [r for r in te if r.get(k) is not None]
            if not sub:
                continue
            strat[f"agree_{names[k]}"] = strategy(sub, k, "agree")
            strat[f"disagree_{names[k]}"] = strategy(sub, k, "disagree")
            strat[f"top_{names[k]}"] = strategy(sub, k, "top")
        # порог «по перевесу» — выбирается на проверочной выборке, применяется к тесту
        for kind in ("full", "stats"):
            kv = f"p_{kind}_val"
            vsub = [r for r in va if r.get(kv) is not None]
            tsub = [r for r in te if r.get(f"p_{kind}") is not None]
            if not vsub or not tsub:
                continue
            cands = []
            for thr in (0.0, 0.02, 0.04, 0.06, 0.08):
                s = strategy(vsub, kv, "value", thr)
                if s["bets"] >= 30:
                    cands.append((s["roi"], thr, s))
            if cands:
                _, thr, vs = max(cands)
                strat[f"value_{kind}"] = {"thrFromVal": thr, "val": vs, "test": strategy(tsub, f"p_{kind}", "value", thr)}
        rep["strategies"] = strat
        report["sports"][sport] = rep
    return report
