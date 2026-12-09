"""Собственная модель model-v1 (этап 3 ТЗ): рейтинги команд по сыгранным матчам архива Flashscore.

Прогноз каждого матча считается ДО учёта его результата (рейтинги обновляются по ходу времени) — без заглядывания
в будущее. Модели по видам спорта:
  • футбол, хоккей — голы по Пуассону: λ = exp(μ_турнира ± поле/2 + атака − оборона соперника); рейтинги атаки/обороны
    и средний уровень турнира обновляются после каждого матча (онлайн-градиент логарифма правдоподобия);
    хоккей — основное время (extra.regular);
  • баскетбол — очки: ожидаемые очки хозяев/гостей из рейтингов нападения/обороны, разница и сумма — нормально
    (разброс оценивается по остаткам); основное время;
  • волейбол — рейтинг побед (Эло) с учётом счёта по партиям; только победитель матча.
Вероятности рынков: исход (1X2 / победитель), тотал и фора с линиями x,5 — как в market-v1.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competition
from app.models.football import FootballMatch

POISSON = {
    "football": {"mu0": math.log(1.35), "home0": 0.25, "lr": 0.05, "lr_mu": 0.02, "max_goals": 10},
    "hockey": {"mu0": math.log(2.9), "home0": 0.12, "lr": 0.04, "lr_mu": 0.02, "max_goals": 14},
}
BASKET = {"mu0": 160.0, "home0": 2.5, "lr": 0.06, "lr_mu": 0.02, "sd_margin": 12.5, "sd_total": 17.0}
ELO = {"k": 24.0, "home": 40.0}
MIN_GAMES = 5  # прогноз выдаётся, только если обе команды сыграли не меньше N матчей в архиве


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _pois(lam: float, n: int) -> list[float]:
    out, p = [], math.exp(-lam)
    for k in range(n + 1):
        out.append(p)
        p *= lam / (k + 1)
    return out


@dataclass
class Prediction:
    """Прогноз одного матча: умеет считать вероятность исхода рынка (market, period, side, line)."""

    sport: str
    kind: str
    params: dict[str, float]
    games: tuple[int, int]
    _grid: list[list[float]] | None = field(default=None, repr=False)

    def _matrix(self) -> list[list[float]]:
        if self._grid is None:
            n = POISSON[self.sport]["max_goals"]
            ph, pa = _pois(self.params["lh"], n), _pois(self.params["la"], n)
            self._grid = [[x * y for y in pa] for x in ph]
        return self._grid

    def prob(self, market: str, period: str, side: str, line: Decimal | float | None) -> float | None:
        ln = None if line is None else float(line)
        if self.kind == "poisson":
            if period not in ("regular_time",):
                return None
            g = self._matrix()
            n = len(g)
            if market == "win":
                ph = sum(g[i][j] for i in range(n) for j in range(n) if i > j)
                pd = sum(g[i][i] for i in range(n))
                pa = 1 - ph - pd
                return {"home": ph, "draw": pd, "away": pa}.get(side)
            if market == "total" and ln is not None:
                over = sum(g[i][j] for i in range(n) for j in range(n) if i + j > ln)
                return over if side == "over" else (1 - over if side == "under" else None)
            if market == "handicap" and ln is not None:
                if side == "home":
                    return sum(g[i][j] for i in range(n) for j in range(n) if i + ln > j)
                if side == "away":
                    return sum(g[i][j] for i in range(n) for j in range(n) if j + ln > i)
            if market == "btts":
                both = sum(g[i][j] for i in range(1, n) for j in range(1, n))
                return both if side == "yes" else (1 - both if side == "no" else None)
            if market == "individual_total" and ln is not None and "_" in side:
                team, dirn = side.split("_", 1)
                over = sum(g[i][j] for i in range(n) for j in range(n) if (i if team == "home" else j) > ln)
                return over if dirn == "over" else (1 - over if dirn == "under" else None)
            return None
        if self.kind == "gauss":
            m, t = self.params["margin"], self.params["total"]
            sm, st = self.params["sd_margin"], self.params["sd_total"]
            if market == "win":
                if period == "match":  # с овертаймом: ничья основного времени делится поровну
                    p = _phi(m / sm)
                    return p if side == "home" else (1 - p if side == "away" else None)
                if period == "regular_time":
                    pdraw = math.exp(-0.5 * (m / sm) ** 2) / (sm * math.sqrt(2 * math.pi))
                    ph = _phi((m - 0.5) / sm)
                    return {"home": ph, "draw": pdraw, "away": 1 - ph - pdraw}.get(side)
            if market == "total" and ln is not None:
                over = 1 - _phi((ln - t) / st)
                return over if side == "over" else (1 - over if side == "under" else None)
            if market == "handicap" and ln is not None:
                if side == "home":
                    return _phi((m + ln) / sm)
                if side == "away":
                    return _phi((ln - m) / sm)
            return None
        if self.kind == "elo" and market == "win" and period == "match":
            p = self.params["p_home"]
            return p if side == "home" else (1 - p if side == "away" else None)
        return None


def _scores(fm: FootballMatch, sport: str) -> tuple[int, int] | None:
    reg = (fm.extra or {}).get("regular")
    if sport in ("hockey", "basketball") and isinstance(reg, list) and len(reg) == 2 and None not in reg:
        return int(reg[0]), int(reg[1])
    if sport == "hockey" and (fm.extra or {}).get("overtime"):
        return None  # основное время неизвестно
    if fm.home_score is None or fm.away_score is None:
        return None
    return int(fm.home_score), int(fm.away_score)


def _comp_key(fm: FootballMatch) -> str:
    return fm.competition_id or f"t:{fm.tournament_name or '?'}"


def build_predictions(db: Session, sport: str, wanted: set[int] | None = None,
                      until: datetime | None = None) -> dict[int, Prediction]:
    """Проходит сыгранные матчи вида спорта по времени; для матчей из wanted (или всех) — прогноз до матча.
    until — также выдать прогнозы предстоящих матчей (статус upcoming) по рейтингам на текущий момент."""
    # Вид спорта команды — по турнирам каталога (поле teams.sport у нефутбольных команд не заполнено);
    # матчи вне каталога (кубки, еврокубки из формы и H2H) — если обе команды известны в этом виде спорта
    comps = {c.id for c in db.scalars(select(Competition).where(Competition.sport == sport))}
    allm = list(db.scalars(select(FootballMatch).where(FootballMatch.source == "flashscore",
                                                       FootballMatch.home_team_id.is_not(None),
                                                       FootballMatch.away_team_id.is_not(None))
                           .order_by(FootballMatch.start_time, FootballMatch.id)))
    known = {t for m in allm if m.competition_id in comps for t in (m.home_team_id, m.away_team_id)}
    matches = [m for m in allm if m.competition_id in comps
               or (m.competition_id is None and m.home_team_id in known and m.away_team_id in known)]
    games: dict[int, int] = defaultdict(int)
    out: dict[int, Prediction] = {}
    if sport in POISSON:
        cfg = POISSON[sport]
        att: dict[int, float] = defaultdict(float)
        dfn: dict[int, float] = defaultdict(float)
        mu: dict[str, float] = defaultdict(lambda: cfg["mu0"])
        home: dict[str, float] = defaultdict(lambda: cfg["home0"])
        for m in matches:
            h, a, c = m.home_team_id, m.away_team_id, _comp_key(m)
            lh = math.exp(_clip(mu[c] + home[c] / 2 + att[h] - dfn[a], -3.0, 2.5))
            la = math.exp(_clip(mu[c] - home[c] / 2 + att[a] - dfn[h], -3.0, 2.5))
            if (wanted is None or m.id in wanted) and games[h] >= MIN_GAMES and games[a] >= MIN_GAMES:
                if m.status == "finished" or (until is not None and m.status == "upcoming"):
                    out[m.id] = Prediction(sport, "poisson", {"lh": lh, "la": la}, (games[h], games[a]))
            sc = _scores(m, sport) if m.status == "finished" else None
            if sc is None:
                continue
            dh, da = sc[0] - lh, sc[1] - la
            lr = cfg["lr"] * (2.0 if min(games[h], games[a]) < MIN_GAMES else 1.0)
            dh, da = _clip(dh, -4, 4), _clip(da, -4, 4)
            att[h] = _clip(att[h] + lr * dh / max(1.0, lh), -1.5, 1.5)
            dfn[a] = _clip(dfn[a] - lr * dh / max(1.0, lh), -1.5, 1.5)
            att[a] = _clip(att[a] + lr * da / max(1.0, la), -1.5, 1.5)
            dfn[h] = _clip(dfn[h] - lr * da / max(1.0, la), -1.5, 1.5)
            mu[c] += cfg["lr_mu"] * (dh + da) / 2 / max(1.0, math.exp(mu[c]))
            home[c] += cfg["lr_mu"] * (dh - da) / 2 / max(1.0, math.exp(mu[c]))
            games[h] += 1
            games[a] += 1
        return out
    if sport == "basketball":
        cfg = BASKET
        off: dict[int, float] = defaultdict(float)
        dfn = defaultdict(float)
        mu = defaultdict(lambda: cfg["mu0"])
        home = defaultdict(lambda: cfg["home0"])
        res_m: list[float] = []
        res_t: list[float] = []
        for m in matches:
            h, a, c = m.home_team_id, m.away_team_id, _comp_key(m)
            eh = mu[c] / 2 + home[c] / 2 + off[h] - dfn[a]
            ea = mu[c] / 2 - home[c] / 2 + off[a] - dfn[h]
            sm = _rms(res_m, cfg["sd_margin"])
            st = _rms(res_t, cfg["sd_total"])
            if (wanted is None or m.id in wanted) and games[h] >= MIN_GAMES and games[a] >= MIN_GAMES:
                if m.status == "finished" or (until is not None and m.status == "upcoming"):
                    out[m.id] = Prediction(sport, "gauss", {"margin": eh - ea, "total": eh + ea, "sd_margin": sm,
                                                            "sd_total": st}, (games[h], games[a]))
            sc = _scores(m, sport) if m.status == "finished" else None
            if sc is None or sc[0] + sc[1] < 60:
                continue
            dh, da = sc[0] - eh, sc[1] - ea
            if games[h] >= MIN_GAMES and games[a] >= MIN_GAMES:
                res_m.append((sc[0] - sc[1]) - (eh - ea))
                res_t.append((sc[0] + sc[1]) - (eh + ea))
            lr = cfg["lr"] * (2.0 if min(games[h], games[a]) < MIN_GAMES else 1.0)
            off[h] += lr * dh
            dfn[a] -= lr * dh
            off[a] += lr * da
            dfn[h] -= lr * da
            mu[c] += cfg["lr_mu"] * (dh + da)
            home[c] += cfg["lr_mu"] * (dh - da) / 2
            games[h] += 1
            games[a] += 1
        return out
    if sport == "volleyball":
        r: dict[int, float] = defaultdict(lambda: 1500.0)
        for m in matches:
            h, a = m.home_team_id, m.away_team_id
            p = 1 / (1 + 10 ** (-(r[h] - r[a] + ELO["home"]) / 400))
            if (wanted is None or m.id in wanted) and games[h] >= MIN_GAMES and games[a] >= MIN_GAMES:
                if m.status == "finished" or (until is not None and m.status == "upcoming"):
                    out[m.id] = Prediction(sport, "elo", {"p_home": p}, (games[h], games[a]))
            if m.status != "finished" or m.home_score is None or m.away_score is None or m.home_score == m.away_score:
                continue
            won = 1.0 if m.home_score > m.away_score else 0.0
            margin = 1.25 if abs(m.home_score - m.away_score) >= 3 else (1.0 if abs(m.home_score - m.away_score) == 2 else 0.75)
            k = ELO["k"] * margin * (1.5 if min(games[h], games[a]) < MIN_GAMES else 1.0)
            r[h] += k * (won - p)
            r[a] -= k * (won - p)
            games[h] += 1
            games[a] += 1
        return out
    return out


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _rms(xs: list[float], default: float, window: int = 400) -> float:
    tail = xs[-window:]
    if len(tail) < 50:
        return default
    return math.sqrt(sum(x * x for x in tail) / len(tail))


# --- оценка против рынка ---------------------------------------------------------------------------


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def fit_blend(rows: list[dict[str, Any]], iters: int = 50) -> tuple[float, float, float]:
    """Логистическая регрессия y ~ a + b·logit(рынок) + c·(logit(модель) − logit(рынок)) методом Ньютона.
    c > 0 — модель добавляет к рынку полезную информацию; c ≈ 0 — нет."""
    w = [0.0, 1.0, 0.0]
    for _ in range(iters):
        g = [0.0, 0.0, 0.0]
        hss = [[0.0] * 3 for _ in range(3)]
        for r in rows:
            x = [1.0, _logit(r["pm"]), _logit(r["pmod"]) - _logit(r["pm"])]
            p = _sigmoid(sum(wi * xi for wi, xi in zip(w, x)))
            for i in range(3):
                g[i] += (r["y"] - p) * x[i]
                for j in range(3):
                    hss[i][j] += p * (1 - p) * x[i] * x[j]
        for i in range(3):
            hss[i][i] += 1e-3  # регуляризация
        step = _solve3(hss, g)
        w = [wi + si for wi, si in zip(w, step)]
        if max(abs(s) for s in step) < 1e-7:
            break
    return w[0], w[1], w[2]


def _solve3(a: list[list[float]], b: list[float]) -> list[float]:
    m = [row[:] + [bv] for row, bv in zip(a, b)]
    for i in range(3):
        piv = max(range(i, 3), key=lambda r: abs(m[r][i]))
        m[i], m[piv] = m[piv], m[i]
        if abs(m[i][i]) < 1e-12:
            return [0.0, 0.0, 0.0]
        for r in range(3):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i])]
    return [m[i][3] / m[i][i] for i in range(3)]


def blend_prob(w: tuple[float, float, float], pm: float, pmod: float) -> float:
    return _sigmoid(w[0] + w[1] * _logit(pm) + w[2] * (_logit(pmod) - _logit(pm)))


def logloss(rows: list[dict[str, Any]], key: str) -> float:
    return -sum(math.log(min(max(r[key] if r["y"] else 1 - r[key], 1e-6), 1)) for r in rows) / max(1, len(rows))


# --- применение: прогнозы предстоящих матчей карточек SPORTIQ ------------------------------------------

METHOD = "model-v1"
WIN_PERIOD = {"football": "regular_time", "hockey": "regular_time", "basketball": "match", "volleyball": "match"}


def predictions_for(db: Session, matches: list[Any]) -> dict[str, Prediction]:
    """Прогнозы для карточек (Match) по рейтингам на текущий момент; ключ — Match.id."""
    by_sport: dict[str, set[str]] = defaultdict(set)
    for m in matches:
        if m.sport in WIN_PERIOD:
            by_sport[m.sport].add(m.id)
    out: dict[str, Prediction] = {}
    for sport, ids in by_sport.items():
        fmap = {fm.id: fm.match_id for fm in db.scalars(select(FootballMatch).where(FootballMatch.match_id.in_(ids)))}
        if not fmap:
            continue
        for fid, pred in build_predictions(db, sport, set(fmap), until=datetime.now(timezone.utc)).items():
            out[fmap[fid]] = pred
    return out


def win_summary(pred: Prediction) -> dict[str, Any]:
    period = WIN_PERIOD[pred.sport]
    sides = ("home", "draw", "away") if period == "regular_time" else ("home", "away")
    probs = {s: pred.prob("win", period, s, None) for s in sides}
    return {"method": METHOD, "period": period, "games": list(pred.games),
            "win": {s: round(p * 100, 1) for s, p in probs.items() if p is not None}}


def leg_check(pred: Prediction | None, market: str, period: str, side: str, line: Any,
              market_prob: float) -> dict[str, Any] | None:
    """Режим наблюдения: согласна ли модель с выбором рынка. На отбор не влияет."""
    if pred is None:
        return None
    p = pred.prob(market, period, side, None if line is None else Decimal(str(line)))
    if p is None:
        return None
    return {"method": METHOD, "modelPct": round(p * 100, 1), "marketPct": round(market_prob * 100, 1),
            "agrees": p >= market_prob, "mode": "observe"}


def refresh_card_predictions(db: Session, horizon_hours: int = 72) -> int:
    """Вероятности исхода по модели в payload предстоящих карточек (поле modelV1)."""
    from datetime import timedelta

    from app.models import Match

    now = datetime.now(timezone.utc)
    ms = list(db.scalars(select(Match).where(Match.is_demo.is_(False), Match.status == "upcoming",
                                             Match.start_time >= now, Match.start_time <= now + timedelta(hours=horizon_hours))))
    preds = predictions_for(db, ms)
    n = 0
    stamp = now.isoformat()
    for m in ms:
        pred = preds.get(m.id)
        new = {**win_summary(pred), "updatedAt": stamp} if pred else None
        old = (m.payload or {}).get("modelV1")
        if (old or {}).get("win") == (new or {}).get("win") and bool(old) == bool(new):
            continue
        payload = dict(m.payload)
        if new:
            payload["modelV1"] = new
        else:
            payload.pop("modelV1", None)
        m.payload = payload
        n += 1
    db.commit()
    return n
