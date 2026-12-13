import {
  EventHistoryItem,
  ExpressHistoryItem,
  ExpressLeg,
  ExpressPrediction,
  ExternalOpinion,
  ExternalSourceCategory,
  GenderCategory,
  HistoryFilters,
  HistoryStatus,
  MatchFilters,
  MatchItem,
  MatchScheduleStatus,
  OddsQuote,
  PredictionOutcomeType,
  PredictionStatus,
  ReadinessStatus,
  SportId,
} from '../types/analytics';

export const SPORT_LABELS: Record<SportId, string> = {
  football: 'Футбол',
  hockey: 'Хоккей',
  volleyball: 'Волейбол',
  basketball: 'Баскетбол',
  tennis: 'Теннис',
};

/** «Хоккей · США · НХЛ» — вид спорта, страна и турнир (как на картинке «Поделиться»).
 * Страна не повторяется, если уже есть в названии турнира («Чемпионат России»). */
export function matchWhere(m: { sport: SportId; country?: string | null; tournament?: string | null }): string {
  const tournament = m.tournament ?? '';
  const c = (m.country ?? '').toLowerCase();
  const stem = c.length >= 5 ? c.slice(0, -1) : c; // «Россия» ~ «России», «Англия» ~ «Английская»
  const country = m.country && !tournament.toLowerCase().includes(stem) ? m.country : '';
  return [SPORT_LABELS[m.sport], country, tournament].filter(Boolean).join(' · ');
}

export const SPORT_SCOPE_NOTES: Record<SportId, string> = {
  football: 'Только мужские турниры',
  hockey: 'Только мужские турниры',
  volleyball: 'Мужские и женские турниры',
  basketball: 'Мужские и женские турниры',
  tennis: 'Мужчины и женщины, только одиночный разряд',
};

export const GENDER_LABELS: Record<GenderCategory, string> = {
  men: 'Мужчины',
  women: 'Женщины',
};

export const MATCH_STATUS_LABELS: Record<MatchScheduleStatus, string> = {
  upcoming: 'Предстоит',
  live: 'Идёт',
  finished: 'Завершён',
  postponed: 'Перенесён',
  cancelled: 'Отменён',
};

export const PREDICTION_STATUS_LABELS: Record<PredictionStatus, string> = {
  pending_analysis: 'Ожидает анализа',
  preliminary: 'Предварительный',
  awaiting_recheck: 'Ожидает повторной проверки',
  confirmed: 'Подтверждён',
  changed: 'Изменён',
  cancelled: 'Отменён',
  insufficient_data: 'Недостаточно данных',
};

export const OUTCOME_TYPE_LABELS: Record<PredictionOutcomeType, string> = {
  win: 'Победа',
  handicap: 'Фора',
  total: 'Тотал',
  individual_total: 'Индивидуальный тотал',
  btts: 'Обе забьют',
};

export const HISTORY_STATUS_LABELS: Record<HistoryStatus, string> = {
  pending: 'Ожидается результат',
  won: 'Успешно',
  lost: 'Неуспешно',
  cancelled: 'Отменено',
  refund: 'Возврат',
};

export const EXTERNAL_SOURCE_CATEGORY_LABELS: Record<ExternalSourceCategory, string> = {
  ru_sites: 'Русскоязычные сайты',
  foreign_sites: 'Зарубежные сайты',
  youtube: 'YouTube',
};

export function getCurrentDateInTimezone(
  timezone = 'Asia/Almaty',
  now: Date = new Date(),
): string {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: timezone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(now);

    const year = parts.find((p) => p.type === 'year')?.value;
    const month = parts.find((p) => p.type === 'month')?.value;
    const day = parts.find((p) => p.type === 'day')?.value;
    if (year && month && day) {
      return `${year}-${month}-${day}`;
    }
  } catch {
    // Fallback below
  }
  return now.toISOString().slice(0, 10);
}

