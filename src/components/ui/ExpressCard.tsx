import { IoChevronForward } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';
import { ExpressPrediction } from '../../types/analytics';
import {
  formatRussianEventCount,
  formatTimeInTimezone,
  getNextScheduledCheck,
  SPORT_LABELS,
} from '../../utils/analyticsLogic';
import {
  CountryFlag,
  OddsSourceNote,
  OddsValue,
  PlayerAvatar,
  PredictionStatusLabel,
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

export function ExpressCard({
  express,
  timezone,
  onSelectExpress,
  onSelectMatch,
  now = new Date(),
}: ExpressCardProps & { now?: Date }) {
  const nextCheck = getNextScheduledCheck(express);
  return (
    <section
      aria-label={express.title}
      className="space-y-2 pb-6 border-b border-[#E5E5EA] dark:border-[#2C2C2E] last:border-b-0 last:pb-0"
    >
      {/* Шапка экспресса (плоская без внешних рамок и фонов) */}
      <div className="flex items-start justify-between gap-3 px-1">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
            <h2 className="text-[17px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
              {express.title}
            </h2>
            <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
              {formatRussianEventCount(express.legs.length)}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            {express.result && (
              <ResultBadge status={express.result.status} wonLabel="Экспресс прошёл" lostLabel="Экспресс не прошёл" />
            )}
            <PredictionStatusLabel status={express.status} isChanged={express.isChanged} />
            <span className="tabular-nums whitespace-nowrap">
              Обновлено {formatTimeInTimezone(express.lastUpdatedIso, timezone)}
            </span>
            {nextCheck && (
              <span className="tabular-nums whitespace-nowrap">
                Проверка в {formatTimeInTimezone(nextCheck, timezone)}
              </span>
            )}
          </div>
        </div>

        <div className="text-right shrink-0">
          <span className="block text-[11px] text-[#6E6E73] dark:text-[#8E8E93]">
            Общий кэф
          </span>
          <OddsValue odds={express.totalOdds} size="lg" />
        </div>
      </div>

      {/* Список событий экспресса (плоский список с тонкими разделителями, без внешних рамок и фонов) */}
      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
        {express.legs.map((leg) => {
          const isTennis = leg.sport === 'tennis';
          return (
            <button
              key={leg.id}
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onSelectMatch(leg.matchId);
              }}
              className="w-full text-left py-3 px-1 flex items-center justify-between gap-2.5 ios-pressable hover:opacity-75 transition-opacity"
            >
              <div className="min-w-0 flex-1 space-y-2">
                <div className="flex items-center justify-between gap-2 text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                  <span className="inline-flex items-center gap-1.5 min-w-0">
                    <SportIcon sport={leg.sport} className="w-3.5 h-3.5 text-[#6E6E73] dark:text-[#8E8E93] shrink-0" />
                    <CountryFlag country={leg.country} code={leg.countryCode} />
                    <span className="truncate">
                      {SPORT_LABELS[leg.sport]} · {leg.tournament}
                    </span>
                  </span>
                  <span className="tabular-nums font-medium shrink-0">
                    {formatTimeInTimezone(leg.startTimeIso, timezone)}
                  </span>
                </div>

                <div className="space-y-1">
                  <div className="flex items-center gap-2 min-w-0">
                    {isTennis ? (
                      <PlayerAvatar
                        name={leg.participantA}
                        photoUrl={leg.participantAPhotoUrl}
                        country={leg.participantACountry}
                        size="sm"
                      />
                    ) : (
                      <TeamLogo
                        name={leg.participantA}
                        logoUrl={leg.participantALogoUrl}
                        size="sm"
                      />
                    )}
                    <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                      {leg.participantA}
                    </span>
                  </div>

                  <div className="flex items-center gap-2 min-w-0">
                    {isTennis ? (
                      <PlayerAvatar
                        name={leg.participantB}
                        photoUrl={leg.participantBPhotoUrl}
                        country={leg.participantBCountry}
                        size="sm"
                      />
                    ) : (
                      <TeamLogo
                        name={leg.participantB}
                        logoUrl={leg.participantBLogoUrl}
                        size="sm"
                      />
                    )}
                    <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                      {leg.participantB}
                    </span>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <div className="min-w-0 space-y-0.5">
                    <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug">
                      {leg.outcomeText}
                    </p>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      {leg.result && <ResultBadge status={leg.result.status} score={leg.result.actualScore} />}
                      <PredictionStatusLabel status={leg.status} isChanged={leg.isChanged} compact />
                    </div>
                  </div>
                  <OddsValue odds={leg.odds} size="md" className="shrink-0" />
                </div>
                <OddsSourceNote quote={leg.oddsQuote} timezone={timezone} now={now} />
              </div>

              <IoChevronForward
                className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0"
                aria-hidden="true"
              />
            </button>
          );
        })}

        {/* Ссылка на детали экспресса */}
        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            onSelectExpress(express.id);
          }}
          className="w-full pt-3 px-1 flex items-center justify-between gap-2 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span>Подробнее об экспрессе</span>
          <IoChevronForward className="w-4 h-4 shrink-0" aria-hidden="true" />
        </button>
      </div>
    </section>
  );
}
