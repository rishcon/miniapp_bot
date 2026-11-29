import test from 'node:test';
import assert from 'node:assert/strict';
import {
  computeHistorySummaryStats,
  deriveExpressStatus,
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
    deriveExpressStatus([{ status: 'confirmed' }, { status: 'confirmed' }]),
    'confirmed',
  );
  assert.equal(
    deriveExpressStatus([{ status: 'confirmed' }, { status: 'changed' }]),
    'changed',
  );
  assert.equal(
    deriveExpressStatus([{ status: 'confirmed' }, { status: 'cancelled' }]),
    'cancelled',
  );

  const emptyDay = getExpressesByDate(DEMO_EXPRESSES, shiftIsoDate(DEMO_BASE_TODAY, -1));
  assert.equal(emptyDay.length, 0);
});

test('Sport catalog excludes women football, women hockey, and friendlies', () => {
  assert.ok(DEMO_MATCHES.every((m) => isAllowedCatalogMatch(m)));

  const footballOnly = filterMatches(DEMO_MATCHES, {
    sport: 'football',
    tournament: 'all',
    date: 'all',
  });
  assert.ok(footballOnly.length >= 2);
  assert.ok(footballOnly.every((m) => m.sport === 'football' && m.gender === 'men'));

  const hockeyOnly = filterMatches(DEMO_MATCHES, {
    sport: 'hockey',
    tournament: 'all',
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
