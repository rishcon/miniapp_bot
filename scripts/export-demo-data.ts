/**
 * Выгружает демо-набор frontend (src/data/mockData.ts) в JSON для backend.
 * Запуск: npm run export:demo
 * Даты в наборе относительны «сегодня»; baseDate позволяет backend
 * сдвинуть их к дате загрузки.
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DEMO_BASE_TODAY,
  DEMO_COMPETITIONS,
  DEMO_DATA_SOURCES,
  DEMO_EVENT_HISTORY,
  DEMO_EXPRESS_HISTORY,
  DEMO_EXPRESSES,
  DEMO_MATCHES,
} from '../src/data/mockData';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = resolve(root, 'backend/app/seed/demo_data.json');

mkdirSync(dirname(out), { recursive: true });
writeFileSync(
  out,
  JSON.stringify(
    {
      baseDate: DEMO_BASE_TODAY,
      competitions: DEMO_COMPETITIONS,
      matches: DEMO_MATCHES,
      expresses: DEMO_EXPRESSES,
      expressHistory: DEMO_EXPRESS_HISTORY,
      eventHistory: DEMO_EVENT_HISTORY,
      sources: DEMO_DATA_SOURCES,
    },
    null,
    1,
  ) + '\n',
  'utf8',
);
console.log(`Demo data exported to ${out}`);
