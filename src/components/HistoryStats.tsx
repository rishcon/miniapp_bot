import { useMemo, useState } from 'react';
import { triggerHaptic } from '../services/telegram';
import { BookmakerIcon } from './ui/BookmakerIcon';
import { HistoryStatus, PredictionOutcomeType, SportId } from '../types/analytics';
import { BookmakerStat, computeHistorySummaryStats, formatDisplayDate, OUTCOME_TYPE_LABELS, SPORT_LABELS } from '../utils/analyticsLogic';

/**
 * Статистика «Истории»: проходимость, столбцы по дням (прошло/не прошло), разбивки по видам спорта
 * и типам исходов. Цвета статусов проверены валидатором палитры (светлая/тёмная тема) и всегда идут
 * вместе с подписью/числом и постоянным порядком частей столбца (прошло — снизу).
 */
export interface StatItem {
  date: string;
  status: HistoryStatus;
  sports: SportId[];
  outcomeType?: PredictionOutcomeType;
}

const WON = 'bg-[#157A36] dark:bg-[#127A36]';
const LOST = 'bg-[#FF7A6E] dark:bg-[#EE6A5F]';
const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';
const MAX_DAYS = 14;

function pct(won: number, lost: number): number | null {
  return won + lost ? Math.round((won / (won + lost)) * 100) : null;
}

