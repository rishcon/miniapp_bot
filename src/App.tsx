import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  IoSettings,
  IoSettingsOutline,
  IoTime,
  IoTimeOutline,
  IoToday,
  IoTodayOutline,
  IoTrophy,
  IoTrophyOutline,
} from 'react-icons/io5';
import { ExpressDetailPage } from './components/ExpressDetailPage';
import { HistoryPage } from './components/HistoryPage';
import { MatchDetailPage } from './components/MatchDetailPage';
import { MatchesPage } from './components/MatchesPage';
import { SettingsPage } from './components/SettingsPage';
import { ErrorState, LoadingList } from './components/StateView';
import { TodayPage } from './components/TodayPage';
import { PullToRefresh } from './components/ui/PullToRefresh';
import {
  DEFAULT_USER_SETTINGS,
  DEMO_DATA_SOURCES,
  DEMO_EVENT_HISTORY,
  DEMO_EXPRESS_HISTORY,
  DEMO_EXPRESSES,
  DEMO_MATCHES,
} from './data/mockData';
import {
  ApiErrorCode,
  ApiHealthStatus,
  ApiServiceError,
  sportiqApi,
} from './services/api';
import {
  getTelegramWebApp,
  initTelegramWebApp,
  isRunningInsideTelegram,
  resolveEffectiveTheme,
  syncTelegramChromeColors,
  syncTelegramSafeArea,
  triggerHaptic,
} from './services/telegram';
import {
  AppTab,
  DataSourceHealth,
  EventHistoryItem,
  ExpressHistoryItem,
  ExpressPrediction,
  MatchItem,
  UserSettings,
} from './types/analytics';
import { getCurrentDateInTimezone } from './utils/analyticsLogic';

const SETTINGS_STORAGE_KEY = 'sportiq_settings_v4';

const NAV_ITEMS: Array<{
  id: AppTab;
  label: string;
  ActiveIcon: typeof IoToday;
  InactiveIcon: typeof IoTodayOutline;
}> = [
  { id: 'today', label: 'Сегодня', ActiveIcon: IoToday, InactiveIcon: IoTodayOutline },
  { id: 'matches', label: 'Матчи', ActiveIcon: IoTrophy, InactiveIcon: IoTrophyOutline },
  { id: 'history', label: 'История', ActiveIcon: IoTime, InactiveIcon: IoTimeOutline },
  { id: 'settings', label: 'Настройки', ActiveIcon: IoSettings, InactiveIcon: IoSettingsOutline },
];

function loadSavedSettings(): UserSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!raw) return DEFAULT_USER_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<UserSettings>;
    const merged: UserSettings = {
      ...DEFAULT_USER_SETTINGS,
      ...parsed,
      notifications: {
        ...DEFAULT_USER_SETTINGS.notifications,
        ...(parsed.notifications ?? {}),
      },
    };
    // Публичная сборка работает только в демо-режиме: сервера ещё нет,
    // а адрес API не должен задаваться пользователем.
    if (!import.meta.env.DEV) {
      merged.dataMode = DEFAULT_USER_SETTINGS.dataMode;
      merged.apiBaseUrl = DEFAULT_USER_SETTINGS.apiBaseUrl;
    }
    return merged;
  } catch {
    return DEFAULT_USER_SETTINGS;
  }
}

