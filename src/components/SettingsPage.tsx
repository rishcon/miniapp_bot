import { useCallback, useEffect, useState } from 'react';
import {
  IoCheckmark,
  IoChevronBack,
  IoChevronForward,
  IoContrastOutline,
  IoInformationCircleOutline,
  IoLayersOutline,
  IoNotificationsOutline,
  IoPeopleOutline,
  IoServerOutline,
  IoTimeOutline,
  IoTrophyOutline,
} from 'react-icons/io5';
import { LargeTitle } from './ui/LargeTitle';
import {
  AVAILABLE_TIMEZONES,
  DEMO_DATA_BADGE,
} from '../data/mockData';
import { AccessList, ApiHealthStatus, sportiqApi } from '../services/api';
import { AccessPage } from './AccessPage';
import { triggerHaptic } from '../services/telegram';
import {
  Competition,
  DataMode,
  DataSourceHealth,
  SportId,
  ThemeMode,
  UserSettings,
} from '../types/analytics';
import {
  formatTimeInTimezone,
  SPORT_LABELS,
  SPORT_SCOPE_NOTES,
} from '../utils/analyticsLogic';
import { IosToggle, SportIcon } from './ui/SportPrimitives';

interface SettingsPageProps {
  settings: UserSettings;
  dataSources: DataSourceHealth[];
  apiHealth: ApiHealthStatus | null;
  isTelegram: boolean;
  onUpdateSettings: (next: UserSettings) => void;
  onCheckApiHealth: () => void;
  /** Каталог соревнований (с сервера или демо). */
  catalog: Competition[];
  /** Состояние сохранения настроек на сервере. */
  saveState?: SettingsSaveState;
}

export type SettingsSaveState =
  | { kind: 'idle' }
  | { kind: 'saving' }
  | { kind: 'saved' }
  | { kind: 'error'; message: string };

type SettingsSubSection =
  | 'root'
  | 'sports'
  | 'tournaments'
  | 'notifications'
  | 'appearance'
  | 'timezone'
  | 'sources'
  | 'access'
  | 'about';

const THEME_LABELS: Record<ThemeMode, string> = {
  light: 'Светлая',
  dark: 'Тёмная',
  system: 'Системная',
};

function SubPageHeader({
  title,
  onBack,
}: {
  title: string;
  onBack: () => void;
}) {
  return (
    <div className="px-4 py-3 flex items-center justify-between gap-2">
      <button
        type="button"
        onClick={() => {
          triggerHaptic('light');
          onBack();
        }}
        className="-ml-1.5 min-h-[40px] px-1.5 inline-flex items-center gap-1 text-[15px] font-medium text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
      >
        <IoChevronBack className="w-5 h-5" aria-hidden="true" />
        <span>Настройки</span>
      </button>
      <h1 className="text-[17px] font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
        {title}
      </h1>
      <span className="w-16" aria-hidden="true" />
    </div>
  );
}

/** Подписи блоков данных без названий сервисов. */
const DATA_LABELS: Record<string, { title: string; detail: string }> = {
  'src-flashscore': {
    title: 'Матчи, составы и коэффициенты',
    detail: 'Расписание, результаты, составы, статистика, коэффициенты 1xBet и Winline',
  },
  'src-google-sports': { title: 'Турнирные таблицы', detail: 'Таблицы и лидеры турниров' },
  olimpbet: { title: 'Коэффициенты Olimpbet', detail: 'Исход, тотал и фора по ближайшим матчам' },
  'src-tennis-api': { title: 'Теннис', detail: 'Расписание, результаты и рейтинги ATP и WTA' },
  winline: { title: 'Коэффициенты Winline', detail: 'Исход, тотал и фора по ближайшим матчам' },
  experts: { title: 'Мнения экспертов', detail: 'Прогнозы с сайтов прогнозов; на выбор исхода не влияют' },
  youtube: { title: 'Видеопрогнозы', detail: 'Прогнозы из видео аналитиков; на выбор исхода не влияют' },
};

