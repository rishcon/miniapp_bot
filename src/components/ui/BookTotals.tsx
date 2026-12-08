import { BookmakerTotal } from '../../types/analytics';
import { ODDS_STALE_AFTER_MINUTES } from '../../utils/analyticsLogic';
import { BookmakerIcon, bookmakerInfo } from './BookmakerIcon';

/** Котировки конторы устарели: старше порога, пока экспресс не начался (после начала линия не нужна). */
export function isTotalStale(row: BookmakerTotal, now: Date, started: boolean): boolean {
  if (started || !row.available) return false;
  const t = row.fetchedAt ? Date.parse(row.fetchedAt) : NaN;
  return Number.isNaN(t) ? Boolean(row.stale) : now.getTime() - t > ODDS_STALE_AFTER_MINUTES * 60_000;
}

/** Наибольший общий кэф среди контор, у которых есть вся комбинация; свежие котировки важнее устаревших. */
export function bestTotal(rows: BookmakerTotal[], now: Date, started: boolean, prefer?: string | null): BookmakerTotal | null {
  const available = rows.filter((r) => r.available && r.total != null);
  const fresh = available.filter((r) => !isTotalStale(r, now, started));
  const pool = fresh.length ? fresh : available;
  // точное произведение кэфов (общий кэф округлён до 0.01); при равенстве — контора экспресса
  const exact = (r: BookmakerTotal) =>
    Math.round((r.legOdds?.length ? r.legOdds.reduce((a, b) => a * b, 1) : r.total ?? 0) * 1e6);
  const score = (r: BookmakerTotal) => exact(r) * 2 + (prefer && bookmakerKey(r.bookmaker) === bookmakerKey(prefer) ? 1 : 0);
  return pool.reduce<BookmakerTotal | null>((a, b) => (a && score(a) >= score(b) ? a : b), null);
}

function bookmakerKey(name: string): string {
  return name.toLowerCase().replace(/\.(kz|ru)$/, '');
}

/**
 * Общий кэф той же комбинации у каждой конторы (только её собственные коэффициенты): значок и число,
 * наибольший — тёмным полужирным, остальные — серым; «—» — у конторы нет хотя бы одного события.
 */
export function BookTotals({
  rows,
  now,
  started,
  bookmaker,
  className = '',
}: {
  rows?: BookmakerTotal[] | null;
  now: Date;
  started: boolean;
  /** Контора, у которой оформлен экспресс: при равном общем кэфе выделяется она. */
  bookmaker?: string | null;
  className?: string;
}) {
  if (!rows || rows.length < 2) return null;
  const best = bestTotal(rows, now, started, bookmaker);
  return (
    <div className={`flex items-center gap-4 tabular-nums ${className}`} aria-label="Общий кэф у контор">
      {rows.map((r) => {
        const isBest = best?.bookmaker === r.bookmaker;
        const stale = isTotalStale(r, now, started);
        const name = bookmakerInfo(r.bookmaker).name;
        const label = r.available && r.total != null
          ? `${name}: ${r.total.toFixed(2)}${stale ? ', коэффициенты устарели' : ''}${isBest ? ', наибольший' : ''}`
          : `${name}: нет всех событий`;
        return (
          <span key={r.bookmaker} className="inline-flex items-center gap-1.5" title={label} aria-label={label}>
            <BookmakerIcon name={r.bookmaker} size={16} className={r.available ? '' : 'opacity-40'} />
            <span
              className={`text-[15px] ${
                isBest
                  ? 'font-bold text-[#111111] dark:text-[#F5F5F7]'
                  : r.available
                    ? 'font-medium text-[#8E8E93]'
                    : 'text-[#C7C7CC] dark:text-[#48484A]'
              }`}
            >
              {r.available && r.total != null ? r.total.toFixed(2) : '—'}
            </span>
          </span>
        );
      })}
    </div>
  );
}

/** Подпись об устаревших котировках по конторам (для строки «Коэффициенты обновлены…»). */
export function staleBooksNote(rows: BookmakerTotal[] | null | undefined, now: Date, started: boolean): string {
  const names = (rows ?? []).filter((r) => isTotalStale(r, now, started)).map((r) => bookmakerInfo(r.bookmaker).name);
  return names.length ? `устарели: ${names.join(', ')}` : '';
}