/**
 * Готовность экспресса по готовности событий: берётся наименее готовое событие.
 * Экспресс считается подтверждённым, только когда подтверждены все события.
 * Факт изменения сюда не входит — см. deriveExpressIsChanged.
 */
export function deriveExpressReadiness(
  legs: Pick<ExpressLeg, 'status'>[],
): ReadinessStatus {
  if (legs.length === 0) return 'insufficient_data';
  const order: ReadinessStatus[] = [
    'cancelled',
    'insufficient_data',
    'pending_analysis',
    'awaiting_recheck',
    'preliminary',
  ];
  for (const status of order) {
    if (legs.some((l) => l.status === status)) return status;
  }
  return 'confirmed';
}

/** Экспресс изменён, если изменено хотя бы одно событие. */
export function deriveExpressIsChanged(
  legs: Pick<ExpressLeg, 'isChanged'>[],
): boolean {
  return legs.some((l) => l.isChanged === true);
}

/** Произведение коэффициентов событий, округлённое до сотых. */
export function computeTotalOdds(legs: Pick<ExpressLeg, 'odds'>[]): number {
  if (legs.length === 0) return 0;
  const product = legs.reduce((acc, leg) => acc * leg.odds, 1);
  return Math.round(product * 100) / 100;
}

export const ODDS_STALE_AFTER_MINUTES = 60;

export interface BookmakerStat {
  bookmaker: string;
  /** Рассчитанных экспрессов, комбинация которых была у конторы целиком. */
  settled: number;
  won: number;
  /** Итог при ставке 1 на каждый: выигрыш — её общий кэф − 1, проигрыш — −1. */
  profit: number;
}

/**
 * Итог по каждой конторе отдельно: общий кэф экспресса у конторы — только её коэффициенты (bookmakerTotals).
 * Экспрессы, недоступные у конторы, в её итог не входят; кэфы разных контор не смешиваются.
 */
export function computeBookmakerStats(
  items: Array<{ status: string; bookmakerTotals?: Array<{ bookmaker: string; available: boolean; total: number | null }> | null }>,
): BookmakerStat[] {
  const by = new Map<string, BookmakerStat>();
  for (const item of items) {
    if (item.status !== 'won' && item.status !== 'lost') continue;
    for (const row of item.bookmakerTotals ?? []) {
      if (!row.available || row.total == null) continue;
      const s = by.get(row.bookmaker) ?? { bookmaker: row.bookmaker, settled: 0, won: 0, profit: 0 };
      s.settled += 1;
      if (item.status === 'won') {
        s.won += 1;
        s.profit += row.total - 1;
      } else {
        s.profit -= 1;
      }
      by.set(row.bookmaker, s);
    }
  }
  return [...by.values()].map((s) => ({ ...s, profit: Math.round(s.profit * 100) / 100 }));
}

/** Котировка без источника или старше порога считается неактуальной. */
export function isOddsQuoteStale(
  quote: OddsQuote | undefined,
  now: Date = new Date(),
  maxAgeMinutes: number = ODDS_STALE_AFTER_MINUTES,
): boolean {
  if (!quote) return true;
  const fetched = Date.parse(quote.fetchedAt);
  if (Number.isNaN(fetched)) return true;
  return now.getTime() - fetched > maxAgeMinutes * 60_000;
}

/** Ближайшая запланированная проверка экспресса (по этапам), если есть. */
export function getNextScheduledCheck(express: ExpressPrediction): string | undefined {
  const upcoming = express.verificationStages
    .filter((st) => st.status !== 'completed' && st.scheduledAt)
    .map((st) => st.scheduledAt as string)
    .sort((a, b) => Date.parse(a) - Date.parse(b));
  return upcoming[0] ?? (express.status === 'confirmed' ? undefined : express.recheckScheduledIso);
}

export function formatCalculatedProbability(
  probabilityPct?: number | null,
): string {
  if (
    probabilityPct === null ||
    probabilityPct === undefined ||
    Number.isNaN(probabilityPct)
  ) {
    return 'Недостаточно данных';
  }
  return `${probabilityPct.toFixed(1)}%`;
}

