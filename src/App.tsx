import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  IoSettings,
  IoSettingsOutline,
  IoTime,
  IoTimeOutline,
  IoLayers,
  IoLayersOutline,
  IoTrophy,
  IoTrophyOutline,
} from 'react-icons/io5';
import { ExpressDetailPage } from './components/ExpressDetailPage';
import { PushPage } from './components/ui/PushPage';
import { HistoryPage } from './components/HistoryPage';
import { MatchDetailPage } from './components/MatchDetailPage';
import { MatchesPage } from './components/MatchesPage';
import { SettingsPage, SettingsSaveState } from './components/SettingsPage';
import { ErrorState, LoadingList } from './components/StateView';
import { TodayPage } from './components/TodayPage';
import { PullToRefresh } from './components/ui/PullToRefresh';
import { DEFAULT_USER_SETTINGS, DEMO_COMPETITIONS } from './data/mockData';
import {
  ApiErrorCode,
  ApiHealthStatus,
  ApiServiceError,
  BUILD_DATA_MODE,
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
  Competition,
  DataSourceHealth,
  EventHistoryItem,
  ExpressHistoryItem,
  ExpressPrediction,
  CustomExpressParams,
  MatchItem,
  UserSettings,
} from './types/analytics';
import { getCurrentGameDay, shiftIsoDate } from './utils/analyticsLogic';
import { cacheSettings, loadStoredSettings } from './utils/settingsStorage';

/** Окно расписания матчей, загружаемое за один раз. */
const MATCHES_DAYS_BACK = 1;
const MATCHES_DAYS_AHEAD = 1; // «Вчера · Сегодня · Завтра» — окно, из которого строятся прогнозы
const HISTORY_DEFAULT_DAYS = 90;
const MAX_MATCH_PAGES = 10;

type LoadError = { code: ApiErrorCode; message: string };

function toLoadError(error: unknown, fallback: string): LoadError {
  if (error instanceof ApiServiceError) {
    return { code: error.code, message: error.message };
  }
  return { code: 'server_error', message: fallback };
}

const NAV_ITEMS: Array<{
  id: AppTab;
  label: string;
  ActiveIcon: typeof IoLayers;
  InactiveIcon: typeof IoLayersOutline;
}> = [
  { id: 'today', label: 'Экспрессы', ActiveIcon: IoLayers, InactiveIcon: IoLayersOutline },
  { id: 'matches', label: 'Матчи', ActiveIcon: IoTrophy, InactiveIcon: IoTrophyOutline },
  { id: 'history', label: 'История', ActiveIcon: IoTime, InactiveIcon: IoTimeOutline },
  { id: 'settings', label: 'Настройки', ActiveIcon: IoSettings, InactiveIcon: IoSettingsOutline },
];

const DEFAULT_SETTINGS: UserSettings = {
  ...DEFAULT_USER_SETTINGS,
  dataMode: BUILD_DATA_MODE,
};

/** В production режим данных задаётся сборкой и не меняется пользователем. */
const ENFORCED_MODE = import.meta.env.DEV
  ? undefined
  : { dataMode: BUILD_DATA_MODE, apiBaseUrl: DEFAULT_USER_SETTINGS.apiBaseUrl };

/** Кнопка «Заменить событие» в сообщении бота: ?replace=<экспресс>&leg=<матч>. Адрес сразу очищается,
 *  чтобы перезагрузка страницы не открывала замену повторно (данные входа Telegram — после #, не трогаются). */
const REPLACE_LINK = (() => {
  if (typeof window === 'undefined') return null;
  const url = new URL(window.location.href);
  const expressId = url.searchParams.get('replace');
  const matchId = url.searchParams.get('leg');
  const date = expressId?.match(/^(?:exp|my)-(\d{4}-\d{2}-\d{2})-\d+$/)?.[1];
  if (!expressId || !matchId || !date) return null;
  url.searchParams.delete('replace');
  url.searchParams.delete('leg');
  window.history.replaceState(window.history.state, '', url);
  return { expressId, matchId, date };
})();

