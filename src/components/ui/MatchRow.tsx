import { IoChevronForward } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';
import { MatchItem } from '../../types/analytics';
import {
  formatDisplayDate,
  MATCH_STATUS_LABELS,
  formatTimeInTimezone,
} from '../../utils/analyticsLogic';
import {
  OddsValue,
  PlayerAvatar,
  PredictionStatusLabel,
  TeamLogo,
} from './SportPrimitives';

interface MatchRowProps {
  match: MatchItem;
  timezone: string;
  showDate?: boolean;
  onSelect: (matchId: string) => void;
}

export function MatchRow({
  match,
  timezone,
  showDate = false,
  onSelect,
}: MatchRowProps) {
  const isTennis = match.sport === 'tennis';
  const timeText = formatTimeInTimezone(match.startTimeIso, timezone);
  const dateText = formatDisplayDate(match.date).slice(0, 5);

  return (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light');
        onSelect(match.id);
      }}
      className="w-full text-left px-4 py-3 flex items-center justify-between gap-3 min-h-[68px] ios-pressable hover:bg-[#F7F7F8] dark:hover:bg-[#2C2C2E]/45"
    >
      {/* Левая колонка: время/счёт */}
      <div className="w-[46px] shrink-0 tabular-nums">
        {match.score ? (
          <span className="block text-[14px] font-bold text-[#111111] dark:text-[#F5F5F7]">
            {match.score}
          </span>
        ) : (
          <span className="block text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
            {timeText}
          </span>
        )}
        {showDate && (
          <span className="block text-[11px] text-[#6E6E73] dark:text-[#8E8E93] mt-0.5">
            {dateText}
          </span>
        )}
      </div>

      {/* Центральный блок: две строки участников с логотипами/фото + строка статуса/исхода */}
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex items-center gap-2 min-w-0">
          {isTennis ? (
            <PlayerAvatar
              name={match.participantA}
              photoUrl={match.participantAPhotoUrl}
              country={match.participantACountry}
              countryCode={match.participantACountryCode}
              size="sm"
            />
          ) : (
            <TeamLogo
              name={match.participantA}
              logoUrl={match.participantALogoUrl}
              size="sm"
            />
          )}
          <span className="text-[14.5px] font-medium text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
            {match.participantA}
          </span>
        </div>

        <div className="flex items-center gap-2 min-w-0">
          {isTennis ? (
            <PlayerAvatar
              name={match.participantB}
              photoUrl={match.participantBPhotoUrl}
              country={match.participantBCountry}
              countryCode={match.participantBCountryCode}
              size="sm"
            />
          ) : (
            <TeamLogo
              name={match.participantB}
              logoUrl={match.participantBLogoUrl}
              size="sm"
            />
          )}
          <span className="text-[14.5px] font-medium text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
            {match.participantB}
          </span>
        </div>

        <div className="pt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5">
          {match.analyticsAvailable || match.status === 'upcoming' ? (
            <PredictionStatusLabel status={match.predictionStatus} isChanged={match.prediction.isChanged} compact />
          ) : (
            // Сыгранный/отменённый матч без анализа: показываем статус матча, а не «ожидает анализа»
            <span className="text-[12px] font-medium text-[#6E6E73] dark:text-[#8E8E93]">
              {MATCH_STATUS_LABELS[match.status]}
            </span>
          )}
        </div>
      </div>

      {/* Правый блок: коэффициент + шеврон */}
      <div className="flex items-center gap-2 shrink-0">
        {match.prediction.odds !== null && (
          <OddsValue odds={match.prediction.odds} size="sm" />
        )}
        <IoChevronForward
          className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]"
          aria-hidden="true"
        />
      </div>
    </button>
  );
}
