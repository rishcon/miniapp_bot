import test from 'node:test';
import assert from 'node:assert/strict';
import {
  matchWhere,
  computeHistorySummaryStats,
  computeTotalOdds,
  deriveExpressIsChanged,
  deriveExpressReadiness,
  getNextScheduledCheck,
  isOddsQuoteStale,
  filterEventHistory,
  filterExpressHistory,
  filterMatches,
  formatCalculatedProbability,
  formatDayHeading,
  formatDisplayDate,
  getCountryCode,
  getCurrentDateInTimezone,
  getExpressesByDate,
  groupExternalOpinionsByCategory,
  groupMatchesByTournament,
  isAllowedCatalogMatch,
  shiftIsoDate,
  getCurrentGameDay,
  validateExpressRules,
} from './analyticsLogic';
import {
  DEMO_BASE_TODAY,
  DEMO_EVENT_HISTORY,
  DEMO_EXPRESS_HISTORY,
  DEMO_EXPRESSES,
  DEMO_MATCHES,
} from '../data/mockData';

test('DEMO_EXPRESSES meet business rules and match leg statuses strictly', () => {
  const expressesToday = getExpressesByDate(DEMO_EXPRESSES, DEMO_BASE_TODAY);
  assert.equal(expressesToday.length, 2);

  const check = validateExpressRules(expressesToday, DEMO_MATCHES);
  assert.equal(check.valid, true, check.errors.join('; '));

  assert.equal(
    deriveExpressReadiness([{ status: 'confirmed' }, { status: 'confirmed' }]),
    'confirmed',
  );
  assert.equal(
    deriveExpressReadiness([{ status: 'confirmed' }, { status: 'cancelled' }]),
    'cancelled',
  );

  const emptyDay = getExpressesByDate(DEMO_EXPRESSES, shiftIsoDate(DEMO_BASE_TODAY, -1));
  assert.equal(emptyDay.length, 0);
});

test('Sport catalog excludes women football, women hockey, and friendlies', () => {
  assert.ok(DEMO_MATCHES.every((m) => isAllowedCatalogMatch(m)));

  const footballOnly = filterMatches(DEMO_MATCHES, {
    sport: 'football',
    competitionId: 'all',
    date: 'all',
  });
  assert.ok(footballOnly.length >= 2);
  assert.ok(footballOnly.every((m) => m.sport === 'football' && m.gender === 'men'));

  const hockeyOnly = filterMatches(DEMO_MATCHES, {
    sport: 'hockey',
    competitionId: 'all',
    date: 'all',
  });
  assert.ok(hockeyOnly.every((m) => m.sport === 'hockey' && m.gender === 'men'));
});

test('groupMatchesByTournament groups matches cleanly under tournament headers', () => {
  const groups = groupMatchesByTournament(DEMO_MATCHES);
  assert.ok(groups.length >= 6);
  assert.ok(groups.every((g) => g.matches.length > 0));
  const epl = groups.find((g) => g.tournament === 'Английская Премьер-лига');
  assert.equal(epl?.countryCode, 'gb-eng');
});

test('History filters and completed summary stats exclude cancelled and pending events', () => {
  const wonExpresses = filterExpressHistory(DEMO_EXPRESS_HISTORY, {
    sport: 'all',
    dateFrom: '2020-01-01',
    dateTo: '2099-12-31',
    status: 'won',
  });
  assert.equal(wonExpresses.length, 1);

  const cancelledEvents = filterEventHistory(DEMO_EVENT_HISTORY, {
    sport: 'all',
    dateFrom: '2020-01-01',
    dateTo: '2099-12-31',
    status: 'cancelled',
  });
  assert.equal(cancelledEvents.length, 1);

  const stats = computeHistorySummaryStats(DEMO_EVENT_HISTORY.map((e) => e.status));
  assert.equal(stats.totalAll, 10);
  assert.equal(stats.won, 5);
  assert.equal(stats.lost, 2);
  assert.equal(stats.refund, 1);
  assert.equal(stats.pending, 1);
  assert.equal(stats.cancelled, 1);
  assert.equal(stats.completedTotal, 8);
  assert.equal(stats.decidedTotal, 7);
  assert.equal(stats.accuracyPct, 71.4);

  const emptyStats = computeHistorySummaryStats(['pending', 'cancelled']);
  assert.equal(emptyStats.accuracyPct, null);
});

test('External opinions group cleanly by ru_sites, foreign_sites, and youtube', () => {
  const arsenalMatch = DEMO_MATCHES.find((m) => m.id === 'm-fb-ars-che');
  assert.ok(arsenalMatch);
  const grouped = groupExternalOpinionsByCategory(arsenalMatch.externalOpinions.sources);
  assert.equal(grouped.ru_sites.length, 1);
  assert.equal(grouped.foreign_sites.length, 2);
  assert.equal(grouped.youtube.length, 1);
});

test('Calculated probability displays honest fallback when absent and percentage when provided', () => {
  assert.equal(formatCalculatedProbability(null), 'Недостаточно данных');
  assert.equal(formatCalculatedProbability(undefined), 'Недостаточно данных');
  assert.equal(formatCalculatedProbability(64.2), '64.2%');
});