function loadSavedSettings(): UserSettings {
  return loadStoredSettings(DEFAULT_SETTINGS, DEMO_COMPETITIONS, ENFORCED_MODE);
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
    () => getCurrentGameDay(settings.timezone, clockNow),
    [settings.timezone, clockNow],
  );
  const prevTodayRef = useRef<string>(currentTodayDate);

  const [activeTab, setActiveTab] = useState<AppTab>('today');
  const [selectedDate, setSelectedDate] = useState<string>(() =>
    REPLACE_LINK?.date ?? getCurrentGameDay(loadSavedSettings().timezone),
  );
  const [selectedExpressId, setSelectedExpressId] = useState<string | null>(REPLACE_LINK?.expressId ?? null);
  const [replaceMatchId, setReplaceMatchId] = useState<string | null>(REPLACE_LINK?.matchId ?? null);
  const matchCloseRef = useRef<(() => void) | null>(null);
  const expressCloseRef = useRef<(() => void) | null>(null);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null);

  const [expresses, setExpresses] = useState<ExpressPrediction[]>([]);
  const [isLoadingExpresses, setIsLoadingExpresses] = useState<boolean>(false);
  const [expressesError, setExpressesError] = useState<string | null>(null);
  const [matches, setMatches] = useState<MatchItem[]>([]);
  const [catalog, setCatalog] = useState<Competition[]>([]);
  const [expressHistory, setExpressHistory] = useState<ExpressHistoryItem[]>([]);
  const [eventHistory, setEventHistory] = useState<EventHistoryItem[]>([]);
  const [historyTruncated, setHistoryTruncated] = useState<boolean>(false);
  const [historyRange, setHistoryRange] = useState<{ from: string; to: string }>(() => {
    const today = getCurrentGameDay(loadSavedSettings().timezone);
    return { from: shiftIsoDate(today, -HISTORY_DEFAULT_DAYS), to: today };
  });
  const [dataSources, setDataSources] = useState<DataSourceHealth[]>([]);
  const [apiHealth, setApiHealth] = useState<ApiHealthStatus | null>(null);
  const [saveState, setSaveState] = useState<SettingsSaveState>({ kind: 'idle' });
  /** Последние настройки, подтверждённые сервером (для отката при ошибке). */
  const confirmedSettingsRef = useRef<UserSettings>(settings);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [apiError, setApiError] = useState<LoadError | null>(null);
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
      // закрытие с анимацией экрана «вглубь»; без неё (на всякий случай) — сразу
      if (selectedMatchId) {
        if (matchCloseRef.current) matchCloseRef.current();
        else setSelectedMatchId(null);
      } else if (selectedExpressId) {
        if (expressCloseRef.current) expressCloseRef.current();
        else setSelectedExpressId(null);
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

  /** Базовые данные: сессия, настройки с сервера, каталог, расписание, источники. */
  const loadAppData = useCallback(async () => {
    setIsLoading(true);
    setApiError(null);
    try {
      if (sportiqApi.mode === 'fastapi' && !sportiqApi.hasSession()) {
        await sportiqApi.authenticateTelegram(getTelegramWebApp()?.initData ?? '');
        const serverSettings = await sportiqApi.fetchSettings();
        if (serverSettings) {
          // Клиентские поля (режим, адрес API) сервер не хранит — берём локальные
          const merged = { ...confirmedSettingsRef.current, ...serverSettings };
          confirmedSettingsRef.current = merged;
          setSettings(merged);
          cacheSettings(merged);
        }
      }
      const loadMatchWindow = async (): Promise<MatchItem[]> => {
        // Окно расписания постранично; ограничение страниц защищает от бесконечной выдачи
        const all: MatchItem[] = [];
        let cursor: string | null = null;
        for (let page = 0; page < MAX_MATCH_PAGES; page += 1) {
          const res = await sportiqApi.fetchMatches({
            dateFrom: shiftIsoDate(currentTodayDate, -MATCHES_DAYS_BACK),
            dateTo: shiftIsoDate(currentTodayDate, MATCHES_DAYS_AHEAD),
            limit: 200,
            cursor,
          });
          all.push(...res.items);
          cursor = res.nextCursor;
          if (!cursor) break;
        }
        return all;
      };
      const [fetchedCatalog, fetchedMatches, fetchedSources, health] =
        await Promise.all([
          sportiqApi.fetchCatalog(),
          loadMatchWindow(),
          sportiqApi.fetchDataSources(),
          sportiqApi.checkHealth(),
        ]);
      setCatalog(fetchedCatalog);
      setMatches(fetchedMatches);
      setDataSources(fetchedSources);
      setApiHealth(health);
    } catch (error) {
      setApiError(toLoadError(error, 'Не удалось загрузить данные.'));
    } finally {
      setIsLoading(false);
    }
  }, [currentTodayDate]);

  /** Экспрессы загружаются за выбранную дату, а не за «сегодня». */
  const loadExpresses = useCallback(async (date: string) => {
    setIsLoadingExpresses(true);
    setExpressesError(null);
    try {
      setExpresses(await sportiqApi.fetchExpresses(date));
    } catch (error) {
      setExpresses([]);
      setExpressesError(toLoadError(error, 'Не удалось загрузить отчёты.').message);
    } finally {
      setIsLoadingExpresses(false);
    }
  }, []);

  /** Виды спорта для своего экспресса: из настроек и только те, у которых есть предстоящие матчи. */
  const customSports = useMemo(() => {
    const withMatches = new Set(matches.filter((m) => m.status === 'upcoming').map((m) => m.sport));
    return settings.selectedSports.filter((s) => withMatches.has(s));
  }, [matches, settings.selectedSports]);

  /** «Собрать свой экспресс»: после сборки — переход на день экспресса и обновление списка. */
  const handleBuildCustom = useCallback(
    async (params: CustomExpressParams) => {
      await sportiqApi.buildCustomExpress(params);
      if (params.date !== selectedDate) setSelectedDate(params.date);
      else await loadExpresses(params.date);
    },
    [selectedDate, loadExpresses],
  );

  const handleRefreshOdds = useCallback(
    async (date: string) => {
      const res = await sportiqApi.refreshExpressOdds(date);
      await loadExpresses(date);
      return [res.message, ...res.notes].join(' ');
    },
    [loadExpresses],
  );

  const handleDeleteExpress = useCallback(
    async (expressId: string) => {
      await sportiqApi.deleteExpress(expressId);
      await loadExpresses(selectedDate);
    },
    [selectedDate, loadExpresses],
  );

  const handleReplaceLeg = useCallback(
    async (expressId: string, matchId: string, option?: string) => {
      await sportiqApi.replaceExpressLeg(expressId, matchId, option);
      await loadExpresses(selectedDate);
    },
    [selectedDate, loadExpresses],
  );

  /** История — только за выбранный период, без загрузки всего архива. */
  const loadHistory = useCallback(async (from: string, to: string) => {
    try {
      const [exp, ev] = await Promise.all([
        sportiqApi.fetchExpressHistory({ dateFrom: from, dateTo: to }),
        sportiqApi.fetchEventHistory({ dateFrom: from, dateTo: to }),
      ]);
      setExpressHistory(exp.items);
      setEventHistory(ev.items);
      setHistoryTruncated(exp.nextCursor !== null || ev.nextCursor !== null);
    } catch (error) {
      setApiError(toLoadError(error, 'Не удалось загрузить историю.'));
    }
  }, []);

  useEffect(() => {
    sportiqApi.configure({
      baseUrl: settings.apiBaseUrl,
      dataMode: settings.dataMode,
    });
    void loadAppData();
  }, [loadAppData, settings.apiBaseUrl, settings.dataMode]);

  useEffect(() => {
    if (isLoading || apiError) return;
    void loadExpresses(selectedDate);
  }, [loadExpresses, selectedDate, isLoading, apiError]);

  useEffect(() => {
    if (isLoading || apiError) return;
    void loadHistory(historyRange.from, historyRange.to);
  }, [loadHistory, historyRange, isLoading, apiError]);

  const refreshAll = useCallback(async () => {
    await loadAppData();
    await Promise.all([
      loadExpresses(selectedDate),
      loadHistory(historyRange.from, historyRange.to),
    ]);
  }, [loadAppData, loadExpresses, loadHistory, selectedDate, historyRange]);

  /**
   * Настройки применяются сразу, но считаются сохранёнными только после
   * подтверждения сервера. При ошибке — откат к подтверждённым.
   */
  const handleUpdateSettings = (next: UserSettings) => {
    setSettings(next);
    cacheSettings(next);
    sportiqApi.configure({ baseUrl: next.apiBaseUrl, dataMode: next.dataMode });
    if (sportiqApi.mode === 'demo') {
      confirmedSettingsRef.current = next;
      return;
    }
    setSaveState({ kind: 'saving' });
    sportiqApi
      .saveSettings(next)
      .then((serverConfirmed) => {
        const confirmed = { ...next, ...serverConfirmed };
        confirmedSettingsRef.current = confirmed;
        setSettings(confirmed);
        cacheSettings(confirmed);
        setSaveState({ kind: 'saved' });
      })
      .catch((error: unknown) => {
        const reverted = confirmedSettingsRef.current;
        setSettings(reverted);
        cacheSettings(reverted);
        setSaveState({
          kind: 'error',
          message: `Настройки не сохранены: ${toLoadError(error, 'ошибка сервера').message}`,
        });
      });
  };

  const handleCheckApiHealth = async () => {
    triggerHaptic('light');
    const health = await sportiqApi.checkHealth();
    setApiHealth(health);
  };

  const handleSelectTab = (tab: AppTab) => {
    triggerHaptic('selection');
    const overlay = Boolean(selectedMatchId || selectedExpressId);
    setSelectedMatchId(null);
    setSelectedExpressId(null);
    if (tab === activeTab && !overlay) {
      // повторное нажатие на активную вкладку — наверх, как в iOS
      window.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    setActiveTab(tab);
    if (tab !== activeTab) window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  };

  // Экраны «вглубь» открываются поверх списка — список сохраняет прокрутку
  const handleSelectExpress = (expressId: string) => {
    triggerHaptic('light');
    setSelectedMatchId(null);
    setSelectedExpressId(expressId);
  };

  const handleSelectMatch = (matchId: string) => {
    triggerHaptic('light');
    setSelectedMatchId(matchId);
  };

  // Пока открыт экран «вглубь», список под ним не прокручивается (прокрутка — внутри экрана)
  const overlayOpen = Boolean(selectedMatchId || selectedExpressId);
  useEffect(() => {
    if (!overlayOpen) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prev;
    };
  }, [overlayOpen]);

  const availableMatchIds = useMemo(
    () => new Set(matches.map((m) => m.id)),
    [matches],
  );

  const selectedExpress = useMemo(() => {
    if (!selectedExpressId) return null;
    return expresses.find((e) => e.id === selectedExpressId) ?? null;
  }, [expresses, selectedExpressId]);

  /** Кнопка «Обновить» в карточке: сервер обновляет матч у источника и возвращает свежую карточку. */
  const handleRefreshMatch = useCallback(async (matchId: string, auto: boolean) => {
    const res = await sportiqApi.refreshMatch(matchId, auto);
    setMatches((prev) => prev.map((m) => (m.id === res.match.id ? res.match : m)));
    return res;
  }, []);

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
              const active = activeTab === id;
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

        {/* Основная лента приложения (под экранами «вглубь» остаётся на месте) */}
        <main
          key={activeTab}
          className="flex-1 min-w-0 pb-24 md:pb-8 tab-enter"
          aria-hidden={selectedMatch || selectedExpress ? true : undefined}
        >
          {isLoading ? (
            <LoadingList />
          ) : apiError ? (
            <ErrorState
              code={apiError.code}
              message={apiError.message}
              onRetry={() => void refreshAll()}
              onResetToDemo={
                import.meta.env.DEV && settings.dataMode === 'fastapi'
                  ? () => handleUpdateSettings({ ...settings, dataMode: 'demo' })
                  : undefined
              }
            />
          ) : activeTab === 'today' ? (
            <PullToRefresh onRefresh={refreshAll}>
              <TodayPage
                expresses={expresses}
                selectedDate={selectedDate}
                todayDate={currentTodayDate}
                settings={settings}
                onChangeDate={setSelectedDate}
                isLoadingExpresses={isLoadingExpresses}
                expressesError={expressesError}
                onSelectExpress={handleSelectExpress}
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void refreshAll()}
                onBuildCustom={settings.dataMode === 'demo' ? undefined : handleBuildCustom}
                customSports={customSports}
                onDeleteExpress={handleDeleteExpress}
                onReplaceLeg={settings.dataMode === 'demo' ? undefined : handleReplaceLeg}
                onRefreshOdds={settings.dataMode === 'demo' ? undefined : handleRefreshOdds}
              />
            </PullToRefresh>
          ) : activeTab === 'matches' ? (
            <PullToRefresh onRefresh={refreshAll}>
              <MatchesPage
                matches={matches}
                settings={settings}
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void refreshAll()}
                todayDate={currentTodayDate}
              />
            </PullToRefresh>
          ) : activeTab === 'history' ? (
            <PullToRefresh onRefresh={refreshAll}>
              <HistoryPage
                expressHistory={expressHistory}
                eventHistory={eventHistory}
                todayDate={currentTodayDate}
                availableMatchIds={availableMatchIds}
                isDemoMode={settings.dataMode === 'demo'}
                isTruncated={historyTruncated}
                onRangeChange={(from, to) =>
                  setHistoryRange((prev) =>
                    prev.from === from && prev.to === to ? prev : { from, to },
                  )
                }
                onSelectMatch={handleSelectMatch}
                onRefresh={() => void refreshAll()}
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
              catalog={catalog}
              saveState={saveState}
            />
          )}
        </main>
      </div>

      {/* Экраны «вглубь»: экспресс, поверх него — матч */}
      {selectedExpress && (
        <PushPage onClosed={() => setSelectedExpressId(null)} closeRef={expressCloseRef} depth={0} label="Экспресс">
          {(close) => (
            <ExpressDetailPage
              express={selectedExpress}
              settings={settings}
              isTelegram={isTelegram}
              onBack={close}
              onSelectMatch={handleSelectMatch}
              onReplaceLeg={settings.dataMode === 'demo' ? undefined : handleReplaceLeg}
              replaceMatchId={replaceMatchId}
              onReplaceOpened={() => setReplaceMatchId(null)}
            />
          )}
        </PushPage>
      )}
      {selectedMatch && (
        <PushPage
          key={selectedMatch.id}
          onClosed={() => setSelectedMatchId(null)}
          closeRef={matchCloseRef}
          depth={1}
          label="Матч"
        >
          {(close) => (
            <MatchDetailPage
              match={selectedMatch}
              settings={settings}
              isTelegram={isTelegram}
              onBack={close}
              onRefreshMatch={handleRefreshMatch}
            />
          )}
        </PushPage>
      )}

      {/* Нижняя панель навигации в стиле iOS Tab Bar (Ionicons filled/outline) */}
      <nav
        aria-label="Нижняя навигация"
        className="md:hidden fixed bottom-0 left-0 right-0 z-40 safe-bottom bg-white/94 dark:bg-[#1C1C1E]/94 backdrop-blur-xl border-t border-[#E5E5EA] dark:border-[#2C2C2E]"
      >
        <div className="grid grid-cols-4 h-[54px]">
          {NAV_ITEMS.map(({ id, label, ActiveIcon, InactiveIcon }) => {
            const active = activeTab === id;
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