function Breakdown({ title, rows }: { title: string; rows: Array<{ key: string; label: string; won: number; lost: number }> }) {
  if (rows.length === 0) return null;
  return (
    <div className="space-y-2">
      <h3 className="text-[15px] font-semibold">{title}</h3>
      <div className="space-y-2.5">
        {rows.map((r) => {
          const p = pct(r.won, r.lost);
          return (
            <div key={r.key} className="space-y-1">
              <div className="flex items-baseline justify-between gap-2 text-[16px]">
                <span className="text-[#111111] dark:text-[#F5F5F7] truncate">{r.label}</span>
                <span className="tabular-nums shrink-0">
                  <span className={`text-[14px] ${MUTED}`}>
                    {r.won} из {r.won + r.lost}
                  </span>{' '}
                  <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">{p === null ? '—' : `${p}%`}</span>
                </span>
              </div>
              <div className="h-1.5 rounded-full bg-[#7676801F] dark:bg-[#7676803D] overflow-hidden" aria-hidden="true">
                <div className={`h-full rounded-full ${WON} transition-[width] duration-500`} style={{ width: `${p ?? 0}%` }} />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function HistoryStats({
  items,
  kind,
  periodFrom,
  periodTo,
  footnotes,
  books = [],
}: {
  books?: BookmakerStat[];
  items: StatItem[];
  kind: 'expresses' | 'events';
  periodFrom: string;
  periodTo: string;
  footnotes?: string[];
}) {
  const stats = computeHistorySummaryStats(items.map((i) => i.status));
  const [activeDay, setActiveDay] = useState<string | null>(null);

  const days = useMemo(() => {
    const by = new Map<string, { won: number; lost: number }>();
    for (const i of items) {
      if (i.status !== 'won' && i.status !== 'lost') continue;
      const d = by.get(i.date) ?? { won: 0, lost: 0 };
      d[i.status] += 1;
      by.set(i.date, d);
    }
    return [...by.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .slice(-MAX_DAYS)
      .map(([date, v]) => ({ date, ...v }));
  }, [items]);
  const maxDay = Math.max(1, ...days.map((d) => d.won + d.lost));

  const bySport = useMemo(() => {
    const m = new Map<SportId, { won: number; lost: number }>();
    for (const i of items) {
      if (i.status !== 'won' && i.status !== 'lost') continue;
      for (const s of new Set(i.sports)) {
        const v = m.get(s) ?? { won: 0, lost: 0 };
        v[i.status] += 1;
        m.set(s, v);
      }
    }
    return [...m.entries()]
      .map(([s, v]) => ({ key: s, label: SPORT_LABELS[s], ...v }))
      .sort((a, b) => b.won + b.lost - (a.won + a.lost));
  }, [items]);

  const byType = useMemo(() => {
    if (kind !== 'events') return [];
    const m = new Map<PredictionOutcomeType, { won: number; lost: number }>();
    for (const i of items) {
      if (!i.outcomeType || (i.status !== 'won' && i.status !== 'lost')) continue;
      const v = m.get(i.outcomeType) ?? { won: 0, lost: 0 };
      v[i.status] += 1;
      m.set(i.outcomeType, v);
    }
    return [...m.entries()]
      .map(([t, v]) => ({ key: t, label: OUTCOME_TYPE_LABELS[t], ...v }))
      .sort((a, b) => b.won + b.lost - (a.won + a.lost));
  }, [items, kind]);

  const active = days.find((d) => d.date === activeDay) ?? null;
  const unit = kind === 'expresses' ? 'экспрессов' : 'событий';

  return (
    <section aria-label="Статистика" className="space-y-5">
      {/* Главное число */}
      <div className="flex items-end justify-between gap-4">
        <div>
          <div className={`text-[15px] ${MUTED}`}>Проходимость</div>
          <div className="text-[40px] leading-none font-bold tracking-tight tabular-nums text-[#111111] dark:text-[#F5F5F7]">
            {stats.accuracyPct === null ? '—' : `${Math.round(stats.accuracyPct)}%`}
          </div>
          <div className={`mt-1 text-[15px] tabular-nums ${MUTED}`}>
            {stats.won} из {stats.decidedTotal} рассчитанных {unit}
          </div>
        </div>
        <div className={`text-right text-[15px] tabular-nums space-y-0.5 ${MUTED}`}>
          <div>
            <span className={`inline-block w-2 h-2 rounded-[2px] mr-1.5 ${WON}`} aria-hidden="true" />
            прошло <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">{stats.won}</span>
          </div>
          <div>
            <span className={`inline-block w-2 h-2 rounded-[2px] mr-1.5 ${LOST}`} aria-hidden="true" />
            не прошло <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">{stats.lost}</span>
          </div>
          {(stats.pending > 0 || stats.refund > 0) && (
            <div>
              ждёт {stats.pending}
              {stats.refund > 0 && ` · возврат ${stats.refund}`}
            </div>
          )}
        </div>
      </div>

      {/* По дням */}
      {days.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[15px] font-semibold">По дням</h3>
            <span className={`text-[12px] tabular-nums ${MUTED}`} aria-live="polite">
              {active
                ? `${formatDisplayDate(active.date).slice(0, 5)}: прошло ${active.won}, не прошло ${active.lost}`
                : ''}
            </span>
          </div>
          <div className="flex items-stretch gap-1.5">
            {days.map((d, idx) => {
              const h = ((d.won + d.lost) / maxDay) * 100;
              const sel = d.date === activeDay;
              const showLabel = days.length <= 7 || idx === 0 || idx === days.length - 1 || idx % 4 === 0;
              return (
                <button
                  key={d.date}
                  type="button"
                  aria-label={`${formatDisplayDate(d.date)}: прошло ${d.won}, не прошло ${d.lost}`}
                  onClick={() => {
                    triggerHaptic('selection');
                    setActiveDay(sel ? null : d.date);
                  }}
                  className={`flex-1 min-w-0 max-w-[44px] flex flex-col items-stretch transition-opacity duration-200 ${
                    activeDay && !sel ? 'opacity-40' : ''
                  }`}
                >
                  <span className="h-[96px] flex flex-col justify-end border-b border-[#E5E5EA] dark:border-[#2C2C2E]">
                    <span className="flex flex-col justify-end gap-[2px] w-full" style={{ height: `${h}%` }}>
                      {d.lost > 0 && <span className={`w-full rounded-t-[4px] ${LOST}`} style={{ flexGrow: d.lost }} />}
                      {d.won > 0 && (
                        <span className={`w-full ${d.lost ? '' : 'rounded-t-[4px]'} ${WON}`} style={{ flexGrow: d.won }} />
                      )}
                    </span>
                  </span>
                  <span className={`mt-1 h-3.5 text-[11px] text-center tabular-nums ${MUTED}`}>
                    {showLabel ? formatDisplayDate(d.date).slice(0, 5) : ''}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {books.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[15px] font-semibold">По конторам</h3>
            <span className={`text-[12px] ${MUTED}`}>итог при ставке 1 на каждый</span>
          </div>
          <div className="space-y-2">
            {books.map((b) => (
              <div key={b.bookmaker} className="flex items-baseline justify-between gap-2 text-[16px] tabular-nums">
                <span className="inline-flex items-center gap-2 min-w-0">
                  <BookmakerIcon name={b.bookmaker} size={18} withName className="text-[#111111] dark:text-[#F5F5F7]" />
                  <span className={`text-[14px] ${MUTED}`}>
                    {b.won} из {b.settled}
                  </span>
                </span>
                <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                  {b.profit > 0 ? '+' : b.profit < 0 ? '−' : ''}
                  {Math.abs(b.profit).toFixed(2)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      <Breakdown title="По видам спорта" rows={bySport} />
      <Breakdown title="По типам исходов" rows={byType} />

      {footnotes && footnotes.length > 0 && (
        <div className={`space-y-0.5 text-[13px] ${MUTED}`}>
          {footnotes.map((f) => (
            <p key={f}>{f}</p>
          ))}
        </div>
      )}
    </section>
  );
}