export interface ExpressVisibilityOptions {
  enabledSports?: SportId[];
  enabledCompetitionIds?: string[];
  /** Текущая дата пользователя. Отчёты за прошедшие дни показываются как были сформированы. */
  todayDate?: string;
}

/**
 * Экспрессы за дату. Для сегодня и будущих дат действуют текущие настройки:
 * экспресс показывается, только если ВСЕ его события входят в выбранные виды
 * спорта и соревнования. Прошедшие отчёты не скрываются задним числом.
 */
/** Начало игрового дня по местному времени: матч в 00:30 относится к предыдущему вечеру (как на сервере). */
export const GAME_DAY_START_HOUR = 6;

/** Текущий игровой день (06:00–06:00) в часовом поясе пользователя. */
export function getCurrentGameDay(timezone = 'Asia/Almaty', now: Date = new Date()): string {
  return getCurrentDateInTimezone(timezone, new Date(now.getTime() - GAME_DAY_START_HOUR * 3600_000));
}

export function getExpressesByDate(
  expresses: ExpressPrediction[],
  date: string,
  options: ExpressVisibilityOptions = {},
): ExpressPrediction[] {
  const { enabledSports, enabledCompetitionIds, todayDate } = options;
  const isPast = todayDate !== undefined && date < todayDate;
  return expresses
    .filter((exp) => {
      if (exp.date !== date) return false;
      if (isPast) return true;
      if (enabledSports && enabledSports.length > 0) {
        if (!exp.legs.every((leg) => enabledSports.includes(leg.sport))) return false;
      }
      if (enabledCompetitionIds) {
        if (!exp.legs.every((leg) => enabledCompetitionIds.includes(leg.competitionId))) {
          return false;
        }
      }
      return true;
    })
    .sort((a, b) => a.title.localeCompare(b.title, 'ru'));
}

export const EXPRESS_RULES = {
  minLegs: 2,
  maxLegs: 3, // с 07.12.2026 бот собирает 2 события; старые отчёты — до 3
  minTotalOdds: 2.5,
  maxPerDay: 2,
  /** Допуск между заявленным общим коэффициентом и произведением (округление). */
  totalOddsTolerance: 0.01,
} as const;

/**
 * Проверка набора экспрессов по правилам заказчика (раздел 5 ТЗ).
 * Клиентская проверка для демо и тестов; публикацию валидирует сервер.
 */
