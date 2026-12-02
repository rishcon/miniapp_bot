"""HTML-отчёт бэктеста market-v1 из JSON (`python -m app.cli flashscore-backtest --out`)."""

import html
import json
import sys
from pathlib import Path

src, notes_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
audit = json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")) if len(sys.argv) > 4 else None
d = json.loads(Path(src).read_text(encoding="utf-8"))
notes = json.loads(Path(notes_path).read_text(encoding="utf-8"))
S = d["summary"]
V = d["variants"]
L = V["latest"]
O = V["opening"]

SPORT = {"football": "Футбол", "hockey": "Хоккей", "basketball": "Баскетбол", "volleyball": "Волейбол"}
MARKET = {"win": "Победа", "handicap": "Фора", "total": "Тотал", "individual_total": "Инд. тотал"}
PERIOD = {"regular_time": "осн. время", "match": "с ОТ", "match_points": "по очкам", "match_games": "по геймам"}
SIDE = {"home": "хозяева", "away": "гости", "over": "больше", "under": "меньше"}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def e(s):
    return html.escape(str(s))


def pct(x, digits=1):
    return "—" if x is None else f"{x * 100:.{digits}f}".replace(".", ",") + "%"


def num(x, digits=2):
    return "—" if x is None else f"{x:.{digits}f}".replace(".", ",")


def signed_pct(x):
    if x is None:
        return "—"
    s = f"{x * 100:+.1f}".replace(".", ",").replace("-", "−")
    return s + "%"


def day_ru(iso):
    y, m, dd = iso.split("-")
    return f"{int(dd)} {MONTHS[int(m) - 1]} {y}"


def short_day(iso):
    _, m, dd = iso.split("-")
    return f"{int(dd)}.{m}"


def ci(st):
    if st.get("low") is None:
        return ""
    return f"{pct(st['low'], 0)}–{pct(st['high'], 0)}"


# --- график калибровки ---------------------------------------------------------------------------
def calibration_svg(cal):
    W, H, l, r, t, b = 640, 300, 52, 16, 16, 44
    x0, x1, y0, y1 = 0.40, 0.80, 0.0, 1.00
    sx = lambda v: l + (v - x0) / (x1 - x0) * (W - l - r)
    sy = lambda v: t + (y1 - v) / (y1 - y0) * (H - t - b)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-labelledby="cal-t" class="chart">',
           '<title id="cal-t">Вероятность рынка и фактическая проходимость по группам</title>']
    for v in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        out.append(f'<line x1="{l}" x2="{W - r}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" class="grid"/>')
        out.append(f'<text x="{l - 8}" y="{sy(v) + 4:.1f}" class="tick" text-anchor="end">{int(v * 100)}%</text>')
    for v in (0.40, 0.50, 0.60, 0.70, 0.80):
        out.append(f'<text x="{sx(v):.1f}" y="{H - b + 18}" class="tick" text-anchor="middle">{int(v * 100)}%</text>')
    out.append(f'<text x="{(l + W - r) / 2}" y="{H - 6}" class="axis" text-anchor="middle">Вероятность исхода по рынку (без маржи)</text>')
    out.append(f'<line x1="{sx(x0):.1f}" y1="{sy(x0):.1f}" x2="{sx(x1):.1f}" y2="{sy(x1):.1f}" class="diag"/>')
    out.append(f'<text x="{sx(0.765):.1f}" y="{sy(0.80) - 6:.1f}" class="note" text-anchor="end">рынок точен</text>')
    for c in cal:
        if c["n"] < 5:
            continue
        x = sx(c["predicted"])
        out.append(f'<g class="pt" tabindex="0"><title>{e(c["bin"])}: рынок {pct(c["predicted"])}, '
                   f'прошло {pct(c["rate"])} ({c["n"]} событий; 95% интервал {ci(c)})</title>')
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{sy(c["low"]):.1f}" y2="{sy(c["high"]):.1f}" class="whisk"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{sy(c["rate"]):.1f}" r="12" class="hit"/>')
        out.append(f'<circle cx="{x:.1f}" cy="{sy(c["rate"]):.1f}" r="5" class="dot"/>')
        out.append(f'<text x="{x + 9:.1f}" y="{sy(c["rate"]) + 4:.1f}" class="lab">n={c["n"]}</text></g>')
    out.append("</svg>")
    return "".join(out)


