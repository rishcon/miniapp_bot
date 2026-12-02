import { triggerHaptic } from '../../services/telegram';
import { MatchItem } from '../../types/analytics';
import { formatDisplayDate, formatTimeInTimezone, MATCH_STATUS_LABELS } from '../../utils/analyticsLogic';
import { BookmakerIcon } from './BookmakerIcon';
import { PlayerAvatar, TeamLogo } from './SportPrimitives';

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

/** Строка матча: слева время (или Live/итог), команды с эмблемами и счётом, справа — кэф прогноза и значок конторы. */
export function MatchRow({ match, timezone, showDate = false, onSelect }: MatchRowProps) {
  const isTennis = match.sport === 'tennis';
  const score = match.status === 'live' || match.status === 'finished' ? splitScore(match.score) : null;
  const winner = score ? (Number(score[0]) > Number(score[1]) ? 'A' : Number(score[1]) > Number(score[0]) ? 'B' : null) : null;
  const live = match.status === 'live';
  const odds = match.analyticsAvailable && match.prediction.odds !== null && match.status === 'upcoming' ? match.prediction.odds : null;

  const side = (s: 'A' | 'B') => {
    const name = s === 'A' ? match.participantA : match.participantB;
    const dim = winner && winner !== s;
    return (
      <div className="flex items-center gap-2.5 min-w-0">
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
          className={`flex-1 min-w-0 truncate text-[16px] leading-snug ${
            dim ? 'text-[#8E8E93]' : 'text-[#111111] dark:text-[#F5F5F7] font-medium'
          }`}
        >
          {name}
        </span>
        {score && (
          <span className={`shrink-0 w-7 text-right tabular-nums text-[16px] ${dim ? 'text-[#8E8E93]' : 'font-semibold text-[#111111] dark:text-[#F5F5F7]'}`}>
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
      className="w-full text-left px-4 py-3 flex items-center gap-3 pressable"
    >
      <div className="w-[46px] shrink-0 tabular-nums">
        {live ? (
          <span className="inline-flex items-center gap-1 text-[13px] font-semibold text-[#E5352B] dark:text-[#FF453A]">
            <span className="w-1.5 h-1.5 rounded-full bg-current animate-pulse" aria-hidden="true" />
            Live
          </span>
        ) : match.status === 'upcoming' ? (
          <span className="block text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7]">
            {formatTimeInTimezone(match.startTimeIso, timezone)}
          </span>
        ) : (
          <span className="block text-[13px] text-[#8E8E93]">{MATCH_STATUS_LABELS[match.status]}</span>
        )}
        {showDate && <span className="block text-[12px] text-[#8E8E93]">{formatDisplayDate(match.date).slice(0, 5)}</span>}
      </div>

      <div className="min-w-0 flex-1 space-y-1.5">
        {side('A')}
        {side('B')}
      </div>

      {odds !== null && (
        <span className="shrink-0 inline-flex items-center gap-1.5 text-[16px] font-semibold tabular-nums text-[#111111] dark:text-[#F5F5F7]">
          {match.prediction.bookmaker && <BookmakerIcon name={match.prediction.bookmaker} size={16} />}
          {odds.toFixed(2)}
        </span>
      )}
    </button>
  );
}