export function validateExpressRules(
  expresses: ExpressPrediction[],
  matches?: MatchItem[],
): {
  valid: boolean;
  errors: string[];
} {
  const errors: string[] = [];
  const byDate = new Map<string, Set<string>>();
  const countByDate = new Map<string, number>();
  const matchById = matches
    ? new Map(matches.map((m) => [m.id, m]))
    : undefined;

  for (const exp of expresses) {
    countByDate.set(exp.date, (countByDate.get(exp.date) ?? 0) + 1);

    if (exp.legs.length < EXPRESS_RULES.minLegs || exp.legs.length > EXPRESS_RULES.maxLegs) {
      errors.push(`${exp.title}: ожидается 2–3 события, получено ${exp.legs.length}`);
    }
    if (exp.totalOdds < EXPRESS_RULES.minTotalOdds) {
      errors.push(`${exp.title}: общий коэффициент ${exp.totalOdds} ниже ${EXPRESS_RULES.minTotalOdds.toFixed(2)}`);
    }
    const product = computeTotalOdds(exp.legs);
    if (Math.abs(product - exp.totalOdds) > EXPRESS_RULES.totalOddsTolerance + 1e-9) {
      errors.push(
        `${exp.title}: общий коэффициент ${exp.totalOdds} не равен произведению коэффициентов событий (${product.toFixed(2)})`,
      );
    }

    const expectedStatus = deriveExpressReadiness(exp.legs);
    if (exp.status !== expectedStatus) {
      errors.push(
        `${exp.title}: общий статус (${exp.status}) не согласован со статусами событий (${expectedStatus})`,
      );
    }
    if (exp.isChanged !== deriveExpressIsChanged(exp.legs)) {
      errors.push(`${exp.title}: признак изменения не согласован с событиями`);
    }

    const usedMatches = byDate.get(exp.date) ?? new Set<string>();
    for (const leg of exp.legs) {
      if (usedMatches.has(leg.matchId)) {
        errors.push(`Повторяющийся матч ${leg.matchId} в экспрессах за ${exp.date}`);
      }
      usedMatches.add(leg.matchId);

      if (Date.parse(exp.lastUpdatedIso) >= Date.parse(leg.startTimeIso)) {
        errors.push(
          `${exp.title} / ${leg.matchId}: отчёт обновлён после начала события и не может считаться предматчевым`,
        );
      }

      if (matchById) {
        const linked = matchById.get(leg.matchId);
        if (!linked) {
          errors.push(`${exp.title}: событие ссылается на неизвестный матч ${leg.matchId}`);
          continue;
        }
        if (linked.prediction.status !== leg.status) {
          errors.push(
            `${exp.title} / ${leg.matchId}: статус события (${leg.status}) не совпадает со статусом матча (${linked.prediction.status})`,
          );
        }
        if (linked.startTimeIso !== leg.startTimeIso) {
          errors.push(`${exp.title} / ${leg.matchId}: время начала не совпадает с матчем`);
        }
        if (linked.sport !== leg.sport || linked.competitionId !== leg.competitionId) {
          errors.push(`${exp.title} / ${leg.matchId}: вид спорта или турнир не совпадает с матчем`);
        }
      }
    }
    byDate.set(exp.date, usedMatches);
  }

  for (const [date, count] of countByDate) {
    if (count > EXPRESS_RULES.maxPerDay) {
      errors.push(`За ${date} экспрессов: ${count}, допускается не более ${EXPRESS_RULES.maxPerDay}`);
    }
  }

  return { valid: errors.length === 0, errors };
}

export function isAllowedCatalogMatch(match: MatchItem): boolean {
  if (match.sport === 'football' && match.gender !== 'men') return false;
  if (match.sport === 'hockey' && match.gender !== 'men') return false;
  const tournamentLower = match.tournament.toLowerCase();
  const roundLower = match.round.toLowerCase();
  if (
    tournamentLower.includes('товарищ') ||
    tournamentLower.includes('благотворит') ||
    roundLower.includes('товарищ') ||
    roundLower.includes('благотворит')
  ) {
    return false;
  }
  return true;
}