test('getCountryCode resolves Russian country names and explicit ISO codes', () => {
  assert.equal(getCountryCode('Англия'), 'gb-eng');
  assert.equal(getCountryCode('Россия'), 'ru');
  assert.equal(getCountryCode('Саудовская Аравия'), 'sa');
  assert.equal(getCountryCode('Россия', 'BY'), 'by');
  assert.equal(getCountryCode('Неизвестно'), undefined);
});

test('getCurrentDateInTimezone, shiftIsoDate, and formatDayHeading work cleanly', () => {
  const fixedNow = new Date('2026-11-28T20:00:00Z');
  assert.equal(getCurrentDateInTimezone('Asia/Almaty', fixedNow), '2026-11-29');
  assert.equal(getCurrentDateInTimezone('Europe/London', fixedNow), '2026-11-28');
  assert.equal(shiftIsoDate('2026-11-28', 1), '2026-11-29');
  assert.equal(shiftIsoDate('2026-11-28', -1), '2026-11-27');
  assert.equal(formatDisplayDate('2026-11-28'), '28.11.2026');
  assert.ok(formatDayHeading('2026-11-28', '2026-11-28').startsWith('Сегодня'));
});

// ---------------------------------------------------------------------------
// Исправления по разделу 3 ТЗ
// ---------------------------------------------------------------------------

const baseExpress = DEMO_EXPRESSES[0];

function withLegs(
  legs: typeof baseExpress.legs,
  patch: Partial<typeof baseExpress> = {},
): typeof baseExpress {
  return {
    ...baseExpress,
    legs,
    totalOdds: computeTotalOdds(legs),
    status: deriveExpressReadiness(legs),
    isChanged: deriveExpressIsChanged(legs),
    ...patch,
  };
}

test('readiness: «изменён» не скрывает ожидание повторной проверки', () => {
  const legs = [
    { status: 'confirmed' as const, isChanged: false },
    { status: 'awaiting_recheck' as const, isChanged: true },
  ];
  assert.equal(deriveExpressReadiness(legs), 'awaiting_recheck');
  assert.equal(deriveExpressIsChanged(legs), true);
  // Подтверждён, только когда подтверждены все события
  assert.equal(
    deriveExpressReadiness([{ status: 'confirmed' }, { status: 'preliminary' }]),
    'preliminary',
  );
  // Демо: экспресс №1 изменён, но ещё ждёт проверки
  assert.equal(DEMO_EXPRESSES[0].status, 'awaiting_recheck');
  assert.equal(DEMO_EXPRESSES[0].isChanged, true);
});

test('validateExpressRules: общий коэффициент равен произведению', () => {
  const ok = withLegs(baseExpress.legs);
  assert.equal(validateExpressRules([ok]).valid, true);

  const wrong = withLegs(baseExpress.legs, { totalOdds: 5.0 });
  const res = validateExpressRules([wrong]);
  assert.equal(res.valid, false);
  assert.ok(res.errors.some((e) => e.includes('произведению')));
});

test('validateExpressRules: не более двух экспрессов в сутки', () => {
  const [a, b] = DEMO_EXPRESSES;
  const legsC = b.legs.map((l) => ({ ...l, id: l.id + '-c', matchId: l.matchId + '-c' }));
  const c = withLegs(legsC, { id: 'exp-3', title: 'Экспресс №3', date: a.date });
  const res = validateExpressRules([a, b, c]);
  assert.ok(res.errors.some((e) => e.includes('не более 2')), res.errors.join('; '));
});

test('validateExpressRules: повтор матча, неизвестный матч, отчёт после начала', () => {
  const [a, b] = DEMO_EXPRESSES;
  const dup = withLegs([b.legs[0], { ...a.legs[0], id: 'dup' }], { id: 'exp-dup', date: a.date });
  assert.ok(
    validateExpressRules([a, dup]).errors.some((e) => e.includes('Повторяющийся матч')),
  );

  const unknown = withLegs([{ ...a.legs[0], matchId: 'm-missing' }, a.legs[1]]);
  assert.ok(
    validateExpressRules([unknown], DEMO_MATCHES).errors.some((e) =>
      e.includes('неизвестный матч'),
    ),
  );

  const late = withLegs(a.legs, {
    lastUpdatedIso: new Date(Date.parse(a.legs[0].startTimeIso) + 60_000).toISOString(),
  });
  assert.ok(validateExpressRules([late]).errors.some((e) => e.includes('предматчевым')));
});

