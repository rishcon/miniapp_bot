import { BookmakerIcon } from './ui/BookmakerIcon';
import { useEffect, useMemo, useState } from 'react';
import { sportiqApi } from '../services/api';
import type { MatchItem, OddsTable as OddsTableData, OddsTableMarket, OddsTableRow } from '../types/analytics';

const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';
const DIVIDE = 'divide-[#E5E5EA] dark:divide-[#2C2C2E]';
/** Линий тотала/форы вокруг основной, которые видны без раскрытия. */
const MAIN_LINES_AROUND = 1;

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
  for (const [line, rows] of byLine) {
    if (rows.length < 2) continue;
    const book = bookmakers.find((b) => rows.every((r) => r.quotes[b] !== undefined));
    if (!book) continue;
    const diff = Math.abs(rows[0].quotes[book] - rows[1].quotes[book]);
    if (!best || diff < best.diff) best = { line, diff };
  }
  return best?.line ?? null;
}

function MarketBlock({ market, bookmakers }: { market: OddsTableMarket; bookmakers: string[] }) {
  const [expanded, setExpanded] = useState(false);
  const books = bookmakers.filter((b) => market.rows.some((r) => r.quotes[b] !== undefined));

  const visibleRows = useMemo(() => {
    if (expanded || market.market === 'win') return market.rows;
    const main = mainLine(market, books);
    if (main === null) return market.rows.slice(0, 6);
    const lines = [...new Set(market.rows.map((r) => (market.market === 'handicap' && r.side === 'away' ? -(r.line ?? 0) : r.line ?? 0)))]
      .sort((a, b) => a - b);
    const idx = lines.indexOf(main);
    const keep = new Set(lines.slice(Math.max(0, idx - MAIN_LINES_AROUND), idx + MAIN_LINES_AROUND + 1));
    return market.rows.filter((r) => keep.has(market.market === 'handicap' && r.side === 'away' ? -(r.line ?? 0) : r.line ?? 0));
  }, [expanded, market, books]);

  const hidden = market.rows.length - visibleRows.length;

  return (
    <div className="space-y-1">
      <h3 className="text-[12.5px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{market.title}</h3>
      <div className="overflow-x-auto">
        <table className="w-full text-[12.5px] tabular-nums">
          <thead>
            <tr className={MUTED}>
              <th className="text-left font-normal py-1 pr-2">Исход</th>
              {books.map((b) => (
                <th key={b} className="text-right font-normal py-1 pl-2 whitespace-nowrap">
                  <BookmakerIcon name={b} size={16} withName />
                </th>
              ))}
            </tr>
          </thead>
          <tbody className={`divide-y ${DIVIDE}`}>
            {visibleRows.map((r) => {
              const values = books.map((b) => r.quotes[b]).filter((v): v is number => v !== undefined);
              const top = values.length > 1 ? Math.max(...values) : null;
              return (
                <tr key={`${r.side}:${r.line}`}>
                  <td className="py-1.5 pr-2 text-[#111111] dark:text-[#F5F5F7]">{r.label}</td>
                  {books.map((b) => {
                    const v = r.quotes[b];
                    return (
                      <td
                        key={b}
                        className={`py-1.5 pl-2 text-right ${
                          v !== undefined && v === top ? 'font-semibold text-[#111111] dark:text-[#F5F5F7]' : 'text-[#3A3A3C] dark:text-[#AEAEB2]'
                        }`}
                      >
                        {v !== undefined ? v.toFixed(2) : '—'}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {(hidden > 0 || expanded) && market.market !== 'win' && (
        <button
          type="button"
          onClick={() => setExpanded((x) => !x)}
          className="text-[12.5px] text-[#007AFF] dark:text-[#0A84FF]"
        >
          {expanded ? 'Свернуть' : `Все линии (${market.rows.length})`}
        </button>
      )}
    </div>
  );
}

export function OddsTableView({
  table,
  loading,
  error,
  formatTime,
}: {
  table: OddsTableData | null;
  loading: boolean;
  error: string | null;
  formatTime: (iso: string) => string;
}) {
  if (loading && !table) return <p className={`text-[13px] ${MUTED}`}>Загружаю коэффициенты…</p>;
  if (error) return <p className={`text-[13px] ${MUTED}`}>{error}</p>;
  if (!table || !table.available) {
    return <p className={`text-[13.5px] ${MUTED}`}>{table?.note ?? 'Коэффициенты по матчу ещё не получены.'}</p>;
  }
  return (
    <div className="space-y-4">
      <p className={`text-[11.5px] ${MUTED}`}>
        {table.source} · получено {table.fetchedAt ? formatTime(table.fetchedAt) : '—'}. Жирным — лучший коэффициент
        исхода. Значения — на момент последнего запроса SPORTIQ, не в реальном времени.
      </p>
      {table.markets.map((m) => (
        <MarketBlock key={m.id} market={m} bookmakers={table.bookmakers} />
      ))}
    </div>
  );
}