function normalizeSearch(s: string): string {
  return s.toLowerCase().replace(/ё/g, 'е').replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

/** Поиск матчей: все слова запроса встречаются в командах/игроках, турнире или стране. */
export function searchMatches(matches: MatchItem[], query: string): MatchItem[] {
  const words = normalizeSearch(query).split(' ').filter(Boolean);
  if (words.length === 0) return matches;
  return matches.filter((m) => {
    const hay = normalizeSearch(
      [m.participantA, m.participantB, m.tournament, m.country].filter(Boolean).join(' '),
    );
    return words.every((w) => hay.includes(w));
  });
}

export function filterMatches(
  matches: MatchItem[],
  filters: MatchFilters,
  enabledSports?: SportId[],
  enabledCompetitionIds?: string[],
): MatchItem[] {
  return matches.filter((match) => {
    if (!isAllowedCatalogMatch(match)) return false;

    if (enabledSports && enabledSports.length > 0 && filters.sport === 'all') {
      if (!enabledSports.includes(match.sport)) {
        return false;
      }
    }
    if (enabledCompetitionIds && filters.competitionId === 'all') {
      if (!enabledCompetitionIds.includes(match.competitionId)) {
        return false;
      }
    }
    if (filters.sport !== 'all' && match.sport !== filters.sport) {
      return false;
    }
    if (filters.competitionId !== 'all' && match.competitionId !== filters.competitionId) {
      return false;
    }
    if (filters.gender && filters.gender !== 'all' && match.gender !== filters.gender) {
      return false;
    }
    if (filters.date !== 'all' && match.date !== filters.date) {
      return false;
    }
    return true;
  });
}

export interface TournamentGroup {
  competitionId: string;
  tournament: string;
  sport: SportId;
  country: string;
  countryCode?: string;
  leagueLogoUrl?: string;
  matches: MatchItem[];
}

export function groupMatchesByTournament(matches: MatchItem[]): TournamentGroup[] {
  const map = new Map<string, TournamentGroup>();
  const sorted = [...matches].sort((a, b) => a.startTimeIso.localeCompare(b.startTimeIso));

  for (const match of sorted) {
    const key = match.competitionId;
    const existing = map.get(key);
    if (existing) {
      existing.matches.push(match);
    } else {
      map.set(key, {
        competitionId: match.competitionId,
        tournament: match.tournament,
        sport: match.sport,
        country: match.country,
        countryCode: getCountryCode(match.country, match.countryCode),
        leagueLogoUrl: match.leagueLogoUrl,
        matches: [match],
      });
    }
  }
  return Array.from(map.values());
}

const COUNTRY_NAME_TO_CODE: Record<string, string> = {
  англия: 'gb-eng',
  великобритания: 'gb',
  россия: 'ru',
  германия: 'de',
  италия: 'it',
  испания: 'es',
  'саудовская аравия': 'sa',
  беларусь: 'by',
  польша: 'pl',
  франция: 'fr',
  сша: 'us',
  канада: 'ca',
  турция: 'tr',
  греция: 'gr',
  европа: 'eu',
};

export function getCountryCode(
  country?: string,
  explicitCode?: string,
): string | undefined {
  if (explicitCode && explicitCode.trim()) {
    return explicitCode.trim().toLowerCase();
  }
  if (!country) return undefined;
  return COUNTRY_NAME_TO_CODE[country.trim().toLowerCase()];
}

export function groupExternalOpinionsByCategory(
  sources: ExternalOpinion[],
): Record<ExternalSourceCategory, ExternalOpinion[]> {
  return {
    ru_sites: sources.filter((s) => s.category === 'ru_sites'),
    foreign_sites: sources.filter((s) => s.category === 'foreign_sites'),
    youtube: sources.filter((s) => s.category === 'youtube'),
  };
}

export function filterExpressHistory(
  items: ExpressHistoryItem[],
  filters: HistoryFilters,
): ExpressHistoryItem[] {
  return items.filter((item) => {
    if (
      filters.sport !== 'all' &&
      !item.legs.some((leg) => leg.sport === filters.sport)
    ) {
      return false;
    }
    if (filters.dateFrom && item.date < filters.dateFrom) {
      return false;
    }
    if (filters.dateTo && item.date > filters.dateTo) {
      return false;
    }
    if (filters.status !== 'all' && item.status !== filters.status) {
      return false;
    }
    return true;
  });
}

export function filterEventHistory(
  items: EventHistoryItem[],
  filters: HistoryFilters,
): EventHistoryItem[] {
  return items.filter((item) => {
    if (filters.sport !== 'all' && item.sport !== filters.sport) {
      return false;
    }
    if (filters.dateFrom && item.date < filters.dateFrom) {
      return false;
    }
    if (filters.dateTo && item.date > filters.dateTo) {
      return false;
    }
    if (filters.status !== 'all' && item.status !== filters.status) {
      return false;
    }
    return true;
  });
}

export interface HistorySummaryStats {
  totalAll: number;
  completedTotal: number;
  decidedTotal: number;
  won: number;
  lost: number;
  refund: number;
  pending: number;
  cancelled: number;
  accuracyPct: number | null;
}

/**
 * Статистика завершённых прогнозов:
 * отменённые (cancelled) и незавершённые (pending) события исключаются из расчётов.
 * Процент точности рассчитывается исключительно по завершённым исходам (успешно / (успешно + неуспешно)).
 */
export function computeHistorySummaryStats(
  statuses: HistoryStatus[],
): HistorySummaryStats {
  let won = 0;
  let lost = 0;
  let refund = 0;
  let pending = 0;
  let cancelled = 0;

  for (const status of statuses) {
    if (status === 'won') won += 1;
    else if (status === 'lost') lost += 1;
    else if (status === 'refund') refund += 1;
    else if (status === 'pending') pending += 1;
    else if (status === 'cancelled') cancelled += 1;
  }

  const decidedTotal = won + lost;
  const accuracyPct =
    decidedTotal > 0 ? Math.round((won / decidedTotal) * 1000) / 10 : null;

  return {
    totalAll: statuses.length,
    completedTotal: won + lost + refund,
    decidedTotal,
    won,
    lost,
    refund,
    pending,
    cancelled,
    accuracyPct,
  };
}

export function getParticipantInitials(name: string): string {
  const words = name
    .replace(/[-–—]/g, ' ')
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return '—';
  if (words.length === 1) {
    return words[0].slice(0, 3).toUpperCase();
  }
  return words
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase();
}

export function shiftIsoDate(dateStr: string, deltaDays: number): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  const yy = dt.getUTCFullYear();
  const mm = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(dt.getUTCDate()).padStart(2, '0');
  return `${yy}-${mm}-${dd}`;
}

