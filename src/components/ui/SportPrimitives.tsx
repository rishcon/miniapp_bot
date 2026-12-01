import { useState } from 'react';
import { sportiqApi } from '../../services/api';
import {
  MdSports,
  MdSportsBasketball,
  MdSportsHockey,
  MdSportsSoccer,
  MdSportsTennis,
  MdSportsVolleyball,
} from 'react-icons/md';
import { HistoryStatus, OddsQuote, PredictionStatus, SportId } from '../../types/analytics';
import {
  formatTimeInTimezone,
  getCountryCode,
  getParticipantInitials,
  isOddsQuoteStale,
  PREDICTION_STATUS_LABELS,
} from '../../utils/analyticsLogic';

export function SportIcon({
  sport,
  className = 'w-4 h-4',
}: {
  sport: SportId | 'all';
  className?: string;
}) {
  switch (sport) {
    case 'football':
      return <MdSportsSoccer className={className} aria-hidden="true" />;
    case 'hockey':
      return <MdSportsHockey className={className} aria-hidden="true" />;
    case 'volleyball':
      return <MdSportsVolleyball className={className} aria-hidden="true" />;
    case 'basketball':
      return <MdSportsBasketball className={className} aria-hidden="true" />;
    case 'tennis':
      return <MdSportsTennis className={className} aria-hidden="true" />;
    default:
      return <MdSports className={className} aria-hidden="true" />;
  }
}

export function CountryFlag({
  country,
  code,
  className = '',
}: {
  country?: string;
  code?: string;
  className?: string;
}) {
  const resolved = getCountryCode(country, code);
  if (!resolved) return null;

  return (
    <span
      className={`fi fi-${resolved} fi-badge w-[16px] h-[12px] ${className}`}
      aria-hidden="true"
    />
  );
}

const SIZE_CLASSES = {
  xs: 'w-4 h-4',
  sm: 'w-5 h-5',
  md: 'w-7 h-7',
  lg: 'w-12 h-12',
  xl: 'w-14 h-14',
} as const;

export function LeagueLogo({
  logoUrl,
  sport,
  name,
  size = 'sm',
  className = '',
}: {
  logoUrl?: string;
  sport: SportId;
  name?: string;
  size?: keyof typeof SIZE_CLASSES;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);

  if (logoUrl && !failed) {
    return (
      <span
        className={`${SIZE_CLASSES[size]} inline-flex items-center justify-center shrink-0 rounded-[4px] bg-white dark:bg-white/95 p-[2px] border border-[#E5E5EA] dark:border-[#3A3A3C] overflow-hidden ${className}`}
      >
        <img
          src={logoUrl}
          alt={name ? `Эмблема турнира ${name}` : ''}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
          className="w-full h-full object-contain"
        />
      </span>
    );
  }

  return (
    <span
      className={`${SIZE_CLASSES[size]} inline-flex items-center justify-center shrink-0 rounded-[4px] bg-[#F5F5F7] dark:bg-[#2C2C2E] text-[#6E6E73] dark:text-[#AEAEB2] ${className}`}
      aria-hidden="true"
    >
      <SportIcon sport={sport} className="w-[70%] h-[70%]" />
    </span>
  );
}

