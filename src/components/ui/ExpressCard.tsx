import { useState } from 'react';
import { IoEllipsisHorizontal } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';
import { BookmakerIcon } from './BookmakerIcon';
import { BottomSheet } from './BottomSheet';
import { BookTotals, staleBooksNote } from './BookTotals';
import { SportIcon } from './SportPrimitives';
import { ExpressLeg, ExpressPrediction, LegResultStatus } from '../../types/analytics';
import { formatTimeInTimezone, matchWhere, getNextScheduledCheck, isOddsQuoteStale, legRisk, LegRiskLevel } from '../../utils/analyticsLogic';

interface ExpressCardProps {
  express: ExpressPrediction;
  timezone: string;
  onSelectExpress: (expressId: string) => void;
  onSelectMatch: (matchId: string) => void;
  /** «⋯» → «Заменить»: заменить событие (пока ни один матч экспресса не начался). */
  onReplaceLeg?: (expressId: string, matchId: string) => Promise<void>;
}

export const MUTED = 'text-[#8E8E93]';
/** Собственная модель на проверке: в интерфейсе не показывается до подтверждения пользы. */
const SHOW_MODEL = false;
export const CARD = 'rounded-[16px] bg-[#F2F2F7] dark:bg-[#1C1C1E] overflow-hidden';
export const CARD_DIVIDE = 'divide-y divide-black/[0.07] dark:divide-white/[0.08]';
const LINE = 'border-black/[0.07] dark:border-white/[0.08]';

/** Итог события: с сервера, а если его ещё нет — по времени начала (идёт / ожидает окончания). */
export function legResult(leg: ExpressLeg, now: Date): LegResultStatus {
  if (leg.result?.status) return leg.result.status;
  if (leg.status === 'cancelled') return 'cancelled';
  return Date.parse(leg.startTimeIso) <= now.getTime() ? 'live' : 'pending';
}

export function expressResultStatus(express: ExpressPrediction, now: Date = new Date()): LegResultStatus {
  if (express.result?.status) return express.result.status;
  const legs = express.legs.map((l) => legResult(l, now));
  if (legs.includes('lost')) return 'lost';
  if (legs.includes('live')) return 'live';
  if (legs.includes('pending')) return 'pending';
  return legs.every((s) => s === 'won' || s === 'refund' || s === 'cancelled') && legs.includes('won') ? 'won' : 'pending';
}

const DOT: Record<LegResultStatus, string> = {
  pending: 'bg-[#F5B300]',
  live: 'bg-[#FF9500] dark:bg-[#FF9F0A] animate-pulse',
  won: 'bg-[#157A36] dark:bg-[#30D158]',
  lost: 'bg-[#E5352B] dark:bg-[#FF453A]',
  refund: 'bg-[#C7C7CC] dark:bg-[#636366]',
  cancelled: 'bg-[#C7C7CC] dark:bg-[#636366]',
};

const EXPRESS_LABEL: Record<LegResultStatus, string> = {
  pending: 'Ждёт начала',
  live: 'Идёт',
  won: 'Прошёл',
  lost: 'Не прошёл',
  refund: 'Возврат',
  cancelled: 'Отменён',
};

/** Подсветка блока по итогу — только мягкая заливка, без значков и полос. */
export const TINT: Record<LegResultStatus, { bg: string }> = {
  pending: { bg: 'bg-[#FFCC00]/[0.08] dark:bg-[#FFD60A]/[0.06]' },
  live: { bg: 'bg-[#FF9500]/[0.16] dark:bg-[#FF9F0A]/[0.15]' },
  won: { bg: 'bg-[#34C759]/[0.13] dark:bg-[#30D158]/[0.13]' },
  lost: { bg: 'bg-[#FF3B30]/[0.10] dark:bg-[#FF453A]/[0.14]' },
  refund: { bg: '' },
  cancelled: { bg: '' },
};

/** Время идущего матча: штрих минуты мигает, как на табло. */
export function LiveTime({ label }: { label: string }) {
  if (!label.endsWith('′')) return <>{label}</>;
  return (
    <>
      {label.slice(0, -1)}
      <span className="live-tick">′</span>
    </>
  );
}

