import { IoChevronForward } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';
import { ExpressLeg, ExpressPrediction, LegResultStatus, PredictionStatus } from '../../types/analytics';
import {
  formatRussianEventCount,
  formatTimeInTimezone,
  getNextScheduledCheck,
  isOddsQuoteStale,
  PREDICTION_STATUS_LABELS,
  SPORT_LABELS,
} from '../../utils/analyticsLogic';
import {
  CountryFlag,
  OddsValue,
  PlayerAvatar,
  ResultBadge,
  SportIcon,
  TeamLogo,
} from './SportPrimitives';

interface ExpressCardProps {
  express: ExpressPrediction;
  timezone: string;
  onSelectExpress: (expressId: string) => void;
  onSelectMatch: (matchId: string) => void;
}

const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';

function Side({ leg, side }: { leg: ExpressLeg; side: 'A' | 'B' }) {
  const name = side === 'A' ? leg.participantA : leg.participantB;
  return leg.sport === 'tennis' ? (
    <PlayerAvatar
      name={name}
      photoUrl={side === 'A' ? leg.participantAPhotoUrl : leg.participantBPhotoUrl}
      country={side === 'A' ? leg.participantACountry : leg.participantBCountry}
      size="sm"
    />
  ) : (
    <TeamLogo name={name} logoUrl={side === 'A' ? leg.participantALogoUrl : leg.participantBLogoUrl} size="sm" />
  );
}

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

/** Готовность отчёта/события — короткий серый текст (цветная метка — у итога). */
function Readiness({ status, isChanged }: { status: PredictionStatus; isChanged?: boolean }) {
  const label = status === 'awaiting_recheck' ? 'ожидает проверки' : PREDICTION_STATUS_LABELS[status].toLowerCase();
  return (
    <span>
      {label}
      {isChanged && status !== 'changed' && <span> · изменён</span>}
    </span>
  );
}

/** Источник и время коэффициента (ТЗ: показывать всегда; предупреждение — только если устарел до начала матча). */
function OddsSource({ leg, timezone, now }: { leg: ExpressLeg; timezone: string; now: Date }) {
  const q = leg.oddsQuote;
  if (!q) return <span>источник не указан</span>;
  const started = Date.parse(leg.startTimeIso) <= now.getTime();
  const stale = !started && isOddsQuoteStale(q, now);
  return (
    <span>
      {q.bookmaker} {formatTimeInTimezone(q.fetchedAt, timezone)}
      {stale && ' · устарел'}
    </span>
  );
}

export function ExpressCard({
  express,
  timezone,
  onSelectExpress,
  onSelectMatch,
  now = new Date(),
}: ExpressCardProps & { now?: Date }) {
  const nextCheck = getNextScheduledCheck(express);
  const result = expressResultStatus(express, now);
  const final = result !== 'pending' && result !== 'live';
  return (
    <section aria-label={express.title} className="space-y-1">
      {/* Шапка: название, итог, общий коэффициент */}
      <button
        type="button"
        onClick={() => {
          triggerHaptic('light');
          onSelectExpress(express.id);
        }}
        className="w-full text-left flex items-start justify-between gap-3 pb-1 pressable"
      >
        <div className="min-w-0 space-y-1.5">
          <div className="flex items-baseline gap-2">
            <h2 className="text-[20px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">{express.title}</h2>
            <span className={`text-[13px] tabular-nums ${MUTED}`}>{formatRussianEventCount(express.legs.length)}</span>
          </div>
          <div className={`flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] ${MUTED}`}>
            <ResultBadge status={result} wonLabel="Прошёл" lostLabel="Не прошёл" />
            {!final && <Readiness status={express.status} isChanged={express.isChanged} />}
            {nextCheck && Date.parse(nextCheck) > now.getTime() && (
              <span className="tabular-nums">проверка в {formatTimeInTimezone(nextCheck, timezone)}</span>
            )}
          </div>
        </div>
        <div className="text-right shrink-0">
          <OddsValue odds={express.totalOdds} size="lg" />
          <span className={`block text-[11px] ${MUTED}`}>общий кэф</span>
        </div>
      </button>

      {/* События */}
      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
        {express.legs.map((leg) => (
          <LegRow key={leg.id} leg={leg} timezone={timezone} onSelectMatch={onSelectMatch} now={now} />
        ))}
      </div>
    </section>
  );
}

/** Строка события экспресса: турнир и время, команды, исход и коэффициент, итог и готовность. */
export function LegRow({
  leg,
  timezone,
  onSelectMatch,
  now = new Date(),
  index,
}: {
  leg: ExpressLeg;
  timezone: string;
  onSelectMatch: (matchId: string) => void;
  now?: Date;
  index?: number;
}) {
  return (
    <button
                        type="button"
            onClick={() => {
              triggerHaptic('light');
              onSelectMatch(leg.matchId);
            }}
            className="w-full text-left py-3 flex items-center gap-2 pressable"
          >
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className={`flex items-center justify-between gap-2 text-[12px] ${MUTED}`}>
                <span className="inline-flex items-center gap-1.5 min-w-0">
                  <SportIcon sport={leg.sport} className="w-3.5 h-3.5 shrink-0" />
                  <CountryFlag country={leg.country} code={leg.countryCode} />
                  <span className="truncate" title={SPORT_LABELS[leg.sport]}>
                    {index !== undefined ? `${index}. ` : ''}
                    {leg.tournament}
                  </span>
                </span>
                <span className="tabular-nums shrink-0">{formatTimeInTimezone(leg.startTimeIso, timezone)}</span>
              </div>

              <div className="flex items-center gap-2 min-w-0">
                <span className="flex gap-1 shrink-0">
                  <Side leg={leg} side="A" />
                  <Side leg={leg} side="B" />
                </span>
                <span className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug truncate">
                  {leg.participantA} — {leg.participantB}
                </span>
              </div>

              <div className="flex items-center justify-between gap-3">
                <span className="text-[14px] text-[#111111] dark:text-[#F5F5F7] leading-snug min-w-0">{leg.outcomeText}</span>
                <OddsValue odds={leg.odds} size="md" className="shrink-0" />
              </div>

              <div className={`flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] tabular-nums ${MUTED}`}>
                <ResultBadge status={legResult(leg, now)} score={leg.result?.actualScore} />
                {!['won', 'lost', 'refund', 'cancelled'].includes(legResult(leg, now)) && (
                  <Readiness status={leg.status} isChanged={leg.isChanged} />
                )}
                <span aria-hidden="true">·</span>
                <OddsSource leg={leg} timezone={timezone} now={now} />
              </div>
            </div>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0" aria-hidden="true" />
          </button>
  );
}