export default function App() {
  const [settings, setSettings] = useState<UserSettings>(loadSavedSettings);
  const [clockNow, setClockNow] = useState<Date>(() => new Date());
  const [systemPrefersDark, setSystemPrefersDark] = useState<boolean>(() => {
    if (typeof window !== 'undefined' && window.matchMedia) {
      return window.matchMedia('(prefers-color-scheme: dark)').matches;
    }
    return false;
  });

  const currentTodayDate = useMemo(
    () => getCurrentDateInTimezone(settings.timezone, clockNow),
    [settings.timezone, clockNow],
  );
  const prevTodayRef = useRef<string>(currentTodayDate);

  const [activeTab, setActiveTab] = useState<AppTab>('today');
  const [selectedDate, setSelectedDate] = useState<string>(() =>
    getCurrentDateInTimezone(loadSavedSettings().timezone),
  );
  const [selectedExpressId, setSelectedExpressId] = useState<string | null>(null);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null);

  const [expresses, setExpresses] = useState<ExpressPrediction[]>(DEMO_EXPRESSES);
  const [matches, setMatches] = useState<MatchItem[]>(DEMO_MATCHES);
  const [expressHistory, setExpressHistory] =
    useState<ExpressHistoryItem[]>(DEMO_EXPRESS_HISTORY);
  const [eventHistory, setEventHistory] =
    useState<EventHistoryItem[]>(DEMO_EVENT_HISTORY);
  const [dataSources, setDataSources] = useState<DataSourceHealth[]>(
    DEMO_DATA_SOURCES,
  );
  const [apiHealth, setApiHealth] = useState<ApiHealthStatus | null>(null);

  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [apiError, setApiError] = useState<{
    code: ApiErrorCode;
    message: string;
  } | null>(null);
  const [isTelegram, setIsTelegram] = useState<boolean>(false);

  // Автоматическое обновление текущей даты при смене суток или возвращении в приложение
  useEffect(() => {
    const refreshClock = () => setClockNow(new Date());
    const intervalId = window.setInterval(refreshClock, 60_000);
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        refreshClock();
      }
    };
    window.addEventListener('focus', refreshClock);
    document.addEventListener('visibilitychange', handleVisibility);

    return () => {
      window.clearInterval(intervalId);
      window.removeEventListener('focus', refreshClock);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, []);

  useEffect(() => {
    if (prevTodayRef.current !== currentTodayDate) {
      if (selectedDate === prevTodayRef.current) {
        setSelectedDate(currentTodayDate);
      }
      prevTodayRef.current = currentTodayDate;
    }
  }, [currentTodayDate, selectedDate]);

  // Отслеживание системной темы
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (e: MediaQueryListEvent) => setSystemPrefersDark(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const effectiveTheme = useMemo(() => {
    void systemPrefersDark;
    return resolveEffectiveTheme(settings.theme, settings.useTelegramTheme);
  }, [settings.theme, settings.useTelegramTheme, systemPrefersDark]);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', effectiveTheme === 'dark');
    syncTelegramChromeColors(effectiveTheme);
  }, [effectiveTheme]);

  useEffect(() => {
    const insideTg = isRunningInsideTelegram();
    setIsTelegram(insideTg);
    initTelegramWebApp(effectiveTheme);

    const tg = getTelegramWebApp();
    if (!tg?.onEvent) return;

    const handleThemeChanged = () => {
      if (settings.useTelegramTheme || settings.theme === 'system') {
        const nextTheme = resolveEffectiveTheme(
          settings.theme,
          settings.useTelegramTheme,
        );
        document.documentElement.classList.toggle('dark', nextTheme === 'dark');
        syncTelegramChromeColors(nextTheme);
      }
    };

    const handleViewportOrSafeArea = () => {
      syncTelegramSafeArea();
    };

    tg.onEvent('themeChanged', handleThemeChanged);
    tg.onEvent('safeAreaChanged', handleViewportOrSafeArea);
    tg.onEvent('contentSafeAreaChanged', handleViewportOrSafeArea);
    return () => {
      tg.offEvent?.('themeChanged', handleThemeChanged);
      tg.offEvent?.('safeAreaChanged', handleViewportOrSafeArea);
      tg.offEvent?.('contentSafeAreaChanged', handleViewportOrSafeArea);
    };
  }, [effectiveTheme, settings.theme, settings.useTelegramTheme]);

  useEffect(() => {
    const tg = getTelegramWebApp();
    if (!tg?.BackButton || !isTelegram) return;

    const handleBack = () => {
      triggerHaptic('light');
      if (selectedMatchId) {
        setSelectedMatchId(null);
      } else if (selectedExpressId) {
        setSelectedExpressId(null);
      }
    };

    if (selectedMatchId || selectedExpressId) {
      tg.BackButton.onClick(handleBack);
      tg.BackButton.show();
    } else {
      tg.BackButton.hide();
    }

    return () => {
      tg.BackButton.offClick(handleBack);
    };
  }, [selectedMatchId, selectedExpressId, isTelegram]);

  const loadAppData = useCallback(async () => {
    setIsLoading(true);
    setApiError(null);
    try {
      const [
        fetchedExpresses,
        fetchedMatches,
        fetchedExpressHistory,
        fetchedEventHistory,
        fetchedSources,
        health,
      ] = await Promise.all([
        sportiqApi.fetchExpresses(currentTodayDate),
        sportiqApi.fetchMatches(),
        sportiqApi.fetchExpressHistory(),
        sportiqApi.fetchEventHistory(),
        sportiqApi.fetchDataSources(),
        sportiqApi.checkHealth(),
      ]);
      setExpresses(fetchedExpresses);
      setMatches(fetchedMatches);
      setExpressHistory(fetchedExpressHistory);
      setEventHistory(fetchedEventHistory);
      setDataSources(fetchedSources);
      setApiHealth(health);
    } catch (error) {
      if (error instanceof ApiServiceError) {
        setApiError({ code: error.code, message: error.message });
      } else {
        setApiError({
          code: 'server_error',
          message: 'Не удалось загрузить данные.',
        });
      }
    } finally {
      setIsLoading(false);
    }
  }, [currentTodayDate]);

  useEffect(() => {
    sportiqApi.configure({
      baseUrl: settings.apiBaseUrl,
      dataMode: settings.dataMode,
    });
    void loadAppData();
  }, [loadAppData, settings.apiBaseUrl, settings.dataMode]);

  const handleUpdateSettings = (next: UserSettings) => {
    setSettings(next);
    try {
      localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage quota errors
    }
    sportiqApi.configure({
      baseUrl: next.apiBaseUrl,
      dataMode: next.dataMode,
    });
    void sportiqApi.saveSettings(next);
  };

  const handleCheckApiHealth = async () => {
    triggerHaptic('light');
    const health = await sportiqApi.checkHealth();
    setApiHealth(health);
  };

  const handleSelectTab = (tab: AppTab) => {
    triggerHaptic('selection');
    setSelectedMatchId(null);
    setSelectedExpressId(null);
    setActiveTab(tab);
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  };

  const handleSelectExpress = (expressId: string) => {
    triggerHaptic('light');
    setSelectedMatchId(null);
    setSelectedExpressId(expressId);
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  };

  const handleSelectMatch = (matchId: string) => {
    triggerHaptic('light');
    setSelectedMatchId(matchId);
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  };

  const availableMatchIds = useMemo(
    () => new Set(matches.map((m) => m.id)),
    [matches],
  );

  const selectedExpress = useMemo(() => {
    if (!selectedExpressId) return null;
    return expresses.find((e) => e.id === selectedExpressId) ?? null;
  }, [expresses, selectedExpressId]);

  const selectedMatch = useMemo(() => {
    if (!selectedMatchId) return null;
    return matches.find((m) => m.id === selectedMatchId) ?? null;
  }, [matches, selectedMatchId]);

  return (
    <div className="min-h-screen bg-white dark:bg-black text-[#111111] dark:text-[#F5F5F7] safe-top">
      <div className="max-w-5xl mx-auto md:flex md:min-h-screen">
        {/* Боковая навигация для широких экранов (md+) */}
        <aside className="hidden md:flex md:flex-col md:w-56 md:shrink-0 md:sticky md:top-0 md:h-screen border-r border-[#E5E5EA] dark:border-[#2C2C2E] px-3 py-5 bg-white dark:bg-black">
          <div className="px-3 pb-4">
            <span className="text-[18px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
              SPORTIQ
            </span>
          </div>
          <nav aria-label="Разделы приложения" className="space-y-1">
            {NAV_ITEMS.map(({ id, label, ActiveIcon, InactiveIcon }) => {
              const active = !selectedMatch && !selectedExpress && activeTab === id;
              const Icon = active ? ActiveIcon : InactiveIcon;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => handleSelectTab(id)}
                  aria-current={active ? 'page' : undefined}
                  className={`w-full min-h-[44px] px-3 rounded-[10px] text-[15px] font-medium flex items-center gap-3 transition-colors ios-pressable ${
                    active
                      ? 'bg-[#007AFF]/10 dark:bg-[#0A84FF]/16 text-[#007AFF] dark:text-[#0A84FF]'
                      : 'text-[#3A3A3C] dark:text-[#AEAEB2] hover:bg-[#F5F5F7] dark:hover:bg-[#1C1C1E]'
                  }`}
                >
                  <Icon className="w-[19px] h-[19px] shrink-0" aria-hidden="true" />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>
        </aside>

        {/* Основная лента приложения */}
        <main className="flex-1 min-w-0 pb-24 md:pb-8">
          {isLoading ? (
            <LoadingList />
          ) : apiError ? (
            <ErrorState
              code={apiError.code}
              message={apiError.message}
              onRetry={() => void loadAppData()}
              onResetToDemo={
                settings.dataMode === 'fastapi'
                  ? () => handleUpdateSettings({ ...settings, dataMode: 'demo' })
                  : undefined
              }
            />
          ) : selectedMatch ? (
            <MatchDetailPage
              match={selectedMatch}
              settings={settings}
              isTelegram={isTelegram}
              onBack={() => setSelectedMatchId(null)}
            />
          ) : selectedExpress ? (
            <ExpressDetailPage
              express={selectedExpress}
              settings={settings}
              isTelegram={isTelegram}
              onBack={() => setSelectedExpressId(null)}
              onSelectMatch={handleSelectMatch}
            />
          ) : activeTab === 'today' ? (
            <PullToRefresh onRefresh={loadAppData}>
              <TodayPage
                expresses={expresses}
                selectedDate={selectedDate}
                todayDate={currentTodayDate}
                settings={settings}
                onChangeDate={setSelectedDate}
                onSelectExpress={handleSelectExpress}
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void loadAppData()}
              />
            </PullToRefresh>
          ) : activeTab === 'matches' ? (
            <PullToRefresh onRefresh={loadAppData}>
              <MatchesPage
                matches={matches}
                settings={settings}
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void loadAppData()}
              />
            </PullToRefresh>
          ) : activeTab === 'history' ? (
            <PullToRefresh onRefresh={loadAppData}>
              <HistoryPage
                expressHistory={expressHistory}
                eventHistory={eventHistory}
                todayDate={currentTodayDate}
                availableMatchIds={availableMatchIds}
                isDemoMode={settings.dataMode === 'demo'}
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void loadAppData()}
              />
            </PullToRefresh>
          ) : (
            <SettingsPage
              settings={settings}
              dataSources={dataSources}
              apiHealth={apiHealth}
              isTelegram={isTelegram}
              onUpdateSettings={handleUpdateSettings}
              onCheckApiHealth={() => void handleCheckApiHealth()}
            />
          )}
        </main>
      </div>

      {/* Нижняя панель навигации в стиле iOS Tab Bar (Ionicons filled/outline) */}
      <nav
        aria-label="Нижняя навигация"
        className="md:hidden fixed bottom-0 left-0 right-0 z-40 safe-bottom bg-white/94 dark:bg-[#1C1C1E]/94 backdrop-blur-xl border-t border-[#E5E5EA] dark:border-[#2C2C2E]"
      >
        <div className="grid grid-cols-4 h-[54px]">
          {NAV_ITEMS.map(({ id, label, ActiveIcon, InactiveIcon }) => {
            const active = !selectedMatch && !selectedExpress && activeTab === id;
            const Icon = active ? ActiveIcon : InactiveIcon;
            return (
              <button
                key={id}
                type="button"
                onClick={() => handleSelectTab(id)}
                aria-current={active ? 'page' : undefined}
                className={`flex flex-col items-center justify-center gap-0.5 min-h-[44px] transition-colors ios-pressable ${
                  active
                    ? 'text-[#007AFF] dark:text-[#0A84FF]'
                    : 'text-[#8E8E93] hover:text-[#111111] dark:hover:text-[#F5F5F7]'
                }`}
              >
                <Icon className="w-[22px] h-[22px]" aria-hidden="true" />
                <span className="text-[10px] font-medium leading-none">{label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