/** Сколько прошло с начала: «35′», «1:12» (живой минуты у источника нет). */
export function liveLabel(startIso: string, now: Date): string {
  const min = Math.max(0, Math.floor((now.getTime() - Date.parse(startIso)) / 60_000));
  return min < 60 ? `${min}′` : `${Math.floor(min / 60)}:${String(min % 60).padStart(2, '0')}`;
}

/** Цветная точка итога: жёлтая — ждёт/идёт, зелёная — прошло, красная — нет, серая — возврат/отмена. */
export function ResultDot({ status, size = 10 }: { status: LegResultStatus; size?: number }) {
  return (
    <span
      className={`inline-block shrink-0 rounded-full ${DOT[status] ?? DOT.pending}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    />
  );
}

/** «Winline.ru» → «Winline», «1xBet.kz» → «1xBet». */
export function bookName(name?: string | null): string {
  return (name ?? '').replace(/\.(ru|kz|com)$/i, '');
}

export function expressStarted(express: ExpressPrediction, now: Date): boolean {
  return express.legs.some((l) => Date.parse(l.startTimeIso) <= now.getTime());
}

/** Один раз на экспресс: когда обновлены коэффициенты и у каких контор они устарели. */
export function sourceLine(express: ExpressPrediction, timezone: string, now: Date): string {
  const legs = express.legs;
  const quotes = legs.map((l) => l.oddsQuote).filter((q): q is NonNullable<typeof q> => Boolean(q));
  if (!quotes.length) return '';
  const latest = quotes.reduce((a, b) => (Date.parse(b.fetchedAt) > Date.parse(a.fetchedAt) ? b : a));
  const started = expressStarted(express, now);
  const byBook = staleBooksNote(express.bookmakerTotals, now, started);
  const stale = !byBook && legs.some((l) => l.oddsQuote && Date.parse(l.startTimeIso) > now.getTime() && isOddsQuoteStale(l.oddsQuote, now));
  return `Коэффициенты обновлены в ${formatTimeInTimezone(latest.fetchedAt, timezone)}${byBook ? ` · ${byBook}` : stale ? ' · устарели' : ''}`;
}

function eventsLabel(n: number): string {
  const word = n % 10 === 1 && n % 100 !== 11 ? 'событие' : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? 'события' : 'событий';
  return `${n} ${word}`;
}

export function ExpressCard({
  express,
  timezone,
  onSelectExpress,
  onSelectMatch,
  onReplaceLeg,
  now = new Date(),
}: ExpressCardProps & { now?: Date }) {
  const canReplace = Boolean(onReplaceLeg) && !expressStarted(express, now);
  const result = expressResultStatus(express, now);
  const final = result !== 'pending' && result !== 'live';
  const nextCheck = getNextScheduledCheck(express);
  const extra = [
    !final && nextCheck && Date.parse(nextCheck) > now.getTime() ? `проверка в ${formatTimeInTimezone(nextCheck, timezone)}` : null,
    !final && express.isChanged ? 'изменён' : null,
  ].filter(Boolean);
  return (
    <section aria-label={`${express.title}: ${EXPRESS_LABEL[result]}`} className={CARD}>
      <div className={`relative overflow-hidden result-tint ${TINT[result].bg}`}>
      <button
        type="button"
        onClick={() => {
          triggerHaptic('light');
          onSelectExpress(express.id);
        }}
        className="w-full text-left px-4 pt-3.5 pb-3 flex items-center justify-between gap-3 pressable"
      >
        <div className="min-w-0">
          <h2 className="text-[18px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
            {express.title}
            <span className="ml-2 text-[14px] font-medium text-[#8E8E93]">{eventsLabel(express.legs.length)}</span>
          </h2>
          <p className="mt-0.5 text-[15px] leading-snug">
            <span className="font-medium text-[#3C3C43] dark:text-[#EBEBF5]/80">{EXPRESS_LABEL[result]}</span>
            {extra.length > 0 && <span className={MUTED}> · {extra.join(' · ')}</span>}
          </p>
        </div>
        <span className="shrink-0 text-right">
          <span className="block text-[26px] leading-none font-bold tabular-nums tracking-tight text-[#111111] dark:text-[#F5F5F7]">
            {express.totalOdds.toFixed(2)}
          </span>
          <span className="block mt-1 text-[12px] font-medium text-[#8E8E93]">общий кэф</span>
        </span>
      </button>

      <BookTotals rows={express.bookmakerTotals} bookmaker={express.bookmaker} now={now} started={expressStarted(express, now)} className="px-4 pb-3" />
      </div>

      <div className={`${CARD_DIVIDE} border-y ${LINE}`}>
        {express.legs.map((leg) => (
          <LegRow
            key={leg.id}
            leg={leg}
            timezone={timezone}
            onSelectMatch={onSelectMatch}
            now={now}
            onReplace={canReplace && onReplaceLeg ? () => onReplaceLeg(express.id, leg.matchId) : undefined}
          />
        ))}
      </div>

      {sourceLine(express, timezone, now) && (
        <p className={`px-4 py-2.5 text-[13px] tabular-nums ${MUTED}`}>{sourceLine(express, timezone, now)}</p>
      )}
    </section>
  );
}

/** Строка события: точка итога; команды и коэффициент; исход и время (или счёт). */
export function LegRow({
  leg,
  timezone,
  onSelectMatch,
  now = new Date(),
  detailed = false,
  onReplace,
}: {
  leg: ExpressLeg;
  timezone: string;
  onSelectMatch: (matchId: string) => void;
  now?: Date;
  /** Заменить это событие (кнопка «⋯»); нет — кнопки нет. */
  onReplace?: () => Promise<void>;
  /** Показывать турнир и источник коэффициента (экран экспресса). */
  detailed?: boolean;
}) {
  const status = legResult(leg, now);
  const score = leg.result?.actualScore;
  const statusText = { live: 'идёт', won: 'прошло', lost: 'не прошло', refund: 'возврат', cancelled: 'снято', pending: null }[status];
  const right = score || (status === 'live' ? liveLabel(leg.startTimeIso, now) : formatTimeInTimezone(leg.startTimeIso, timezone));
  const risk = status === 'pending' || status === 'live' ? legRisk(leg) : null;
  const [menuOpen, setMenuOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const doReplace = async () => {
    if (!onReplace) return;
    setBusy(true);
    setError(null);
    try {
      await onReplace();
      triggerHaptic('success');
      setMenuOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось заменить событие.');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={`relative flex items-stretch result-tint ${TINT[status].bg}`}>
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light');
        onSelectMatch(leg.matchId);
      }}
      aria-label={`${leg.participantA} — ${leg.participantB}, ${leg.outcomeText}${statusText ? `, ${statusText}` : ''}`}
      className={`relative overflow-hidden flex-1 min-w-0 text-left ${onReplace ? 'pl-4 pr-1' : 'px-4'} py-3 flex items-center gap-3 pressable ${status === 'live' ? 'live-sheen' : ''}`}
    >
      <div className="min-w-0 flex-1">
        <p className={`mb-0.5 flex items-center gap-1.5 text-[13px] ${MUTED} min-w-0`}>
          <SportIcon sport={leg.sport} className="w-[13px] h-[13px] shrink-0" />
          <span className="truncate">{matchWhere(leg)}</span>
        </p>
        <div className="flex items-baseline justify-between gap-3">
          <span className="min-w-0 flex items-center gap-1.5">
            <span className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
              {leg.participantA} — {leg.participantB}
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5 text-[17px] font-semibold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
            {leg.oddsQuote?.bookmaker && <BookmakerIcon name={leg.oddsQuote.bookmaker} size={18} />}
            {leg.odds.toFixed(2)}
          </span>
        </div>
        <div className="mt-0.5 flex items-baseline justify-between gap-3">
          <span className="text-[15px] leading-snug text-[#3C3C43] dark:text-[#EBEBF5]/75 min-w-0">
            {leg.outcomeText}
            {risk && <RiskTag level={risk.level} pct={risk.pct} label={risk.label} />}
          </span>
          <span className={`text-[15px] tabular-nums shrink-0 ${score || status === 'live' ? 'font-semibold text-[#111111] dark:text-[#F5F5F7]' : MUTED}`}>
            {status === 'live' && !score ? <LiveTime label={right} /> : right}
            {status === 'live' && score && (
              <span className="ml-1.5 text-[13px] font-medium text-[#3C3C43] dark:text-[#EBEBF5]/70">
                <LiveTime label={leg.result?.clock || liveLabel(leg.startTimeIso, now)} />
              </span>
            )}
          </span>
        </div>
        {detailed && (
          <div className={`mt-1 space-y-1 text-[13px] tabular-nums ${MUTED}`}>
            {SHOW_MODEL && leg.modelCheck && (
              <p>
                Рынок {Math.round(leg.modelCheck.marketPct)}% · модель {Math.round(leg.modelCheck.modelPct)}%
                {leg.modelCheck.agrees ? ' · согласна' : ' · не согласна'}
              </p>
            )}
            {leg.oddsCompare && leg.oddsCompare.length > 1 && (
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
                {leg.oddsCompare.map((c, i) => (
                  <span key={c.bookmaker} className={`inline-flex items-center gap-1 ${i === 0 ? 'font-semibold text-[#111111] dark:text-[#F5F5F7]' : ''}`}>
                    <BookmakerIcon name={c.bookmaker} size={14} />
                    {c.odds.toFixed(2)}
                  </span>
                ))}
              </p>
            )}
          </div>
        )}
      </div>
    </button>
    {onReplace && (
      <button
        type="button"
        onClick={() => {
          triggerHaptic('light');
          setError(null);
          setMenuOpen(true);
        }}
        aria-label={`Действия с событием ${leg.participantA} — ${leg.participantB}`}
        className="shrink-0 w-11 flex items-center justify-center text-[#8E8E93] pressable"
      >
        <IoEllipsisHorizontal className="w-[20px] h-[20px]" aria-hidden="true" />
      </button>
    )}
    {onReplace && (
      <BottomSheet open={menuOpen} title="Событие" onClose={() => !busy && setMenuOpen(false)} applyLabel="Закрыть" onApply={() => !busy && setMenuOpen(false)}>
        <div className="px-4 py-4 space-y-4">
          <div>
            <p className="text-[17px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{leg.participantA} — {leg.participantB}</p>
            <p className="mt-0.5 text-[15px] text-[#3C3C43] dark:text-[#EBEBF5]/75">
              {leg.outcomeText} · {leg.odds.toFixed(2)}
              {risk && <RiskTag level={risk.level} pct={risk.pct} label={risk.label} />}
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => void doReplace()}
            className="w-full min-h-[50px] rounded-[12px] bg-[#F2F2F7] dark:bg-[#2C2C2E] text-[17px] font-semibold text-[#007AFF] dark:text-[#0A84FF] pressable disabled:opacity-60"
          >
            {busy ? 'Подбираем замену…' : 'Заменить событие'}
          </button>
          <p className={`text-[13px] leading-snug ${MUTED}`}>
            Если считаете, что событие не пройдёт, бот заменит только его: возьмёт самый вероятный по рынку исход
            другого матча этого дня, чтобы общий кэф остался не ниже порога экспресса. Остальные события не меняются.
          </p>
          {error && <p className="text-[14px] text-[#E5352B] dark:text-[#FF453A]">{error}</p>}
        </div>
      </BottomSheet>
    )}
    </div>
  );
}

const RISK_TONE: Record<LegRiskLevel, string> = {
  low: 'text-[#8E8E93]',
  mid: 'text-[#B25000] dark:text-[#FF9F0A]',
  high: 'text-[#D70015] dark:text-[#FF453A]',
};

/** Риск события по оценке рынка: «Надёжно 70%», «Средний риск 58%», «Риск 49%». */
export function RiskTag({ level, pct, label }: { level: LegRiskLevel; pct: number; label: string }) {
  return (
    <span className={`ml-1.5 whitespace-nowrap text-[13px] font-medium tabular-nums ${RISK_TONE[level]}`}>
      · {label} {Math.round(pct)}%
    </span>
  );
}
