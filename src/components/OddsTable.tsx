import { BookmakerIcon } from './ui/BookmakerIcon';
import { useEffect, useState } from 'react';
import { sportiqApi } from '../services/api';
import type { MatchItem, OddsTable as OddsTableData, OddsTableMarket, OddsTableRow } from '../types/analytics';

const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';

/** Таблица текущих коэффициентов матча: загружается при открытии вкладки и после «Обновить». */
export function useOddsTable(match: MatchItem, active: boolean, reloadKey = 0) {
  const [table, setTable] = useState<OddsTableData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    sportiqApi
      .fetchMatchOdds(match.id)
      .then((res) => {
        if (!cancelled) setTable(res.table);
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'Не удалось загрузить коэффициенты');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [match.id, active, reloadKey]);

  return { table, loading, error };
}

/** Основная линия — та, где коэффициенты сторон ближе всего друг к другу (у первого букмекера, где есть обе). */
function mainLine(market: OddsTableMarket, bookmakers: string[]): number | null {
  const byLine = new Map<number, OddsTableRow[]>();
  for (const r of market.rows) {
    if (r.line === null) continue;
    const key = market.market === 'handicap' && r.side === 'away' ? -r.line : r.line;
    byLine.set(key, [...(byLine.get(key) ?? []), r]);
  }
  let best: { line: number; diff: number } | null = null;
  // линии с половиной (2.5, −1.5) привычнее и без возврата — если есть, выбираем среди них
  const hasHalf = [...byLine.entries()].some(([l, rows]) => rows.length >= 2 && Math.abs(l % 1) === 0.5);
  for (const [line, rows] of byLine) {
    if (rows.length < 2) continue;
    if (hasHalf && Math.abs(line % 1) !== 0.5) continue;
    const book = bookmakers.find((b) => rows.every((r) => r.quotes[b] !== undefined));
    if (!book) continue;
    const diff = Math.abs(rows[0].quotes[book] - rows[1].quotes[book]);
    if (!best || diff < best.diff) best = { line, diff };
  }
  return best?.line ?? null;
}

const KIND_ORDER = ['win', 'total', 'handicap', 'individual_total', 'btts'] as const;
const KIND_TITLE: Record<string, string> = {
  win: 'Исход',
  total: 'Тотал',
  handicap: 'Фора',
  individual_total: 'Индивидуальный тотал',
  btts: 'Обе забьют',
};
/** У баскетбола, волейбола и тенниса основной рынок — «матч» (с овертаймом / по очкам / по геймам). */
const MATCH_FIRST = new Set(['basketball', 'volleyball', 'tennis']);

function lineKey(market: OddsTableMarket, r: OddsTableRow): number {
  return market.market === 'handicap' && r.side === 'away' ? -(r.line ?? 0) : r.line ?? 0;
}

/** Основной рынок каждого вида (исход, тотал, фора) и у тотала/форы — только основная линия. */
function mainSections(table: OddsTableData, sport: string): Array<{ title: string; rows: OddsTableRow[] }> {
  const out: Array<{ title: string; rows: OddsTableRow[] }> = [];
  for (const kind of KIND_ORDER) {
    const candidates = table.markets.filter((m) => m.market === kind);
    if (!candidates.length) continue;
    const market =
      candidates.find((m) => (MATCH_FIRST.has(sport) ? m.period !== 'regular_time' : m.period === 'regular_time')) ?? candidates[0];
    let rows = market.rows;
    if (kind === 'individual_total') {
      // основная линия — отдельно для каждой команды
      rows = (['home_', 'away_'] as const).flatMap((team) => {
        const part = { ...market, rows: market.rows.filter((r) => r.side.startsWith(team)) };
        const main = mainLine(part, table.bookmakers);
        return main === null ? [] : part.rows.filter((r) => r.line === main);
      });
    } else if (kind !== 'win' && kind !== 'btts') {
      const main = mainLine(market, table.bookmakers);
      if (main === null) continue;
      rows = market.rows.filter((r) => lineKey(market, r) === main);
    }
    if (rows.length) out.push({ title: KIND_TITLE[kind], rows });
  }
  return out;
}

export function OddsTableView({
  table,
  loading,
  error,
  formatTime,
  sport,
}: {
  table: OddsTableData | null;
  loading: boolean;
  error: string | null;
  formatTime: (iso: string) => string;
  sport: string;
}) {
  if (loading && !table) return <p className={`text-[15px] ${MUTED}`}>Загружаю коэффициенты…</p>;
  if (error) return <p className={`text-[15px] ${MUTED}`}>{error}</p>;
  if (!table || !table.available) {
    return <p className={`text-[15px] ${MUTED}`}>Коэффициенты по матчу ещё не получены.</p>;
  }
  const sections = mainSections(table, sport);
  const books = table.bookmakers.filter((b) => sections.some((s) => s.rows.some((r) => r.quotes[b] !== undefined)));
  if (!sections.length) return <p className={`text-[15px] ${MUTED}`}>Коэффициенты по матчу ещё не получены.</p>;
  return (
    <div className="space-y-2">
      <div className="rounded-[16px] bg-[#F2F2F7] dark:bg-[#1C1C1E] overflow-hidden">
        <table className="w-full tabular-nums">
          <thead>
            <tr>
              <th className="text-left px-4 pt-3 pb-2" />
              {books.map((b) => (
                <th key={b} className="w-[64px] pt-3 pb-2 pr-4 last:pr-4">
                  <span className="flex justify-end">
                    <BookmakerIcon name={b} size={22} />
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          {sections.map((s) => (
            <tbody key={s.title} className="border-t border-black/[0.07] dark:border-white/[0.08]">
              <tr>
                <td colSpan={books.length + 1} className="px-4 pt-2.5 pb-0.5 text-[13px] font-semibold text-[#8E8E93]">
                  {s.title}
                </td>
              </tr>
              {s.rows.map((r) => {
                const values = books.map((b) => r.quotes[b]).filter((v): v is number => v !== undefined);
                const top = values.length > 1 ? Math.max(...values) : null;
                return (
                  <tr key={`${r.side}:${r.line}`}>
                    <td className="px-4 py-2 text-[15px] text-[#111111] dark:text-[#F5F5F7] leading-snug">{r.label}</td>
                    {books.map((b) => {
                      const v = r.quotes[b];
                      const best = v !== undefined && v === top;
                      return (
                        <td key={b} className="py-2 pr-4 text-right">
                          <span
                            className={`inline-block min-w-[48px] px-1.5 py-0.5 rounded-[8px] text-[16px] ${
                              best
                                ? 'font-bold text-[#111111] dark:text-[#F5F5F7] bg-white dark:bg-[#3A3A3C]'
                                : 'text-[#6E6E73] dark:text-[#AEAEB2]'
                            }`}
                          >
                            {v !== undefined ? v.toFixed(2) : '—'}
                          </span>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          ))}
        </table>
      </div>
      <p className={`px-1 text-[13px] ${MUTED}`}>
        Обновлено {table.fetchedAt ? formatTime(table.fetchedAt) : '—'} · выделен лучший коэффициент
      </p>
    </div>
  );
}