export function formatTimeInTimezone(isoString: string, timezone: string): string {
  try {
    return new Intl.DateTimeFormat('ru-RU', {
      hour: '2-digit',
      minute: '2-digit',
      timeZone: timezone,
    }).format(new Date(isoString));
  } catch {
    return new Intl.DateTimeFormat('ru-RU', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(isoString));
  }
}

export function formatDateTimeInTimezone(isoString: string, timezone: string): string {
  try {
    return new Intl.DateTimeFormat('ru-RU', {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      timeZone: timezone,
    }).format(new Date(isoString));
  } catch {
    return new Intl.DateTimeFormat('ru-RU', {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(isoString));
  }
}

export function formatDisplayDate(dateStr: string): string {
  const parts = dateStr.split('-');
  if (parts.length !== 3) return dateStr;
  return `${parts[2]}.${parts[1]}.${parts[0]}`;
}

export function formatDayHeading(
  dateStr: string,
  todayStr: string = getCurrentGameDay('Asia/Almaty'),
): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const formatted = new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    timeZone: 'UTC',
  }).format(dt);

  if (dateStr === todayStr) return `Сегодня, ${formatted}`;
  if (dateStr === shiftIsoDate(todayStr, -1)) return `Вчера, ${formatted}`;
  if (dateStr === shiftIsoDate(todayStr, 1)) return `Завтра, ${formatted}`;
  return `${formatted} ${y}`;
}

export function formatRussianEventCount(count: number): string {
  const mod100 = count % 100;
  const mod10 = count % 10;
  if (mod100 >= 11 && mod100 <= 19) return `${count} событий`;
  if (mod10 === 1) return `${count} событие`;
  if (mod10 >= 2 && mod10 <= 4) return `${count} события`;
  return `${count} событий`;
}


export type LegRiskLevel = 'low' | 'mid' | 'high';

/** Риск события по оценке рынка: от 65% — надёжно, 55–65% — средний риск, ниже 55% — риск. */
export function legRisk(leg: ExpressLeg): { level: LegRiskLevel; pct: number; label: string } | null {
  const now = leg.marketNow?.probabilityPct;
  const pct = now ?? leg.market?.probabilityPct;
  if (pct == null || !Number.isFinite(pct)) return null;
  const level: LegRiskLevel = pct >= 65 ? 'low' : pct >= 55 ? 'mid' : 'high';
  const label = level === 'low' ? 'Надёжно' : level === 'mid' ? 'Средний риск' : 'Риск';
  return { level, pct, label };
}