test('getExpressesByDate: все события должны входить в выбранные спорт и турниры', () => {
  const today = DEMO_BASE_TODAY;
  // Хоккей выключен — экспресс №1 (с матчем КХЛ) скрыт, хотя футбол включён
  const noHockey = getExpressesByDate(DEMO_EXPRESSES, today, {
    enabledSports: ['football', 'basketball', 'volleyball', 'tennis'],
    todayDate: today,
  });
  assert.deepEqual(noHockey.map((e) => e.id), ['exp-2']);

  // Выключен турнир КХЛ — тот же результат по ID турнира
  const allIds = DEMO_EXPRESSES.flatMap((e) => e.legs.map((l) => l.competitionId));
  const noKhl = getExpressesByDate(DEMO_EXPRESSES, today, {
    enabledCompetitionIds: allIds.filter((id) => id !== 'hk-khl'),
    todayDate: today,
  });
  assert.deepEqual(noKhl.map((e) => e.id), ['exp-2']);

  // Прошедшие отчёты не скрываются текущими настройками
  const past = getExpressesByDate(DEMO_EXPRESSES, today, {
    enabledSports: ['football'],
    todayDate: shiftIsoDate(today, 1),
  });
  assert.equal(past.length, 2);
});

test('filterMatches: фильтр по ID турнира, а не по названию', () => {
  const khl = filterMatches(DEMO_MATCHES, { sport: 'all', competitionId: 'hk-khl', date: 'all' });
  assert.ok(khl.length > 0);
  assert.ok(khl.every((m) => m.competitionId === 'hk-khl'));

  const enabledOnlyNhl = filterMatches(
    DEMO_MATCHES,
    { sport: 'all', competitionId: 'all', date: 'all' },
    undefined,
    ['hk-nhl'],
  );
  assert.ok(enabledOnlyNhl.every((m) => m.competitionId === 'hk-nhl'));
});

test('filterMatches: фильтр по полу соревнования', () => {
  const women = filterMatches(DEMO_MATCHES, { sport: 'all', competitionId: 'all', date: 'all', gender: 'women' });
  const men = filterMatches(DEMO_MATCHES, { sport: 'all', competitionId: 'all', date: 'all', gender: 'men' });
  const all = filterMatches(DEMO_MATCHES, { sport: 'all', competitionId: 'all', date: 'all', gender: 'all' });
  assert.ok(women.every((m) => m.gender === 'women'));
  assert.ok(men.every((m) => m.gender === 'men'));
  assert.equal(women.length + men.length, all.length);
});

test('isOddsQuoteStale и ближайшая проверка', () => {
  const now = new Date('2026-11-29T12:00:00Z');
  assert.equal(isOddsQuoteStale(undefined, now), true);
  assert.equal(
    isOddsQuoteStale({ bookmaker: 'b', source: 's', fetchedAt: '2026-11-29T11:30:00Z' }, now),
    false,
  );
  assert.equal(
    isOddsQuoteStale({ bookmaker: 'b', source: 's', fetchedAt: '2026-11-29T10:00:00Z' }, now),
    true,
  );
  assert.ok(getNextScheduledCheck(DEMO_EXPRESSES[0]));
});

test('getCurrentGameDay: night before 06:00 belongs to the previous day', () => {
  // 00:30 по Алматы 1 декабря = 19:30 UTC 30 ноября
  assert.equal(getCurrentGameDay('Asia/Almaty', new Date('2026-11-30T19:30:00Z')), '2026-11-30');
  // 06:00 по Алматы = 01:00 UTC — уже новый игровой день
  assert.equal(getCurrentGameDay('Asia/Almaty', new Date('2026-12-01T01:00:00Z')), '2026-12-01');
});

test('computeBookmakerStats: итог отдельно по каждой конторе, без смешивания', async () => {
  const { computeBookmakerStats } = await import('./analyticsLogic');
  const row = (bookmaker: string, total: number | null) => ({ bookmaker, available: total != null, total });
  const stats = computeBookmakerStats([
    { status: 'won', bookmakerTotals: [row('1xBet', 3.06), row('Winline', 3.08), row('Olimpbet', 3.1)] },
    { status: 'lost', bookmakerTotals: [row('1xBet', 3.2), row('Winline', 3.25), row('Olimpbet', null)] },
    { status: 'pending', bookmakerTotals: [row('1xBet', 5)] },
    { status: 'won' },
  ]);
  const by = Object.fromEntries(stats.map((s) => [s.bookmaker, s]));
  assert.deepEqual(by['1xBet'], { bookmaker: '1xBet', settled: 2, won: 1, profit: 1.06 });
  assert.deepEqual(by['Winline'], { bookmaker: 'Winline', settled: 2, won: 1, profit: 1.08 });
  // у Olimpbet проигранного экспресса не было целиком — в итог не входит
  assert.deepEqual(by['Olimpbet'], { bookmaker: 'Olimpbet', settled: 1, won: 1, profit: 2.1 });
});

test('matchWhere: вид спорта · страна · турнир, без повтора страны', () => {
  assert.equal(matchWhere({ sport: 'football', country: 'Англия', tournament: 'Английская Премьер-лига' }),
    'Футбол · Английская Премьер-лига');
  assert.equal(matchWhere({ sport: 'football', country: 'Россия', tournament: 'Чемпионат России' }), 'Футбол · Чемпионат России');
  assert.equal(matchWhere({ sport: 'hockey', country: 'США', tournament: 'НХЛ' }), 'Хоккей · США · НХЛ');
  assert.equal(matchWhere({ sport: 'volleyball', tournament: 'Суперлига' }), 'Волейбол · Суперлига');
});
