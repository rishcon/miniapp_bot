import { Competition, DataMode, UserSettings } from '../types/analytics';

export const SETTINGS_STORAGE_KEY = 'sportiq_settings_v5';
const LEGACY_STORAGE_KEYS = ['sportiq_settings_v4'];

type StoredSettings = Partial<UserSettings> & {
  /** v4: турниры хранились русскими названиями. */
  selectedTournaments?: string[];
};

/**
 * Приводит сохранённые настройки к текущей схеме.
 * Названия турниров из v4 переводятся в идентификаторы каталога;
 * неизвестные названия отбрасываются.
 */
export function normalizeStoredSettings(
  raw: StoredSettings,
  defaults: UserSettings,
  catalog: Competition[],
  enforcedMode?: { dataMode: DataMode; apiBaseUrl: string },
): UserSettings {
  const { selectedTournaments, ...rest } = raw;
  let selectedCompetitionIds = rest.selectedCompetitionIds;
  if (!selectedCompetitionIds && selectedTournaments) {
    const idByName = new Map(catalog.map((c) => [c.name, c.id]));
    selectedCompetitionIds = selectedTournaments
      .map((name) => idByName.get(name))
      .filter((id): id is string => id !== undefined);
  }
  const merged: UserSettings = {
    ...defaults,
    ...rest,
    selectedCompetitionIds: selectedCompetitionIds ?? defaults.selectedCompetitionIds,
    notifications: {
      ...defaults.notifications,
      ...(rest.notifications ?? {}),
    },
  };
  if (enforcedMode) {
    merged.dataMode = enforcedMode.dataMode;
    merged.apiBaseUrl = enforcedMode.apiBaseUrl;
  }
  return merged;
}

export function loadStoredSettings(
  defaults: UserSettings,
  catalog: Competition[],
  enforcedMode?: { dataMode: DataMode; apiBaseUrl: string },
): UserSettings {
  try {
    const keys = [SETTINGS_STORAGE_KEY, ...LEGACY_STORAGE_KEYS];
    for (const key of keys) {
      const raw = localStorage.getItem(key);
      if (raw) {
        return normalizeStoredSettings(
          JSON.parse(raw) as StoredSettings,
          defaults,
          catalog,
          enforcedMode,
        );
      }
    }
  } catch {
    // Повреждённый кеш — используем значения по умолчанию
  }
  return enforcedMode ? { ...defaults, ...enforcedMode } : defaults;
}

/** Локальный кеш: только для удобства (тема и т. п.). Источник истины — сервер. */
export function cacheSettings(settings: UserSettings): void {
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
    for (const key of LEGACY_STORAGE_KEYS) localStorage.removeItem(key);
  } catch {
    // Квота или приватный режим
  }
}