# --- результаты по дням ---------------------------------------------------------------------------
def daily_svg(daily):
    if not daily:
        return ""
    W, H, l, r, t, b = 640, 170, 28, 8, 10, 30
    n = len(daily)
    step = (W - l - r) / n
    bw = max(2.0, min(14.0, step - 2))
    top = max(2, max(x["won"] + x["lost"] + x["refund"] for x in daily))
    sy = lambda v: t + (top - v) / top * (H - t - b)
    unit = (H - t - b) / top
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-labelledby="day-t" class="chart">',
           '<title id="day-t">Экспрессы по игровым дням: прошли и не прошли</title>']
    for v in range(0, top + 1):
        out.append(f'<line x1="{l}" x2="{W - r}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" class="grid"/>')
        out.append(f'<text x="{l - 6}" y="{sy(v) + 4:.1f}" class="tick" text-anchor="end">{v}</text>')
    every = max(1, n // 8)
    for i, x in enumerate(daily):
        cx = l + step * i + (step - bw) / 2
        y = sy(0)
        parts = [("won", "Прошли", "won"), ("refund", "Возврат", "refund"), ("lost", "Не прошли", "lost")]
        tip = f'{day_ru(x["day"])}: прошли {x["won"]}, не прошли {x["lost"]}' + (f', возврат {x["refund"]}' if x["refund"] else "")
        out.append(f'<g tabindex="0"><title>{e(tip)}</title>')
        out.append(f'<rect x="{l + step * i:.1f}" y="{t}" width="{step:.1f}" height="{H - t - b}" class="hitbar"/>')
        for key, _, cls in parts:
            k = x[key]
            if not k:
                continue
            h = k * unit
            out.append(f'<rect x="{cx:.1f}" y="{y - h + 1:.1f}" width="{bw:.1f}" height="{max(1, h - 2):.1f}" rx="2" class="{cls}"/>')
            y -= h
        out.append("</g>")
        if i % every == 0:
            out.append(f'<text x="{cx + bw / 2:.1f}" y="{H - 10}" class="tick" text-anchor="middle">{short_day(x["day"])}</text>')
    out.append("</svg>")
    return "".join(out)


def stat_row(label, st, extra=""):
    return (f"<tr><th scope='row'>{label}</th><td>{st['n']}</td><td>{pct(st['rate'])}</td><td class='muted'>{ci(st)}</td>"
            f"<td>{pct(st['expected'])}</td><td>{num(st['avgOdds'])}</td><td>{signed_pct(st['roi'])}</td>{extra}</tr>")


def table(groups, names):
    head = ("<thead><tr><th></th><th>Событий</th><th>Прошло</th><th>95% интервал</th><th>Рынок ожидал</th>"
            "<th>Ср. кэф</th><th>Итог на ставку</th></tr></thead>")
    rows = "".join(stat_row(e(names.get(k, k)), v) for k, v in groups.items() if v["n"])
    return f'<div class="scroll"><table>{head}<tbody>{rows}</tbody></table></div>'


def express_list(items):
    rows = []
    for x in reversed(items[-40:]):
        res = {"won": ("Прошёл", "won"), "lost": ("Не прошёл", "lost"), "refund": ("Возврат", "refund")}.get(x["result"], ("Нет итога", "na"))
        legs = "".join(
            f"<li><span class='leg-res {lg['result'] or 'na'}' aria-hidden='true'></span>"
            f"<span class='leg-main'>{e(lg['teams'])}</span>"
            f"<span class='leg-meta'>{e(SPORT.get(lg['sport'], lg['sport']))} · {e(lg['competition'])} · "
            f"{e(MARKET.get(lg['market'], lg['market']))} {e(SIDE.get(lg['side'], lg['side']))}"
            f"{'' if lg['line'] is None else ' ' + num(lg['line'], 1)} ({e(PERIOD.get(lg['period'], lg['period']))}) · "
            f"кэф {num(lg['odds'])} · рынок {pct(lg['prob'], 0)}</span></li>" for lg in x["legs"])
        rows.append(f"<details><summary><span class='dot-s {res[1]}' aria-hidden='true'></span><span>{day_ru(x['day'])}, сборка {x['build']}</span>"
                    f"<span class='sum-r'>{res[0]} · кэф {num(x['totalOdds'])}</span></summary><ul>{legs}</ul></details>")
    return "".join(rows)


def audit_section(a):
    if not a:
        return ""
    rows = []
    for v in a["summary"].values():
        move = "—" if v["avgMove"] is None else signed_pct(v["avgMove"])
        rows.append(f"<tr><th scope='row'>{e(v['label'])}</th><td>{v['checks']}</td><td>{v['settled']}</td>"
                    f"<td>{pct(v['rate'], 0)}</td><td>{pct(v['expected'], 0)}</td><td>{move}</td>"
                    f"<td class='muted'>{v['shortened']} / {v['drifted']}</td></tr>")
    settled = sum(v["settled"] for v in a["summary"].values())
    return f"""<section>
  <h2>Проверка новостей ИИ</h2>
  <p>Перед сборкой ИИ ищет травмы, дисквалификации и ротацию по каждому кандидату и снимает событие при свежем серьёзном факте против. Здесь видно, помогает ли это. Если ИИ находит новости раньше рынка, после фактов «за» коэффициент до начала матча должен падать, а снятые события — проходить реже, чем ожидал рынок.</p>
  <div class="scroll"><table>
    <thead><tr><th></th><th>Проверок</th><th>Рассчитано</th><th>Прошло</th><th>Рынок ожидал</th><th>Сдвиг кэфа до начала</th><th>Упал / вырос</th></tr></thead>
    <tbody>{''.join(rows)}</tbody></table></div>
  <p class="muted" style="font-size:13px">Учёт идёт с 30 ноября 2026: {a['total']} проверок, из них рассчитано {settled}. Для выводов нужно около 100 рассчитанных проверок, это 3–4 недели.</p>
</section>"""


ex = L["expresses"]
lg = L["legs"]
pool = L["pool"]
period = notes.get("period") or f"{day_ru(S['period'][0])} — {day_ru(S['period'][1])}"
sports_line = ", ".join(f"{SPORT.get(k, k).lower()} {v}" for k, v in sorted(S["matchesBySport"].items(), key=lambda kv: -kv[1]))

page = f"""<title>Бэктест market-v1</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@500&display=swap">
<style>
/* Отчёт-лист: одна колонка 720px, цифры моноширинным, цвет — только у итогов (прошло/не прошло) и серии на графике */
:root {{
  --bg: #fbfbfa; --fg: #1b1d1f; --muted: #6a6f75; --line: #e3e4e2; --panel: #f2f3f1;
  --series: #257de0; --won: #157A36; --lost: #e5534b; --refund: #9aa0a6;
  --sans: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SFMono-Regular", Menlo, monospace;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg: #141516; --fg: #ececea; --muted: #9a9fa4; --line: #2b2d2f; --panel: #1c1e20;
  --series: #338ced; --won: #30a14e; --lost: #ee6a5f; --refund: #7d8389; color-scheme: dark }} }}
:root[data-theme="dark"] {{
  --bg: #141516; --fg: #ececea; --muted: #9a9fa4; --line: #2b2d2f; --panel: #1c1e20;
  --series: #338ced; --won: #30a14e; --lost: #ee6a5f; --refund: #7d8389; color-scheme: dark }}
body {{ background: var(--bg); color: var(--fg); font: 15px/1.55 var(--sans); }}
.wrap {{ max-width: 720px; margin: 0 auto; padding-block: 40px 64px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: grid; gap: 40px; }}
header {{ display: grid; gap: 8px; }}
.eyebrow {{ font: 500 12px/1 var(--mono); letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }}
h1 {{ font-size: 32px; line-height: 1.15; font-weight: 600; letter-spacing: -.01em; margin: 0; text-wrap: balance; }}
h2 {{ font-size: 19px; font-weight: 600; margin: 0; text-wrap: balance; }}
p {{ margin: 0; max-width: 65ch; }}
.muted {{ color: var(--muted); }}
section {{ display: grid; gap: 14px; min-width: 0; }}
.lead {{ font-size: 17px; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); gap: 1px; background: var(--line);
  border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }}
.kpi {{ background: var(--bg); padding: 14px 14px 12px; display: grid; gap: 4px; align-content: start; }}
.kpi b {{ font: 500 24px/1.1 var(--mono); font-variant-numeric: tabular-nums; }}
.kpi span {{ font-size: 13px; color: var(--muted); }}
.verdict {{ display: grid; gap: 10px; }}
.verdict li {{ max-width: 65ch; }}
ul.plain {{ margin: 0; padding-left: 20px; display: grid; gap: 8px; }}
.scroll {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; font-variant-numeric: tabular-nums; }}
th, td {{ text-align: right; padding: 8px 10px; border-bottom: 1px solid var(--line); white-space: nowrap; }}
th:first-child, td:first-child {{ text-align: left; padding-left: 0; }}
thead th {{ font-weight: 500; color: var(--muted); font-size: 12px; }}
tbody th {{ font-weight: 500; }}
.chart {{ width: 100%; height: auto; display: block; }}
.chart text {{ font-family: var(--sans); fill: var(--muted); }}
.chart .tick {{ font-size: 11px; }} .chart .axis {{ font-size: 12px; }} .chart .note {{ font-size: 11px; font-style: italic; }}
.chart .lab {{ font-size: 11px; fill: var(--fg); }}
.chart .grid {{ stroke: var(--line); stroke-width: 1; }}
.chart .diag {{ stroke: var(--muted); stroke-width: 1.5; stroke-dasharray: 4 4; fill: none; }}
.chart .whisk {{ stroke: var(--series); stroke-width: 2; stroke-linecap: round; opacity: .45; }}
.chart .dot {{ fill: var(--series); stroke: var(--bg); stroke-width: 2; }}
.chart .hit, .chart .hitbar {{ fill: transparent; }}
.chart .won {{ fill: var(--won); }} .chart .lost {{ fill: var(--lost); }} .chart .refund {{ fill: var(--refund); }}
.chart g:focus {{ outline: none; }} .chart g:focus .dot {{ r: 7; }}
.chart g:hover .hitbar {{ fill: var(--panel); }}
.legend {{ display: flex; flex-wrap: wrap; gap: 16px; font-size: 13px; color: var(--muted); }}
.legend i {{ display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }}
.legend .s {{ background: var(--series); border-radius: 50%; }} .legend .d {{ border-top: 1.5px dashed var(--muted); height: 0; width: 16px; border-radius: 0; }}
.legend .won {{ background: var(--won); }} .legend .lost {{ background: var(--lost); }} .legend .refund {{ background: var(--refund); }}
details {{ border-bottom: 1px solid var(--line); }}
summary {{ display: flex; align-items: center; gap: 10px; padding: 10px 0; cursor: pointer; list-style: none; font-size: 14px; }}
summary::-webkit-details-marker {{ display: none; }}
summary:focus-visible {{ outline: 2px solid var(--series); outline-offset: 2px; }}
.sum-r {{ margin-left: auto; color: var(--muted); font-variant-numeric: tabular-nums; white-space: nowrap; }}
.dot-s, .leg-res {{ width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--refund); }}
.won {{ background: var(--won); }} .lost {{ background: var(--lost); }} .na {{ background: transparent; border: 1px solid var(--muted); }}
details ul {{ list-style: none; margin: 0 0 12px; padding: 0 0 0 18px; display: grid; gap: 8px; }}
details li {{ display: grid; grid-template-columns: 8px 1fr; column-gap: 10px; align-items: baseline; }}
.leg-res {{ grid-row: 1 / 3; margin-top: 6px; }}
.leg-main {{ font-size: 14px; }} .leg-meta {{ font-size: 12px; color: var(--muted); grid-column: 2; }}
.method {{ background: var(--panel); border-radius: 10px; padding: 16px 18px; display: grid; gap: 10px; font-size: 14px; }}
footer {{ font-size: 12px; color: var(--muted); }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; }} }}
</style>
<div class="wrap">
<header>
  <div class="eyebrow">SPORTIQ · проверка методики на истории</div>
  <h1>Как market-v1 отработал бы на сыгранных матчах</h1>
  <p class="muted">{e(period)} · {S['matches']} матчей с коэффициентами и итогами ({e(sports_line)})</p>
</header>

<section>
  <p class="lead">{e(notes['lead'])}</p>
  <div class="kpis" role="list">
    <div class="kpi" role="listitem"><b>{ex['count']}</b><span>экспрессов за {ex['daysWithExpress']} дн.</span></div>
    <div class="kpi" role="listitem"><b>{pct(ex['rate'], 0)}</b><span>прошли ({ex['won']} из {ex['n']})</span></div>
    <div class="kpi" role="listitem"><b>{pct(ex['expected'], 0)}</b><span>ожидал рынок</span></div>
    <div class="kpi" role="listitem"><b>{num(ex['avgOdds'])}</b><span>средний кэф</span></div>
    <div class="kpi" role="listitem"><b>{signed_pct(ex['roi'])}</b><span>итог на 1 ставку</span></div>
  </div>
  <p class="muted" style="font-size:13px">Коэффициенты — последние перед матчем (1xBet.kz). «Итог на ставку» — средний выигрыш или проигрыш на одну одинаковую ставку: −100% значит всё потеряно, 0% — в ноль.</p>
</section>

<section class="verdict">
  <h2>Выводы</h2>
  <ul class="plain">{''.join(f'<li>{e(x)}</li>' for x in notes['conclusions'])}</ul>
</section>

<section>
  <h2>Начальные и последние коэффициенты</h2>
  <p>Сборка идёт утром, коэффициенты на этот момент — между открытием линии и закрытием. Поэтому отбор прогнан дважды.</p>
  <div class="scroll"><table>
    <thead><tr><th></th><th>Экспрессов</th><th>Прошло</th><th>95% интервал</th><th>Рынок ожидал</th><th>Ср. кэф</th><th>Итог на ставку</th></tr></thead>
    <tbody>
      <tr><th scope="row">Начальные</th><td>{O['expresses']['count']}</td><td>{pct(O['expresses']['rate'])}</td><td class="muted">{ci(O['expresses'])}</td><td>{pct(O['expresses']['expected'])}</td><td>{num(O['expresses']['avgOdds'])}</td><td>{signed_pct(O['expresses']['roi'])}</td></tr>
      <tr><th scope="row">Последние</th><td>{ex['count']}</td><td>{pct(ex['rate'])}</td><td class="muted">{ci(ex)}</td><td>{pct(ex['expected'])}</td><td>{num(ex['avgOdds'])}</td><td>{signed_pct(ex['roi'])}</td></tr>
    </tbody></table></div>
</section>

<section>
  <h2>Насколько точен рынок</h2>
  <p>Каждая точка — группа событий, которые market-v1 выбрал бы лучшими в своём матче ({pool['n']} событий). По горизонтали — вероятность по медиане трёх букмекеров без маржи, по вертикали — сколько прошло на деле. Точка на пунктире значит, что рынок оценил верно; отрезок — 95% интервал.</p>
  {calibration_svg(L['calibration'])}
  <div class="legend"><span><i class="s"></i>фактически прошло</span><span><i class="d"></i>совпадение с рынком</span></div>
</section>

<section>
  <h2>По дням</h2>
  {daily_svg(L['daily'])}
  <div class="legend"><span><i class="won"></i>прошли</span><span><i class="lost"></i>не прошли</span><span><i class="refund"></i>возврат</span></div>
</section>

<section>
  <h2>События в экспрессах</h2>
  <p>По видам спорта</p>
  {table(L['legsBySport'], SPORT)}
  <p>По типу исхода</p>
  {table(L['legsByMarket'], MARKET)}
  <p class="muted" style="font-size:13px">Все события ({lg['n']}): прошло {pct(lg['rate'])}, рынок ожидал {pct(lg['expected'])}, итог на одиночную ставку {signed_pct(lg['roi'])}.</p>
</section>

{audit_section(audit)}

<section>
  <h2>Как считали</h2>
  <div class="method">
    <p>Взяты сыгранные матчи включённых турниров, у которых Flashscore хранит начальные и последние коэффициенты 1xBet.kz, Fonbet.kz и Oinabet с расчётом каждой ставки. К ним применены те же функции отбора, что и в рабочей сборке: кэф 1xBet {num(S['rules']['legOdds'][0])}–{num(S['rules']['legOdds'][1])}, не меньше {S['rules']['minBookmakers']} букмекеров, только линии x,5, без ничьих, один исход на матч, 2–3 события, общий кэф от {num(S['rules']['minTotal'])}, до {S['rules']['maxPerDay']} экспрессов в игровой день, сборки в 07:00 и 12:00 по Алматы, начало не раньше чем через {int(S['rules']['leadHours'])} ч.</p>
    <p>Итог события — расчёт Flashscore для этой ставки. Возврат считается коэффициентом 1,00.</p>
  </div>
  <ul class="plain muted">{''.join(f'<li>{e(x)}</li>' for x in notes['limits'])}</ul>
</section>

<section>
  <h2>Последние экспрессы</h2>
  <div>{express_list(L['list'])}</div>
</section>

<footer>Расчёт: {e(notes['generated'])}. Данные — Flashscore (коэффициенты и расчёт ставок). Это проверка методики на прошлом, а не обещание результата.</footer>
</div>
"""
Path(out).write_text(page, encoding="utf-8")
print("ok", len(page))
