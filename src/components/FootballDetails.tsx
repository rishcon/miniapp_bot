import { BookmakerIcon } from './ui/BookmakerIcon';
import { useEffect, useMemo, useState } from 'react';
import { IoFootballOutline, IoSwapVertical } from 'react-icons/io5';
import { sportiqApi } from '../services/api';
import type {
  FootballDetails,
  FootballLineupPlayer,
  FootballStatRow,
  FootballTeamMetrics,
  MatchItem,
} from '../types/analytics';

const TEXT = 'text-[#111111] dark:text-[#F5F5F7]';
const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';
const LINE = 'border-[#E5E5EA] dark:border-[#2C2C2E]';
const DIVIDE = 'divide-[#E5E5EA] dark:divide-[#2C2C2E]';

/** Загружает подробности, только если сервер сообщил об их наличии. Ничего не выдумывает. */
export function useFootballDetails(match: MatchItem, reloadKey = 0): {
  details: FootballDetails | null;
  loading: boolean;
  error: string | null;
} {
  const [details, setDetails] = useState<FootballDetails | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // футбол и хоккей из Flashscore (у хоккея — броски, звенья, отсутствующие, коэффициенты)
  const available = ['football', 'hockey', 'basketball'].includes(match.sport) && Boolean(match.footballDetails?.available);

  useEffect(() => {
    if (!available) {
      setDetails(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    sportiqApi
      .fetchFootballDetails(match.id)
      .then((d) => {
        if (!cancelled) setDetails(d.available ? d : null);
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'Не удалось загрузить данные');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [available, match.id, reloadKey]);

  return { details, loading, error };
}

function Section({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <div className="px-1 flex items-baseline justify-between gap-2">
        <h2 className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{title}</h2>
        {subtitle && <span className={`text-[13px] ${MUTED} truncate`}>{subtitle}</span>}
      </div>
      <div className="rounded-[16px] bg-[#F2F2F7] dark:bg-[#1C1C1E] px-4 py-3.5">{children}</div>
    </section>
  );
}

function Segmented<T extends string>({
  items,
  value,
  onChange,
}: {
  items: Array<{ id: T; label: string }>;
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex rounded-[9px] bg-[#F2F2F7] dark:bg-[#1C1C1E] p-0.5 text-[12.5px]">
      {items.map((it) => (
        <button
          key={it.id}
          type="button"
          onClick={() => onChange(it.id)}
          className={`flex-1 rounded-[7px] py-1 transition-colors ${
            value === it.id
              ? 'bg-white dark:bg-[#3A3A3C] font-semibold shadow-sm ' + TEXT
              : MUTED
          }`}
        >
          {it.label}
        </button>
      ))}
    </div>
  );
}

function fmt(v: number | null | undefined, unit?: string): string {
  if (v === null || v === undefined) return '—';
  if (unit === 'percent') return `${Math.round(v * 10) / 10}%`;
  if (unit === 'xg' || unit === 'decimal') return v.toFixed(2);
  return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
}

function StatBar({ row }: { row: FootballStatRow }) {
  const h = row.home ?? 0;
  const a = row.away ?? 0;
  const total = row.unit === 'percent' && row.home !== null && row.away !== null && h + a <= 101 ? 100 : h + a;
  const hp = total > 0 ? (h / total) * 100 : 0;
  const ap = total > 0 ? (a / total) * 100 : 0;
  const homeLeads = h > a;
  const awayLeads = a > h;
  return (
    <div className="py-2 space-y-1">
      <div className="flex items-baseline justify-between text-[13px]">
        <span className={`tabular-nums ${homeLeads ? 'font-semibold ' + TEXT : MUTED}`}>{row.homeText ?? '—'}</span>
        <span className={`text-[12.5px] ${MUTED} text-center px-2`}>{row.label}</span>
        <span className={`tabular-nums ${awayLeads ? 'font-semibold ' + TEXT : MUTED}`}>{row.awayText ?? '—'}</span>
      </div>
      <div className="flex gap-1">
        <div className="flex-1 h-[5px] rounded-full bg-[#F2F2F7] dark:bg-[#2C2C2E] flex justify-end overflow-hidden">
          <div
            className={`h-full rounded-full ${homeLeads ? 'bg-[#0A84FF]' : 'bg-[#C7C7CC] dark:bg-[#48484A]'}`}
            style={{ width: `${row.home === null ? 0 : hp}%` }}
          />
        </div>
        <div className="flex-1 h-[5px] rounded-full bg-[#F2F2F7] dark:bg-[#2C2C2E] overflow-hidden">
          <div
            className={`h-full rounded-full ${awayLeads ? 'bg-[#FF9F0A]' : 'bg-[#C7C7CC] dark:bg-[#48484A]'}`}
            style={{ width: `${row.away === null ? 0 : ap}%` }}
          />
        </div>
      </div>
    </div>
  );
}

export function FootballTeamStats({ details }: { details: FootballDetails }) {
  const periods = details.teamStats?.periods ?? [];
  const [period, setPeriod] = useState<string>(periods[0]?.id ?? 'match');
  const rows = details.teamStats?.rows[period] ?? [];
  const groups = useMemo(() => {
    const out: Array<{ name: string; items: FootballStatRow[] }> = [];
    for (const r of rows) {
      const name = r.group ?? 'Прочее';
      let g = out.find((x) => x.name === name);
      if (!g) {
        g = { name, items: [] };
        out.push(g);
      }
      g.items.push(r);
    }
    return out;
  }, [rows]);
  if (periods.length === 0) return null;
  return (
    <Section title="Подробная статистика">
      <div className="space-y-3">
        {periods.length > 1 && (
          <Segmented items={periods} value={period} onChange={setPeriod} />
        )}
        <div className={`flex justify-between text-[12px] font-semibold ${TEXT}`}>
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-[#0A84FF]" />
            {details.teams?.home}
          </span>
          <span className="flex items-center gap-1.5">
            {details.teams?.away}
            <span className="w-2 h-2 rounded-full bg-[#FF9F0A]" />
          </span>
        </div>
        {groups.map((g) => (
          <div key={g.name}>
            <p className={`text-[12px] font-semibold ${MUTED} pt-1`}>{g.name}</p>
            <div className={`divide-y ${DIVIDE}`}>
              {g.items.map((r) => (
                <StatBar key={r.key} row={r} />
              ))}
            </div>
          </div>
        ))}
        {rows.length === 0 && <p className={`text-[13.5px] ${MUTED}`}>Для этого периода данных нет.</p>}
      </div>
    </Section>
  );
}

type PlayerMetric = 'rating' | 'value' | 'age' | 'height';

const METRIC_LABELS: Record<PlayerMetric, string> = {
  rating: 'Рейтинг',
  value: 'Стоимость',
  age: 'Возраст',
  height: 'Рост',
};

/** Стоимость в евро: «€17,4 млн», «€120 млн», «€770 тыс.». */
function formatMoney(v: number): string {
  if (v >= 100_000_000) return `€${Math.round(v / 1e6)} млн`;
  if (v >= 1_000_000) return `€${(v / 1e6).toFixed(1).replace('.', ',')} млн`;
  return `€${Math.round(v / 1e3)} тыс.`;
}

/** Короткая подпись под игроком на поле: «€17,4M», «€770K». */
function shortMoney(v: number): string {
  if (v >= 1_000_000) return `€${(v / 1e6).toFixed(v >= 10_000_000 ? 0 : 1).replace('.', ',')}M`;
  return `€${Math.round(v / 1e3)}K`;
}

function metricOf(p: FootballLineupPlayer, m: PlayerMetric): string | null {
  if (m === 'rating') {
    const r = p.rating ?? p.average_rating;
    return r !== null && r !== undefined ? Number(r).toFixed(1) : null;
  }
  if (m === 'value') return p.market_value ? shortMoney(p.market_value) : null;
  if (m === 'age') return p.age ? `${p.age}` : null;
  return p.height ? `${p.height}` : null;
}

function PitchPlayer({ p, side, metric }: { p: FootballLineupPlayer; side: 'home' | 'away'; metric: PlayerMetric }) {
  const label = (p.name ?? p.list_name ?? '').split(' ')[0];
  const value = metricOf(p, metric);
  return (
    <div className="flex flex-col items-center w-[58px] min-w-0">
      <div
        className={`relative w-[26px] h-[26px] rounded-full flex items-center justify-center text-[11px] font-semibold text-white ${
          side === 'home' ? 'bg-[#0A84FF]' : 'bg-[#FF9F0A]'
        }`}
      >
        {p.number ?? ''}
        {p.is_captain && (
          <span className="absolute -top-1 -right-1 w-[13px] h-[13px] rounded-full bg-white text-[#111111] text-[8px] leading-[13px] text-center border border-[#E5E5EA]">
            C
          </span>
        )}
      </div>
      <span className={`mt-0.5 text-[10.5px] leading-tight text-center truncate max-w-full ${TEXT}`}>{label}</span>
      {value && <span className={`text-[9.5px] tabular-nums ${MUTED}`}>{value}</span>}
    </div>
  );
}

/** Итог стартового состава: стоимость, средний возраст и рост (если известны у большинства). */
function squadSummary(players: FootballLineupPlayer[]): string | null {
  const st = players.filter((p) => p.group === 'starter');
  const need = Math.max(5, Math.round(st.length * 0.8));
  const vals = st.map((p) => p.market_value).filter((v): v is number => !!v);
  const ages = st.map((p) => p.age).filter((v): v is number => !!v);
  const hs = st.map((p) => p.height).filter((v): v is number => !!v);
  const avg = (xs: number[]) => xs.reduce((s, x) => s + x, 0) / xs.length;
  const parts = [
    vals.length >= need ? formatMoney(vals.reduce((s, x) => s + x, 0)) : null,
    ages.length >= need ? `средний возраст ${avg(ages).toFixed(1).replace('.', ',')}` : null,
    hs.length >= need ? `рост ${Math.round(avg(hs))} см` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(' · ') : null;
}

function rowsOf(players: FootballLineupPlayer[]): FootballLineupPlayer[][] {
  const starters = players.filter((p) => p.group === 'starter');
  const lines = new Map<number, FootballLineupPlayer[]>();
  for (const p of starters) {
    const line = p.formation_line ?? (p.is_goalkeeper ? 0 : 99);
    lines.set(line, [...(lines.get(line) ?? []), p]);
  }
  return [...lines.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([, ps]) => ps.sort((x, y) => (x.formation_order ?? 0) - (y.formation_order ?? 0)));
}

export function FootballPitch({ details }: { details: FootballDetails }) {
  const home = details.lineups?.home;
  const away = details.lineups?.away;
  if (!home && !away) return null;
  const [metric, setMetric] = useState<PlayerMetric>('rating');
  const homeRows = home ? rowsOf(home.players) : [];
  const awayRows = away ? rowsOf(away.players) : [];
  const known = home?.knownBeforeKickoff || away?.knownBeforeKickoff;
  const predicted = home?.status === 'predicted' || away?.status === 'predicted';
  const subs = (side: 'home' | 'away') =>
    (details.lineups?.[side]?.players ?? []).filter((p) => p.group === 'substitute');
  const coach = (side: 'home' | 'away') =>
    (details.lineups?.[side]?.players ?? []).find((p) => p.group === 'coach');
  const starters = [...(home?.players ?? []), ...(away?.players ?? [])].filter((p) => p.group === 'starter');
  const metrics = (Object.keys(METRIC_LABELS) as PlayerMetric[]).filter((m) => starters.some((p) => metricOf(p, m)));
  const shown: PlayerMetric = metrics.includes(metric) ? metric : (metrics[0] ?? 'rating');
  return (
    <Section
      title={predicted ? 'Вероятная расстановка' : 'Расстановка'}
      subtitle={`${home?.formation ?? '—'} — ${away?.formation ?? '—'}`}
    >
      <div className="space-y-3">
        {metrics.length > 1 && (
          <Segmented
            items={metrics.map((m) => ({ id: m, label: METRIC_LABELS[m] }))}
            value={shown}
            onChange={setMetric}
          />
        )}
        <div className="relative rounded-[12px] border border-[#D1D1D6] dark:border-[#3A3A3C] bg-[#F7FBF7] dark:bg-[#15201A] overflow-hidden">
          <div className="absolute inset-x-0 top-1/2 border-t border-[#D1D1D6] dark:border-[#3A3A3C]" />
          <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[70px] h-[70px] rounded-full border border-[#D1D1D6] dark:border-[#3A3A3C]" />
          <div className="absolute left-1/2 -translate-x-1/2 top-0 w-[46%] h-[11%] border border-t-0 border-[#D1D1D6] dark:border-[#3A3A3C]" />
          <div className="absolute left-1/2 -translate-x-1/2 bottom-0 w-[46%] h-[11%] border border-b-0 border-[#D1D1D6] dark:border-[#3A3A3C]" />
          <div className="relative flex flex-col gap-2 py-3">
            {awayRows.map((row, i) => (
              <div key={`a${i}`} className="flex justify-around px-1">
                {row.map((p) => (
                  <PitchPlayer key={p.id} p={p} side="away" metric={shown} />
                ))}
              </div>
            ))}
            <div className="h-3" />
            {[...homeRows].reverse().map((row, i) => (
              <div key={`h${i}`} className="flex justify-around px-1">
                {row.map((p) => (
                  <PitchPlayer key={p.id} p={p} side="home" metric={shown} />
                ))}
              </div>
            ))}
          </div>
        </div>
        {(['home', 'away'] as const).map((side) => (
          <div key={side} className="space-y-1">
            <p className={`text-[13px] font-semibold ${TEXT}`}>
              {details.teams?.[side]}
              {coach(side) && <span className={`font-normal ${MUTED}`}> · тренер {coach(side)?.name}</span>}
            </p>
            {squadSummary(details.lineups?.[side]?.players ?? []) && (
              <p className={`text-[12.5px] tabular-nums ${MUTED}`}>
                Стартовый состав: {squadSummary(details.lineups?.[side]?.players ?? [])}
              </p>
            )}
            {subs(side).length > 0 && (
              <p className={`text-[12.5px] ${MUTED} leading-snug`}>
                Запасные:{' '}
                {subs(side)
                  .map((p) => `${p.list_name ?? p.name}${p.sub_in_minute ? ` (с ${p.sub_in_minute})` : ''}`)
                  .join(', ')}
              </p>
            )}
            {(details.lineups?.[side]?.missing ?? []).length > 0 && (
              <p className="text-[12.5px] text-[#D93025] dark:text-[#FF453A] leading-snug">
                Не сыграют:{' '}
                {details.lineups?.[side]?.missing
                  .map((m) => `${m.name}${m.reason ? ` — ${m.reason}` : ''}`)
                  .join('; ')}
              </p>
            )}
          </div>
        ))}
        <p className="text-[11.5px] text-[#8E8E93]">
          {predicted
            ? 'Вероятный состав — прогноз поставщика, не официальная заявка.'
            : known
              ? 'Состав опубликован до начала матча.'
              : 'Состав получен после начала матча: известность до игры не подтверждена.'}
        </p>
      </div>
    </Section>
  );
}

export function FootballPlayerStats({ details }: { details: FootballDetails }) {
  const [side, setSide] = useState<'home' | 'away'>('home');
  const cols = details.playerStats?.columns ?? [];
  const players = (details.playerStats?.players ?? []).filter((p) => p.side === side && p.played);
  if (cols.length === 0) return null;
  return (
    <Section title="Статистика игроков" subtitle="только вышедшие на поле">
      <div className="space-y-2">
        <Segmented
          items={[
            { id: 'home', label: details.teams?.home ?? 'Хозяева' },
            { id: 'away', label: details.teams?.away ?? 'Гости' },
          ]}
          value={side}
          onChange={setSide}
        />
        <div className="overflow-x-auto -mx-1">
          <table className="min-w-full text-[12.5px] tabular-nums">
            <thead>
              <tr className={`border-b ${LINE}`}>
                <th className={`sticky left-0 bg-white dark:bg-black text-left font-medium py-1.5 pr-2 ${MUTED}`}>Игрок</th>
                {cols.map((c) => (
                  <th key={c.key} className={`font-medium px-1.5 py-1.5 whitespace-nowrap ${MUTED}`} title={c.label}>
                    {SHORT_LABELS[c.key] ?? c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {players.map((p) => (
                <tr key={p.id} className={`border-b ${LINE} last:border-b-0`}>
                  <td className={`sticky left-0 bg-white dark:bg-black py-1.5 pr-2 whitespace-nowrap ${TEXT}`}>{p.name}</td>
                  {cols.map((c) => (
                    <td key={c.key} className={`text-center px-1.5 ${TEXT}`}>
                      {c.key === 'FS_RATING' && p.values[c.key] != null ? p.values[c.key]!.toFixed(1) : fmt(p.values[c.key], c.unit)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}

const SHORT_LABELS: Record<string, string> = {
  FS_RATING: 'Рейт.',
  MATCH_MINUTES_PLAYED: 'Мин',
  GOALS: 'Г',
  ASSISTS_GOAL: 'А',
  EXPECTED_GOALS: 'xG',
  EXPECTED_ASSISTS: 'xA',
  SHOTS_TOTAL: 'Уд.',
  SHOTS_ON_TARGET: 'В створ',
  PASSES_TOTAL: 'Пас',
  PASSES_ACCURACY: 'Точн.',
  KEY_PASSES: 'Ключ.',
  BIG_CHANCES_CREATED: 'Моменты',
  DRIBBLES_WON: 'Дриб.',
  TACKLES_WON: 'Отб.',
  INTERCEPTIONS: 'Перехв.',
  DUELS_WON: 'Дуэли',
  FOULS_COMMITTED: 'Фолы',
  CARDS_YELLOW: 'ЖК',
  SAVES_TOTAL: 'Сейвы',
  GOALS_PREVENTED: 'Предотвр.',
};

const KIND_LABELS: Record<string, string> = {
  goal: 'Гол',
  own_goal: 'Автогол',
  penalty_goal: 'Пенальти',
  penalty_missed: 'Незабитый пенальти',
  yellow_card: 'Жёлтая карточка',
  red_card: 'Красная карточка',
  second_yellow: 'Вторая жёлтая',
  substitution: 'Замена',
  var: 'VAR',
};

function IncidentIcon({ kind }: { kind: string }) {
  if (kind === 'goal' || kind === 'penalty_goal' || kind === 'own_goal')
    return <IoFootballOutline className={`w-[15px] h-[15px] ${TEXT}`} />;
  if (kind === 'yellow_card') return <span className="inline-block w-[9px] h-[12px] rounded-[2px] bg-[#FFCC00]" />;
  if (kind === 'red_card' || kind === 'second_yellow')
    return <span className="inline-block w-[9px] h-[12px] rounded-[2px] bg-[#FF3B30]" />;
  if (kind === 'substitution') return <IoSwapVertical className="w-[15px] h-[15px] text-[#34C759]" />;
  return <span className={`text-[10px] ${MUTED}`}>•</span>;
}

export function FootballIncidents({ details }: { details: FootballDetails }) {
  const items = details.incidents ?? [];
  if (items.length === 0) return null;
  let lastPeriod: string | null = null;
  return (
    <Section title="События матча" subtitle={details.info?.referee ? `Судья: ${details.info.referee}` : undefined}>
      <div className={`divide-y ${DIVIDE}`}>
        {items.map((it, i) => {
          const header = it.period && it.period !== lastPeriod ? it.period : null;
          lastPeriod = it.period;
          const main = it.players.find((p) => !['assist', 'sub_out', 'not_on_pitch'].includes(p.role)) ?? it.players[0];
          const extra = it.players.filter((p) => p !== main && p.role !== 'not_on_pitch');
          return (
            <div key={i}>
              {header && <p className={`pt-2 pb-1 text-[12px] font-semibold ${MUTED}`}>{header}</p>}
              <div className={`py-1.5 flex items-center gap-2 text-[13px] ${it.side === 'away' ? 'flex-row-reverse text-right' : ''}`}>
                <span className={`w-[38px] shrink-0 tabular-nums ${MUTED} ${it.side === 'away' ? 'text-right' : ''}`}>{it.minute}</span>
                <IncidentIcon kind={it.kind} />
                <div className="min-w-0">
                  <span className={TEXT}>{main?.name ?? KIND_LABELS[it.kind] ?? it.kind}</span>
                  {it.score && <span className={`font-semibold ${TEXT}`}> {it.score}</span>}
                  {extra.length > 0 && (
                    <span className={MUTED}>
                      {' '}
                      ({extra.map((p) => (p.role === 'assist' ? `пас: ${p.name}` : p.role === 'sub_out' ? `ушёл: ${p.name}` : p.name)).join(', ')})
                    </span>
                  )}
                  {it.reason && <span className={MUTED}> · {it.reason}</span>}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </Section>
  );
}

function MetricsColumn({
  m,
  name,
  position,
  scorers,
}: {
  m: FootballTeamMetrics | null;
  name?: string;
  position?: number | null;
  scorers?: NonNullable<FootballDetails['topScorers']>['home'];
}) {
  if (!m) return <p className={`text-[13px] ${MUTED}`}>Нет данных</p>;
  const f5 = m.form.last5;
  const avg = scorers?.season?.AVG_GOALS;
  const homeAway = scorers?.season?.HOME_AWAY_GOALS;
  return (
    <div className="space-y-1 text-[13px]">
      <p className={`font-semibold ${TEXT} truncate`}>{name}</p>
      {position ? (
        <p className={MUTED}>
          Место в таблице: <span className={TEXT}>{position}</span>
        </p>
      ) : null}
      {avg?.text ? (
        <p className={MUTED}>
          Голы за игру (сезон): <span className={TEXT}>{avg.text}</span>
          {homeAway?.text ? (
            <>
              {' '}· {homeAway.label ?? 'Дома/в гостях'}: <span className={TEXT}>{homeAway.text}</span>
            </>
          ) : null}
        </p>
      ) : null}
      {scorers?.topScorers?.length ? (
        <p className={`${MUTED} leading-snug`}>
          Бомбардиры:{' '}
          <span className={TEXT}>
            {scorers.topScorers
              .filter((s) => (s.goals ?? 0) > 0)
              .slice(0, 3)
              .map((s) => `${s.name} ${s.goals}`)
              .join(', ') || '—'}
          </span>
        </p>
      ) : null}
      <p className={MUTED}>
        Форма (5): <span className={`font-mono ${TEXT}`}>{f5?.results ?? '—'}</span>
      </p>
      <p className={MUTED}>
        Мячи за игру: <span className={TEXT}>{f5 ? `${f5.avgGoalsFor} / ${f5.avgGoalsAgainst}` : '—'}</span>
      </p>
      <p className={MUTED}>
        xG / xGA: <span className={TEXT}>{m.xg ? `${m.xg.avg} / ${m.xga?.avg ?? '—'} (${m.xg.matches})` : 'нет данных'}</span>
      </p>
      <p className={MUTED}>
        Отдых: <span className={TEXT}>{m.restDays !== null ? `${m.restDays} дн.` : '—'}</span> · за 14 дн.:{' '}
        <span className={TEXT}>{m.matchesPlayed.last14d}</span>
      </p>
    </div>
  );
}

export function FootballMetrics({ details }: { details: FootballDetails }) {
  if (!details.metrics) return null;
  return (
    <Section title="Показатели перед матчем" subtitle="только матчи до начала игры">
      <div className="grid grid-cols-2 gap-3">
        <MetricsColumn
          m={details.metrics.home}
          name={details.teams?.home}
          position={details.positions?.home}
          scorers={details.topScorers?.home}
        />
        <MetricsColumn
          m={details.metrics.away}
          name={details.teams?.away}
          position={details.positions?.away}
          scorers={details.topScorers?.away}
        />
      </div>
    </Section>
  );
}

const MARKET_LABELS: Record<string, string> = {
  HOME_DRAW_AWAY: '1X2',
  OVER_UNDER: 'Тотал',
  BOTH_TEAMS_TO_SCORE: 'Обе забьют',
  DOUBLE_CHANCE: 'Двойной шанс',
  ASIAN_HANDICAP: 'Азиатская фора',
};
const SELECTION_LABELS: Record<string, string> = {
  home: 'П1',
  draw: 'X',
  away: 'П2',
  over: 'Больше',
  under: 'Меньше',
  yes: 'Да',
  no: 'Нет',
  home_or_draw: '1X',
  draw_or_away: 'X2',
  home_or_away: '12',
};

export function FootballOddsOpenLatest({ details }: { details: FootballDetails }) {
  const rows = (details.odds ?? []).filter(
    (o) =>
      o.scope === 'FULL_TIME' &&
      (o.market === 'HOME_DRAW_AWAY' ||
        o.market === 'BOTH_TEAMS_TO_SCORE' ||
        (o.market === 'OVER_UNDER' && o.line === 2.5)),
  );
  if (rows.length === 0) return null;
  const books = [...new Set(rows.map((r) => r.bookmaker ?? '—'))];
  return (
    <Section title="Начальный и последний коэффициент">
      <div className="space-y-3">
        {books.map((b) => (
          <div key={b}>
            <p className={`text-[13px] font-semibold ${TEXT}`}><BookmakerIcon name={b} size={16} withName /></p>
            <div className={`divide-y ${DIVIDE}`}>
              {rows
                .filter((r) => (r.bookmaker ?? '—') === b)
                .map((r, i) => {
                  const up = r.latest !== null && r.opening !== null && r.latest > r.opening;
                  const down = r.latest !== null && r.opening !== null && r.latest < r.opening;
                  return (
                    <div key={i} className="py-1.5 flex items-center justify-between text-[13px]">
                      <span className={MUTED}>
                        {MARKET_LABELS[r.market] ?? r.market} · {SELECTION_LABELS[r.selection] ?? r.selection}
                        {r.line !== null ? ` ${r.line}` : ''}
                      </span>
                      <span className="tabular-nums">
                        <span className={MUTED}>{r.opening?.toFixed(2) ?? '—'}</span>
                        <span className={MUTED}> → </span>
                        <span
                          className={`font-semibold ${
                            up ? 'text-[#34C759]' : down ? 'text-[#FF3B30]' : TEXT
                          }`}
                        >
                          {r.latest?.toFixed(2) ?? '—'}
                        </span>
                      </span>
                    </div>
                  );
                })}
            </div>
          </div>
        ))}
        <p className="text-[11.5px] text-[#8E8E93]">
          Две точки — открытие линии и последнее обновление.
        </p>
      </div>
    </Section>
  );
}

export function FootballDetailsNotice({ loading, error }: { loading: boolean; error: string | null }) {
  if (loading) return <p className={`text-[13px] ${MUTED} px-1`}>Загрузка подробной статистики…</p>;
  if (error) return <p className="text-[13px] text-[#D93025] px-1">Подробная статистика: {error}</p>;
  return null;
}

/** Что источник не отдаёт — показывается явно, без подстановки данных. */
export function FootballLimitations({ details }: { details: FootballDetails }) {
  const items = (details.limitations ?? []).filter((x) => x.trim().length > 0);
  if (items.length === 0) return null;
  return (
    <Section title="Ограничения данных">
      <ul className={`space-y-1 text-[12.5px] ${MUTED} leading-snug`}>
        {items.map((t, i) => (
          <li key={i}>{t}</li>
        ))}
      </ul>
    </Section>
  );
}