export function TeamLogo({
  name,
  logoUrl,
  size = 'sm',
  className = '',
}: {
  name: string;
  logoUrl?: string;
  size?: keyof typeof SIZE_CLASSES;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  const initials = getParticipantInitials(name);
  const fontSize =
    size === 'xl' || size === 'lg'
      ? 'text-[13px]'
      : size === 'md'
        ? 'text-[10px]'
        : 'text-[8px]';

  if (logoUrl && !failed) {
    return (
      <span
        className={`${SIZE_CLASSES[size]} inline-flex items-center justify-center shrink-0 overflow-hidden ${className}`}
      >
        <img
          src={sportiqApi.mediaUrl(logoUrl)}
          alt={`Эмблема ${name}`}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
          className="w-full h-full object-contain"
        />
      </span>
    );
  }

  return (
    <span
      className={`${SIZE_CLASSES[size]} rounded-full bg-[#F5F5F7] dark:bg-[#2C2C2E] border border-[#E5E5EA] dark:border-[#3A3A3C] inline-flex items-center justify-center shrink-0 ${className}`}
      aria-hidden="true"
    >
      <span className={`${fontSize} font-semibold tracking-tight text-[#48484A] dark:text-[#AEAEB2] leading-none`}>
        {initials}
      </span>
    </span>
  );
}

export function PlayerAvatar({
  name,
  photoUrl,
  country,
  countryCode,
  size = 'sm',
  showFlagBadge = false,
  className = '',
}: {
  name: string;
  photoUrl?: string;
  country?: string;
  countryCode?: string;
  size?: keyof typeof SIZE_CLASSES;
  showFlagBadge?: boolean;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  const resolvedCode = getCountryCode(country, countryCode);
  const initials = getParticipantInitials(name);
  const fontSize =
    size === 'xl' || size === 'lg'
      ? 'text-[13px]'
      : size === 'md'
        ? 'text-[10px]'
        : 'text-[8px]';

  return (
    <span className={`relative inline-flex shrink-0 ${SIZE_CLASSES[size]} ${className}`}>
      {photoUrl && !failed ? (
        <img
          src={photoUrl}
          alt={`Фото ${name}`}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
          className="w-full h-full rounded-full object-cover object-top bg-[#F5F5F7] dark:bg-[#2C2C2E] border border-[#E5E5EA] dark:border-[#3A3A3C]"
        />
      ) : (
        <span
          className="w-full h-full rounded-full bg-[#F5F5F7] dark:bg-[#2C2C2E] border border-[#E5E5EA] dark:border-[#3A3A3C] inline-flex items-center justify-center"
          aria-hidden="true"
        >
          <span className={`${fontSize} font-semibold tracking-tight text-[#48484A] dark:text-[#AEAEB2] leading-none`}>
            {initials}
          </span>
        </span>
      )}

      {showFlagBadge && resolvedCode && (
        <span
          className={`fi fi-${resolvedCode} fi-badge absolute -bottom-0.5 -right-0.5 w-[15px] h-[11px]`}
          aria-hidden="true"
        />
      )}
    </span>
  );
}

export function getPredictionStatusColor(status: PredictionStatus): string {
  switch (status) {
    case 'confirmed':
      return 'text-[#1E8E3E] dark:text-[#30D158]';
    case 'changed':
      return 'text-[#B25000] dark:text-[#FF9F0A]';
    case 'cancelled':
    case 'insufficient_data':
      return 'text-[#D93025] dark:text-[#FF453A]';
    case 'awaiting_recheck':
      return 'text-[#007AFF] dark:text-[#0A84FF]';
    case 'preliminary':
      return 'text-[#3A3A3C] dark:text-[#AEAEB2]';
    case 'pending_analysis':
      return 'text-[#6E6E73] dark:text-[#8E8E93]';
  }
}

export function getPredictionStatusDotClass(status: PredictionStatus): string {
  switch (status) {
    case 'confirmed':
      return 'bg-[#1E8E3E] dark:bg-[#30D158]';
    case 'changed':
      return 'bg-[#D97706] dark:bg-[#FF9F0A]';
    case 'cancelled':
    case 'insufficient_data':
      return 'bg-[#D93025] dark:bg-[#FF453A]';
    case 'awaiting_recheck':
      return 'bg-[#007AFF] dark:bg-[#0A84FF]';
    case 'preliminary':
      return 'bg-[#8E8E93] dark:bg-[#8E8E93]';
    case 'pending_analysis':
      return 'bg-[#C7C7CC] dark:bg-[#48484A]';
  }
}

/**
 * Статус готовности + отдельная отметка об изменении.
 * Изменение не заменяет статус: «Ожидает проверки · Изменён».
 */
export function PredictionStatusLabel({
  status,
  isChanged = false,
  compact = false,
  className = '',
}: {
  status: PredictionStatus;
  isChanged?: boolean;
  compact?: boolean;
  className?: string;
}) {
  if (isChanged && status !== 'changed') {
    return (
      <span className={`inline-flex flex-wrap items-center gap-x-2 gap-y-0.5 ${className}`}>
        <PredictionStatusLabel status={status} compact={compact} />
        <PredictionStatusLabel status="changed" compact={compact} />
      </span>
    );
  }
  const shortLabel =
    status === 'awaiting_recheck' && compact
      ? 'Ожидает проверки'
      : status === 'insufficient_data' && compact
        ? 'Мало данных'
        : status === 'pending_analysis' && compact
          ? 'Ожидает'
          : PREDICTION_STATUS_LABELS[status];

  return (
    <span className={`inline-flex items-center gap-1.5 text-[12px] font-medium ${getPredictionStatusColor(status)} ${className}`}>
      <span
        className={`w-1.5 h-1.5 rounded-full shrink-0 ${getPredictionStatusDotClass(status)}`}
        aria-hidden="true"
      />
      <span>{shortLabel}</span>
    </span>
  );
}

/** Источник и время котировки; предупреждение, если котировка устарела или источник неизвестен. */
export function OddsSourceNote({
  quote,
  timezone,
  now = new Date(),
}: {
  quote?: OddsQuote;
  timezone: string;
  now?: Date;
}) {
  if (!quote) {
    return (
      <p className="text-[11px] text-[#B25000] dark:text-[#FF9F0A]">
        Источник коэффициента не указан
      </p>
    );
  }
  const stale = isOddsQuoteStale(quote, now);
  return (
    <p
      className={`text-[11px] tabular-nums ${
        stale ? 'text-[#B25000] dark:text-[#FF9F0A]' : 'text-[#8E8E93]'
      }`}
    >
      {quote.bookmaker} · {formatTimeInTimezone(quote.fetchedAt, timezone)}
      {stale && ' · коэффициент мог устареть'}
    </p>
  );
}

export function OddsValue({
  odds,
  size = 'md',
  muted = false,
  className = '',
}: {
  odds: number | null;
  size?: 'sm' | 'md' | 'lg';
  muted?: boolean;
  className?: string;
}) {
  const sizeClass =
    size === 'lg'
      ? 'text-[22px] font-bold leading-none'
      : size === 'sm'
        ? 'text-[13px] font-semibold'
        : 'text-[15px] font-bold';

  const colorClass = muted
    ? 'text-[#6E6E73] dark:text-[#8E8E93]'
    : 'text-[#007AFF] dark:text-[#0A84FF]';

  return (
    <span className={`tabular-nums tracking-tight ${sizeClass} ${colorClass} ${className}`}>
      {odds !== null ? odds.toFixed(2) : '—'}
    </span>
  );
}

export function getHistoryStatusColor(status: HistoryStatus): string {
  switch (status) {
    case 'won':
      return 'text-[#1E8E3E] dark:text-[#30D158]';
    case 'lost':
      return 'text-[#D93025] dark:text-[#FF453A]';
    case 'refund':
      return 'text-[#B25000] dark:text-[#FF9F0A]';
    case 'cancelled':
      return 'text-[#6E6E73] dark:text-[#8E8E93]';
    case 'pending':
      return 'text-[#B7791F] dark:text-[#FFD60A]';
  }
}

export function getHistoryStatusDotClass(status: HistoryStatus): string {
  switch (status) {
    case 'won':
      return 'bg-[#1E8E3E] dark:bg-[#30D158]';
    case 'lost':
      return 'bg-[#D93025] dark:bg-[#FF453A]';
    case 'refund':
      return 'bg-[#D97706] dark:bg-[#FF9F0A]';
    case 'cancelled':
      return 'bg-[#8E8E93]';
    case 'pending':
      return 'bg-[#F5B300] dark:bg-[#FFD60A]';
  }
}

const RESULT_STYLE: Record<string, { label: string; text: string; bg: string; dot: string }> = {
  pending: { label: 'Ожидает окончания', text: 'text-[#8A5A00] dark:text-[#FFD60A]', bg: 'bg-[#FFF4CC] dark:bg-[#3A3000]', dot: 'bg-[#F5B300] dark:bg-[#FFD60A]' },
  live: { label: 'Идёт', text: 'text-[#8A5A00] dark:text-[#FFD60A]', bg: 'bg-[#FFF4CC] dark:bg-[#3A3000]', dot: 'bg-[#F5B300] dark:bg-[#FFD60A] animate-pulse' },
  won: { label: 'Прошло', text: 'text-[#1E7A34] dark:text-[#30D158]', bg: 'bg-[#E3F6E8] dark:bg-[#0F2E18]', dot: 'bg-[#1E8E3E] dark:bg-[#30D158]' },
  lost: { label: 'Не прошло', text: 'text-[#C0261C] dark:text-[#FF453A]', bg: 'bg-[#FDE7E5] dark:bg-[#3A1412]', dot: 'bg-[#D93025] dark:bg-[#FF453A]' },
  refund: { label: 'Возврат', text: 'text-[#6E6E73] dark:text-[#AEAEB2]', bg: 'bg-[#F2F2F7] dark:bg-[#2C2C2E]', dot: 'bg-[#8E8E93]' },
  cancelled: { label: 'Отменено', text: 'text-[#6E6E73] dark:text-[#AEAEB2]', bg: 'bg-[#F2F2F7] dark:bg-[#2C2C2E]', dot: 'bg-[#8E8E93]' },
};

/** Цветная метка итога: жёлтая — ждёт/идёт, зелёная — прошло, красная — не прошло. */
export function ResultBadge({
  status,
  score,
  wonLabel,
  lostLabel,
}: {
  status: string;
  score?: string | null;
  wonLabel?: string;
  lostLabel?: string;
}) {
  const s = RESULT_STYLE[status] ?? RESULT_STYLE.pending;
  const label = status === 'won' && wonLabel ? wonLabel : status === 'lost' && lostLabel ? lostLabel : s.label;
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${s.bg} ${s.text}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${s.dot}`} aria-hidden="true" />
      {label}
      {score ? <span className="tabular-nums font-medium">· {score}</span> : null}
    </span>
  );
}

export function IosToggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-[31px] w-[51px] shrink-0 items-center rounded-full p-[2px] transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#007AFF] ${
        checked
          ? 'bg-[#34C759] dark:bg-[#30D158]'
          : 'bg-[#E5E5EA] dark:bg-[#39393D]'
      }`}
    >
      <span
        className={`pointer-events-none inline-block h-[27px] w-[27px] rounded-full bg-white shadow-sm transition-transform duration-200 ease-out ${
          checked ? 'translate-x-[20px]' : 'translate-x-0'
        }`}
      />
    </button>
  );
}