export function SettingsPage({
  settings,
  dataSources,
  apiHealth,
  isTelegram,
  onUpdateSettings,
  onCheckApiHealth,
  catalog,
  saveState = { kind: 'idle' },
}: SettingsPageProps) {
  const [subSection, setSubSection] = useState<SettingsSubSection>('root');
  // Доступ видит только администратор: для остальных сервер отвечает 403 → раздел скрыт
  const [access, setAccess] = useState<AccessList | null>(null);
  const loadAccess = useCallback(() => {
    sportiqApi.fetchAccess().then(setAccess, () => setAccess(null));
  }, []);
  useEffect(() => {
    loadAccess();
  }, [loadAccess]);

  if (subSection === 'access' && access) {
    return (
      <div className="page-enter pb-6 space-y-4">
        <SubPageHeader title="Доступ" onBack={() => setSubSection('root')} />
        <AccessPage
          list={access}
          onGrant={async (id, name) => setAccess(await sportiqApi.grantAccess(id, name))}
          onRevoke={async (id) => setAccess(await sportiqApi.revokeAccess(id))}
          onDeny={async (id) => setAccess(await sportiqApi.denyAccess(id))}
        />
      </div>
    );
  }

  const toggleSport = (sport: SportId) => {
    triggerHaptic('selection');
    const exists = settings.selectedSports.includes(sport);
    const nextSports = exists
      ? settings.selectedSports.filter((s) => s !== sport)
      : [...settings.selectedSports, sport];
    onUpdateSettings({
      ...settings,
      selectedSports: nextSports.length > 0 ? nextSports : [sport],
    });
  };

  const toggleTournament = (competitionId: string) => {
    triggerHaptic('selection');
    const exists = settings.selectedCompetitionIds.includes(competitionId);
    const next = exists
      ? settings.selectedCompetitionIds.filter((id) => id !== competitionId)
      : [...settings.selectedCompetitionIds, competitionId];
    onUpdateSettings({
      ...settings,
      selectedCompetitionIds: next,
    });
  };

  const toggleNotification = (
    key: keyof UserSettings['notifications'],
    nextValue: boolean,
  ) => {
    triggerHaptic('selection');
    onUpdateSettings({
      ...settings,
      notifications: {
        ...settings.notifications,
        [key]: nextValue,
      },
    });
  };

  const setTheme = (theme: ThemeMode) => {
    triggerHaptic('selection');
    onUpdateSettings({
      ...settings,
      theme,
      useTelegramTheme: theme === 'system',
    });
  };

  const setDataMode = (dataMode: DataMode) => {
    triggerHaptic('selection');
    onUpdateSettings({
      ...settings,
      dataMode,
    });
  };

  const currentTzLabel =
    AVAILABLE_TIMEZONES.find((z) => z.value === settings.timezone)?.label ??
    settings.timezone;

  const activeNotificationsCount = Object.values(settings.notifications).filter(
    Boolean,
  ).length;

  if (subSection === 'sports') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Виды спорта" onBack={() => setSubSection('root')} />
        <div className="px-4 space-y-3">
          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
            {(Object.keys(SPORT_LABELS) as SportId[]).map((sportId) => {
              const selected = settings.selectedSports.includes(sportId);
              return (
                <button
                  key={sportId}
                  type="button"
                  onClick={() => toggleSport(sportId)}
                  className="w-full py-3 px-1 flex items-center justify-between gap-3 text-left min-h-[54px] ios-pressable hover:opacity-75 transition-opacity"
                >
                  <span className="flex items-center gap-3 min-w-0">
                    <SportIcon
                      sport={sportId}
                      className="w-[18px] h-[18px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0"
                    />
                    <span className="min-w-0">
                      <span className="block text-[15px] text-[#111111] dark:text-[#F5F5F7]">
                        {SPORT_LABELS[sportId]}
                      </span>
                      <span className="block text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                        {SPORT_SCOPE_NOTES[sportId]}
                      </span>
                    </span>
                  </span>
                  {selected && (
                    <IoCheckmark
                      className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF] shrink-0"
                      aria-hidden="true"
                    />
                  )}
                </button>
              );
            })}
          </div>
          <p className="px-1 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            Товарищеские и благотворительные матчи исключены из каталога.
          </p>
        </div>
      </div>
    );
  }

  if (subSection === 'tournaments') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Чемпионаты" onBack={() => setSubSection('root')} />
        <div className="px-4 space-y-6">
          {settings.selectedSports.map((sportId) => (
            <div key={sportId} className="space-y-1.5">
              <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
                {SPORT_LABELS[sportId]}
              </p>
              <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                {catalog.filter((c) => c.sport === sportId && c.enabled).map((competition) => {
                  const selected = settings.selectedCompetitionIds.includes(competition.id);
                  return (
                    <button
                      key={competition.id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleTournament(competition.id)}
                      className="w-full py-3 px-1 flex items-center justify-between gap-2 text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[48px] text-left ios-pressable hover:opacity-75 transition-opacity"
                    >
                      <span className="truncate">{competition.name}</span>
                      {selected && (
                        <IoCheckmark
                          className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF] shrink-0"
                          aria-hidden="true"
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (subSection === 'notifications') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Уведомления" onBack={() => setSubSection('root')} />
        <div className="px-4">
          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
            {[
              {
                key: 'preliminaryReady' as const,
                label: 'Предварительный анализ (за 8–10 ч)',
              },
              {
                key: 'recheckReady' as const,
                label: 'Повторная проверка (за 30 мин)',
              },
              {
                key: 'lineupsConfirmed' as const,
                label: 'Публикация официальных составов',
              },
              { key: 'matchStarted' as const, label: 'Матч из экспресса начался' },
              { key: 'matchFinished' as const, label: 'Матч завершён: прошло или нет' },
              { key: 'expressFinished' as const, label: 'Итог экспресса' },
            ].map((item) => (
              <div
                key={item.key}
                className="py-3 px-1 flex items-center justify-between gap-3 min-h-[52px]"
              >
                <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
                  {item.label}
                </span>
                <IosToggle
                  checked={settings.notifications[item.key]}
                  onChange={(next) => toggleNotification(item.key, next)}
                  label={item.label}
                />
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (subSection === 'appearance') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Оформление" onBack={() => setSubSection('root')} />
        <div className="px-4 space-y-6">
          <div className="space-y-1.5">
            <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
              Тема интерфейса
            </p>
            <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
              {(['light', 'dark', 'system'] as ThemeMode[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setTheme(mode)}
                  aria-pressed={settings.theme === mode}
                  className="w-full py-3 px-1 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
                >
                  <span>{THEME_LABELS[mode]}</span>
                  {settings.theme === mode && (
                    <IoCheckmark
                      className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]"
                      aria-hidden="true"
                    />
                  )}
                </button>
              ))}
            </div>
          </div>

          {isTelegram && (
            <div className="py-3 px-1 flex items-center justify-between gap-3 min-h-[52px] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
              <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
                Синхронизация с темой Telegram
              </span>
              <IosToggle
                checked={settings.useTelegramTheme}
                onChange={(next) => {
                  triggerHaptic('selection');
                  onUpdateSettings({ ...settings, useTelegramTheme: next });
                }}
                label="Синхронизация с темой Telegram"
              />
            </div>
          )}
        </div>
      </div>
    );
  }

  if (subSection === 'timezone') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Часовой пояс" onBack={() => setSubSection('root')} />
        <div className="px-4 space-y-3">
          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
            {AVAILABLE_TIMEZONES.map((tz) => (
              <button
                key={tz.value}
                type="button"
                onClick={() => {
                  triggerHaptic('selection');
                  onUpdateSettings({ ...settings, timezone: tz.value });
                }}
                className="w-full py-3 px-1 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
              >
                <span>{tz.label}</span>
                {settings.timezone === tz.value && (
                  <IoCheckmark
                    className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]"
                    aria-hidden="true"
                  />
                )}
              </button>
            ))}
          </div>
          <p className="px-1 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            По умолчанию используется часовой пояс Asia/Almaty (UTC+5).
          </p>
        </div>
      </div>
    );
  }

  if (subSection === 'sources') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="Обновление данных" onBack={() => setSubSection('about')} />
        <div className="px-4 space-y-6">
          {import.meta.env.DEV && (
          <div className="space-y-2">
            <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
              Режим работы
            </p>
            <div className="space-y-3 py-2">
              <div
                className="grid grid-cols-2 gap-2"
                role="tablist"
                aria-label="Режим источника данных"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={settings.dataMode === 'demo'}
                  onClick={() => setDataMode('demo')}
                  className={`min-h-[38px] px-3 rounded-[10px] text-[13px] font-semibold transition-colors border ${
                    settings.dataMode === 'demo'
                      ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white border-transparent'
                      : 'border-[#E5E5EA] dark:border-[#2C2C2E] text-[#6E6E73] dark:text-[#8E8E93]'
                  }`}
                >
                  Демо-режим
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={settings.dataMode === 'fastapi'}
                  onClick={() => setDataMode('fastapi')}
                  className={`min-h-[38px] px-3 rounded-[10px] text-[13px] font-semibold transition-colors border ${
                    settings.dataMode === 'fastapi'
                      ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white border-transparent'
                      : 'border-[#E5E5EA] dark:border-[#2C2C2E] text-[#6E6E73] dark:text-[#8E8E93]'
                  }`}
                >
                  FastAPI backend
                </button>
              </div>

              <div className="space-y-1.5 pt-1">
                <label
                  htmlFor="fastapi-url"
                  className="block text-[12px] text-[#6E6E73] dark:text-[#8E8E93]"
                >
                  Адрес сервера FastAPI
                </label>
                <input
                  id="fastapi-url"
                  type="url"
                  value={settings.apiBaseUrl}
                  onChange={(e) =>
                    onUpdateSettings({ ...settings, apiBaseUrl: e.target.value })
                  }
                  className="w-full min-h-[40px] px-3 border-b border-[#111111] dark:border-[#F5F5F7] bg-transparent text-[14px] text-[#111111] dark:text-[#F5F5F7] focus:outline-none"
                />
              </div>

              <div className="flex items-center justify-between gap-2 pt-1">
                <span className="text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                  {apiHealth?.message ?? DEMO_DATA_BADGE}
                </span>
                <button
                  type="button"
                  onClick={onCheckApiHealth}
                  className="min-h-[36px] px-3 text-[13px] font-semibold text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
                >
                  Проверить
                </button>
              </div>
            </div>
          </div>
          )}

          <div className="space-y-2">
            <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
              Что обновляется
            </p>
            <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
              {dataSources.map((src) => (
                <div
                  key={src.id}
                  className="py-3 px-1 flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <p className="text-[15px] text-[#111111] dark:text-[#F5F5F7] truncate">
                      {DATA_LABELS[src.id]?.title ?? src.name}
                    </p>
                    <p className="text-[13px] text-[#8E8E93] line-clamp-2">{DATA_LABELS[src.id]?.detail ?? src.scope}</p>
                  </div>
                  <div className="text-right shrink-0 text-[13px]">
                    <p className="inline-flex items-center gap-1.5 text-[#8E8E93]">
                      <span
                        aria-hidden="true"
                        className={`w-[7px] h-[7px] rounded-full ${
                          src.status === 'online'
                            ? 'bg-[#157A36] dark:bg-[#30D158]'
                            : src.status === 'degraded'
                              ? 'bg-[#F5B300]'
                              : 'bg-[#E5352B] dark:bg-[#FF453A]'
                        }`}
                      />
                      {src.status === 'online'
                        ? 'Активен'
                        : src.status === 'degraded'
                          ? 'Задержка'
                          : 'Отключён'}
                    </p>
                    <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                      {formatTimeInTimezone(src.lastSync, settings.timezone)}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    );
  }

  const offline = dataSources.filter((s) => s.status !== 'online');
  const sourcesSummary = dataSources.length === 0
    ? '—'
    : offline.length === 0
      ? 'Все работают'
      : `Сбои: ${offline.length}`;

  if (subSection === 'about') {
    return (
      <div className="page-enter pb-4 space-y-4">
        <SubPageHeader title="О приложении" onBack={() => setSubSection('root')} />
        <div className="px-4 space-y-6">
          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] text-[14px]">
            <div className="py-3 px-1 flex items-center justify-between gap-2">
              <span className="text-[#6E6E73] dark:text-[#8E8E93]">Название</span>
              <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">SPORTIQ</span>
            </div>
            <div className="py-3 px-1 flex items-center justify-between gap-2">
              <span className="text-[#6E6E73] dark:text-[#8E8E93]">Назначение</span>
              <span className="text-[#111111] dark:text-[#F5F5F7]">
                Личный спортивный трекер
              </span>
            </div>
            <div className="py-3 px-1 flex items-center justify-between gap-2">
              <span className="text-[#6E6E73] dark:text-[#8E8E93]">Часовой пояс</span>
              <span className="text-[#111111] dark:text-[#F5F5F7]">{settings.timezone}</span>
            </div>
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                setSubSection('sources');
              }}
              className="w-full py-3 px-1 flex items-center justify-between gap-2 text-left pressable"
            >
              <span className="text-[#6E6E73] dark:text-[#8E8E93]">Обновление данных</span>
              <span className="flex items-center gap-1.5 text-[#111111] dark:text-[#F5F5F7]">
                {sourcesSummary}
                <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
              </span>
            </button>
          </div>

          <div className="space-y-2 text-[15px] text-[#3A3A3C] dark:text-[#AEAEB2] px-1 leading-snug">
            <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">О методике</p>
            <p>
              Экспрессы собираются из исходов, которые букмекеры в совокупности считают самыми вероятными
              (вероятность — по 1xBet, Winline и Olimpbet без маржи), в рамках правил: 2 события, кэф события
              1.30–2.10; экспресс №1 — общий кэф от 2.50, №2 — от 3.00 (если такой пары нет — от 2.50) и только если все
              его события поддерживают эксперты. Сначала выбирается самая вероятная пара; в футболе вероятность
              рынка уточняется поправкой, проверенной на истории.
              Исходы, против которых статистика команд по линии ставки, и исходы, которые на истории проходят
              хуже оценки рынка, не берутся. Весь экспресс — в одной конторе, где общий кэф выше.
            </p>
            <p>
              Перед сборкой ИИ проверяет новости, травмы и составы и предупреждает о серьёзных доводах против (событие
              не снимает — решаете вы); за 30 минут до начала —
              повторная проверка коэффициента и состава.
            </p>
            <p className="text-[#8E8E93]">
              Это оценка рынка, а не гарантия результата. Собственная модель проходит проверку на истории и на выбор
              пока не влияет. Товарищеские и благотворительные матчи не анализируются.
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="px-4 pt-3 pb-4 space-y-6">
      <LargeTitle title="Настройки" />
      {saveState.kind !== 'idle' && (
        <p
          role={saveState.kind === 'error' ? 'alert' : 'status'}
          className={`-mt-4 text-[12px] ${
            saveState.kind === 'error'
              ? 'text-[#D93025] dark:text-[#FF453A]'
              : 'text-[#6E6E73] dark:text-[#8E8E93]'
          }`}
        >
          {saveState.kind === 'saving'
            ? 'Сохранение…'
            : saveState.kind === 'saved'
              ? 'Настройки сохранены'
              : saveState.message}
        </p>
      )}

      {/* Группа 1: Виды спорта, Чемпионаты, Уведомления */}
      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('sports');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoTrophyOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              Виды спорта
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span className="tabular-nums">{settings.selectedSports.length}</span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('tournaments');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoLayersOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              Чемпионаты
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span className="tabular-nums">
              {catalog.filter((c) => c.enabled && settings.selectedCompetitionIds.includes(c.id)).length}
            </span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('notifications');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoNotificationsOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              Уведомления
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span className="tabular-nums">{activeNotificationsCount}</span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>
      </div>

      {access && (
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              loadAccess();
              setSubSection('access');
            }}
            className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
          >
            <span className="flex items-center gap-3 min-w-0">
              <IoPeopleOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
              <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">Доступ</span>
            </span>
            <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
              {access.requests.length > 0 ? (
                <span className="min-w-[22px] h-[22px] px-1.5 rounded-full bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[13px] font-semibold tabular-nums inline-flex items-center justify-center">
                  {access.requests.length}
                </span>
              ) : (
                <span className="tabular-nums">{access.members.length + access.admins.length}</span>
              )}
              <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
            </span>
          </button>
        </div>
      )}

      {/* Группа 2: Оформление, Часовой пояс, Источники данных */}
      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('appearance');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoContrastOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              Оформление
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span>{THEME_LABELS[settings.theme]}</span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('timezone');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoTimeOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              Часовой пояс
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span className="truncate max-w-[140px]">{currentTzLabel}</span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>

      </div>

      {/* Группа 3: О приложении */}
      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            setSubSection('about');
          }}
          className="w-full py-3 px-1 flex items-center justify-between gap-3 min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
        >
          <span className="flex items-center gap-3 min-w-0">
            <IoInformationCircleOutline className="w-[19px] h-[19px] text-[#6E6E73] dark:text-[#AEAEB2] shrink-0" aria-hidden="true" />
            <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">
              О приложении
            </span>
          </span>
          <span className="flex items-center gap-1.5 text-[14px] text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
            <span>SPORTIQ</span>
            <IoChevronForward className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
          </span>
        </button>
      </div>
    </div>
  );
}
