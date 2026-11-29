import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULT_USER_SETTINGS, DEMO_COMPETITIONS } from '../data/mockData';
import { normalizeStoredSettings } from './settingsStorage';

test('миграция v4: названия турниров переводятся в ID каталога', () => {
  const migrated = normalizeStoredSettings(
    { selectedTournaments: ['КХЛ', 'НХЛ', 'Несуществующая лига'] },
    DEFAULT_USER_SETTINGS,
    DEMO_COMPETITIONS,
  );
  assert.deepEqual(migrated.selectedCompetitionIds, ['hk-khl', 'hk-nhl']);
  assert.equal('selectedTournaments' in migrated, false);
});

test('production: режим данных и адрес API нельзя переопределить из кеша', () => {
  const s = normalizeStoredSettings(
    { dataMode: 'fastapi', apiBaseUrl: 'https://evil.example' },
    DEFAULT_USER_SETTINGS,
    DEMO_COMPETITIONS,
    { dataMode: 'demo', apiBaseUrl: 'http://localhost:8000' },
  );
  assert.equal(s.dataMode, 'demo');
  assert.equal(s.apiBaseUrl, 'http://localhost:8000');
});
