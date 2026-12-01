import { IoChevronForward } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';
import { MatchItem } from '../../types/analytics';
import { formatDisplayDate, formatTimeInTimezone, MATCH_STATUS_LABELS } from '../../utils/analyticsLogic';
import { OddsValue, PlayerAvatar, PredictionStatusLabel, TeamLogo } from './SportPrimitives';

interface MatchRowProps {
  match: MatchItem;
  timezone: string;
  showDate?: boolean;
  onSelect: (matchId: string) => void;
}

function splitScore(score?: string | null): [string, string] | null {
  if (!score || !score.includes(':')) return null;
  const [a, b] = score.split(':');
  return [a.trim(), b.trim()];
}

/** Строка матча: команды с эмблемами, счёт у каждой команды, время или статус справа. */
export function MatchRow({ match, timezone, showDate = false, onSelect }: MatchRowProps) {
  const isTennis = match.sport === 'tennis';
  const score = match.status === 'live' || match.status === 'finished' ? splitScore(match.score) : null;
  const winner = score ? (Number(score[0]) > Number(score[1]) ? 'A' : Number(score[1]) > Number(score[0]) ? 'B' : null) : null;
  const live = match.status === 'live';

  const side = (s: 'A' | 'B') => {
    const name = s === 'A' ? match.participantA : match.participantB;
    const dim = winner && winner !== s;
    return (
      <div className="flex items-center gap-2 min-w-0">
        {isTennis ? (
          <PlayerAvatar
            name={name}
            photoUrl={s === 'A' ? match.participantAPhotoUrl : match.participantBPhotoUrl}
            country={s === 'A' ? match.participantACountry : match.participantBCountry}
            countryCode={s === 'A' ? match.participantACountryCode : match.participantBCountryCode}
            size="sm"
          />
        ) : (
          <TeamLogo name={name} logoUrl={s === 'A' ? match.participantALogoUrl : match.participantBLogoUrl} size="sm" />
        )}
        <span
          className={`flex-1 min-w-0 truncate text-[15px] leading-snug ${
            dim ? 'text-[#6E6E73] dark:text-[#8E8E93]' : 'text-[#111111] dark:text-[#F5F5F7] font-medium'
          }`}
        >
          {name}
        </span>
        {score && (
          <span
            className={`shrink-0 w-7 text-right tabular-nums text-[15px] ${
              dim ? 'text-[#6E6E73] dark:text-[#8E8E93]' : 'font-semibold text-[#111111] dark:text-[#F5F5F7]'
            }`}
          >
            {s === 'A' ? score[0] : score[1]}
          </span>
        )}
      </div>
    );
  };

  return (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light');
        onSelect(match.id);
      }}
      className="w-full text-left py-2.5 flex items-center gap-3 pressable"
    >
      <div className="min-w-0 flex-1 space-y-1">
        {side('A')}
        {side('B')}
        {match.analyticsAvailable && (
          <div className="pl-7">
            <PredictionStatusLabel status={match.predictionStatus} isChanged={match.prediction.isChanged} compact />
          </div>
        )}
      </div>

      <div className="w-[58px] shrink-0 text-right tabular-nums">
        {live ? (
          <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#FF3B30]">
            <span className="w-1.5 h-1.5 rounded-full bg-[#FF3B30] animate-pulse" aria-hidden="true" />
            Live
          </span>
        ) : match.status === 'upcoming' ? (
          <span className="block text-[14px] font-medium text-[#111111] dark:text-[#F5F5F7]">
            {formatTimeInTimezone(match.startTimeIso, timezone)}
          </span>
        ) : (
          <span className="block text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">{MATCH_STATUS_LABELS[match.status]}</span>
        )}
        {showDate && (
          <span className="block text-[11px] text-[#6E6E73] dark:text-[#8E8E93]">{formatDisplayDate(match.date).slice(0, 5)}</span>
        )}
        {match.prediction.odds !== null && match.status === 'upcoming' && (
          <OddsValue odds={match.prediction.odds} size="sm" className="block" />
        )}
      </div>
      <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0" aria-hidden="true" />
    </button>
  );
}
