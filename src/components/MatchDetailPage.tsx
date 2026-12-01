import { useCallback, useEffect, useRef, useState } from 'react';
import {
  IoChevronBack,
  IoGlobeOutline,
  IoRefresh,
  IoLogoYoutube,
  IoOpenOutline,
} from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { PrecheckDetails } from './PrecheckBlock';
import { OddsTableView, useOddsTable } from './OddsTable';
import {
  FootballDetailsNotice,
  FootballIncidents,
  FootballLimitations,
  FootballMetrics,
  FootballOddsOpenLatest,
  FootballPitch,
  FootballPlayerStats,
  FootballTeamStats,
  useFootballDetails,
} from './FootballDetails';
import { getTelegramWebApp, triggerHaptic } from '../services/telegram';
import {
  ExternalSourceCategory,
  FactorDetail,
  MatchItem,
  MatchRefreshResponse,
  UserSettings,
} from '../types/analytics';
import {
  EXTERNAL_SOURCE_CATEGORY_LABELS,
  formatCalculatedProbability,
  formatDateTimeInTimezone,
  formatDisplayDate,
  formatTimeInTimezone,
  GENDER_LABELS,
  groupExternalOpinionsByCategory,
  MATCH_STATUS_LABELS,
  OUTCOME_TYPE_LABELS,
  SPORT_LABELS,
} from '../utils/analyticsLogic';
import {
  CountryFlag,
  LeagueLogo,
  OddsValue,
  PlayerAvatar,
  PredictionStatusLabel,
  TeamLogo,
} from './ui/SportPrimitives';

interface MatchDetailPageProps {
  match: MatchItem;
  settings: UserSettings;
  isTelegram: boolean;
  onBack: () => void;
  /** Обновить данные матча у источника (кнопка «Обновить»); auto — при открытии карточки. */
  onRefreshMatch?: (matchId: string, auto: boolean) => Promise<MatchRefreshResponse>;
}

type MatchTabId = 'overview' | 'stats' | 'analytics' | 'odds' | 'sources';

const MATCH_TABS: Array<{ id: MatchTabId; label: string }> = [
  { id: 'overview', label: 'Обзор' },
  { id: 'stats', label: 'Статистика' },
  { id: 'analytics', label: 'Аналитика' },
  { id: 'odds', label: 'Коэффициенты' },
  { id: 'sources', label: 'Источники' },
];

function SectionBlock({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-2 pb-6 border-b border-[#E5E5EA] dark:border-[#2C2C2E] last:border-b-0 last:pb-0">
      <div className="px-1 flex items-baseline justify-between gap-2">
        <h2 className="text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
          {title}
        </h2>
        {subtitle && (
          <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
            {subtitle}
          </span>
        )}
      </div>
      <div className="px-1">{children}</div>
    </section>
  );
}

function NoDataMessage({ text = 'Данные недоступны.' }: { text?: string }) {
  return (
    <p className="text-[13.5px] text-[#6E6E73] dark:text-[#8E8E93]">{text}</p>
  );
}

function FactorRow({
  title,
  detail,
}: {
  title: string;
  detail?: FactorDetail;
}) {
  return (
    <div className="py-3 first:pt-0 last:pb-0 space-y-1">
      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
        {title}
      </p>
      {detail ? (
        <>
          <p className="text-[13.5px] text-[#111111] dark:text-[#E5E5EA]">
            {detail.summary}
          </p>
          <p className="text-[13px] text-[#6E6E73] dark:text-[#AEAEB2] leading-snug">
            {detail.explanation}
          </p>
          <p className="text-[11.5px] text-[#8E8E93]">
            Источник: {detail.source}
          </p>
        </>
      ) : (
        <NoDataMessage />
      )}
    </div>
  );
}

const LEADER_CATEGORY_RU: Record<string, string> = {
  Goals: 'Голы',
  Assists: 'Голевые передачи',
  'Yellow cards': 'Жёлтые карточки',
  'Red cards': 'Красные карточки',
  'Points per game': 'Очки за игру',
  'Rebounds per game': 'Подборы за игру',
  'Assists per game': 'Передачи за игру',
  Points: 'Очки',
};

export function MatchDetailPage({
  match,
  settings,
  isTelegram,
  onBack,
  onRefreshMatch,
}: MatchDetailPageProps) {
  const hasRecheck = Boolean(match.reports.recheck);
  const hasPrelim = Boolean(match.reports.preliminary);

  const [activeTab, setActiveTab] = useState<MatchTabId>('overview');
  const [reloadKey, setReloadKey] = useState(0);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  const football = useFootballDetails(match, reloadKey);
  const oddsTable = useOddsTable(match, activeTab === 'odds', reloadKey);
  const canRefresh = Boolean(onRefreshMatch) && settings.dataMode !== 'demo';

  const runRefresh = useCallback(
    async (auto: boolean) => {
      if (!onRefreshMatch) return;
      setRefreshBusy(true);
      if (!auto) setRefreshNote('Обновляю данные у источника…');
      try {
        const res = await onRefreshMatch(match.id, auto);
        if (res.refresh.refreshed) setReloadKey((k) => k + 1);
        // При открытии карточки молчим, если обновлять было нечего
        setRefreshNote(auto && !res.refresh.refreshed ? null : res.refresh.reason);
      } catch (error) {
        if (!auto) setRefreshNote(error instanceof Error ? error.message : 'Не удалось обновить.');
      } finally {
        setRefreshBusy(false);
      }
    },
    [match.id, onRefreshMatch],
  );

  // Предстоящий или идущий матч при открытии подтягивает свежие данные (сервер решает, нужно ли)
  const autoRefreshedFor = useRef<string | null>(null);
  useEffect(() => {
    if (!canRefresh || autoRefreshedFor.current === match.id) return;
    autoRefreshedFor.current = match.id;
    if (match.status === 'upcoming' || match.status === 'live') void runRefresh(true);
  }, [canRefresh, match.id, match.status, runRefresh]);
  const [reportVersion, setReportVersion] = useState<'preliminary' | 'recheck'>(
    hasRecheck ? 'recheck' : 'preliminary',
  );

  const selectedReport =
    reportVersion === 'recheck'
      ? match.reports.recheck
      : match.reports.preliminary;

  const { prediction } = match;
  const isTennis = match.sport === 'tennis';

  const hasDraws = match.standings.some((r) => r.draws !== null && r.draws !== undefined);
  const hasGoals = match.standings.some((r) => r.goalsFor !== null && r.goalsFor !== undefined);

  // Травмы: отдельный список от поставщика, если есть; иначе — отметки в составе
  const injuredOrQuestionableA =
    match.injuries?.sideA ??
    match.lineups.sideAPlayers.filter((p) => p.status === 'out' || p.status === 'questionable');
  const injuredOrQuestionableB =
    match.injuries?.sideB ??
    match.lineups.sideBPlayers.filter((p) => p.status === 'out' || p.status === 'questionable');

  const groupedOpinions = groupExternalOpinionsByCategory(
    match.externalOpinions.sources,
  );
  const opinionCategoryOrder: ExternalSourceCategory[] = [
    'ru_sites',
    'foreign_sites',
    'youtube',
  ];

  return (
    <div className="page-enter pb-4 space-y-3">
      {/* Верхняя навигация в стиле FotMob */}
      <div className="px-4 pt-3 flex items-center justify-between gap-2">
        {!isTelegram ? (
          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              onBack();
            }}
            className="-ml-1.5 min-h-[38px] px-1.5 inline-flex items-center gap-1 text-[15px] font-medium text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
          >
            <IoChevronBack className="w-5 h-5" aria-hidden="true" />
            <span>Назад</span>
          </button>
        ) : (
          <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            {settings.dataMode === 'demo' ? DEMO_DATA_BADGE : match.tournament}
          </span>
        )}
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums truncate">
            {match.round}
          </span>
          {canRefresh && (
            <button
              type="button"
              disabled={refreshBusy}
              onClick={() => {
                triggerHaptic('light');
                void runRefresh(false);
              }}
              aria-label="Обновить данные матча у источника"
              className="min-h-[38px] px-1 inline-flex items-center gap-1 text-[13px] font-medium text-[#007AFF] dark:text-[#0A84FF] ios-pressable disabled:opacity-50 shrink-0"
            >
              <IoRefresh className={`w-[17px] h-[17px] ${refreshBusy ? 'animate-spin' : ''}`} aria-hidden="true" />
              <span>{refreshBusy ? 'Обновляю' : 'Обновить'}</span>
            </button>
          )}
        </div>
      </div>
      {refreshNote && (
        <p className="px-4 -mt-1 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]" role="status" aria-live="polite">
          {refreshNote}
        </p>
      )}

      {/* Симметричная шапка матча (FotMob / Sofascore) */}
      <div className="px-4">
        <section className="py-4 space-y-3 border-b border-[#E5E5EA] dark:border-[#2C2C2E]">
          {/* Лига и страна */}
          <div className="flex items-center justify-center gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            <LeagueLogo
              logoUrl={match.leagueLogoUrl}
              sport={match.sport}
              name={match.tournament}
              size="xs"
            />
            <CountryFlag country={match.country} code={match.countryCode} />
            <span className="truncate font-medium">
              {SPORT_LABELS[match.sport]} ({GENDER_LABELS[match.gender]}) · {match.tournament}
            </span>
          </div>

          {/* Участники и время/счёт */}
          <div className="grid grid-cols-[1fr_auto_1fr] items-start gap-2.5 pt-1">
            <div className="flex flex-col items-center text-center gap-2 min-w-0">
              {isTennis ? (
                <PlayerAvatar
                  name={match.participantA}
                  photoUrl={match.participantAPhotoUrl}
                  country={match.participantACountry}
                  countryCode={match.participantACountryCode}
                  size="xl"
                  showFlagBadge
                />
              ) : (
                <TeamLogo
                  name={match.participantA}
                  logoUrl={match.participantALogoUrl}
                  size="xl"
                />
              )}
              <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                {match.participantA}
              </span>
            </div>

            <div className="min-w-[82px] flex flex-col items-center justify-center text-center pt-1.5 tabular-nums">
              {match.score ? (
                <span className="text-[24px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7] leading-none">
                  {match.score}
                </span>
              ) : (
                <span className="text-[22px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7] leading-none">
                  {formatTimeInTimezone(match.startTimeIso, settings.timezone)}
                </span>
              )}
              <span className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] mt-1">
                {formatDisplayDate(match.date)}
              </span>
              <span className="text-[11.5px] font-medium text-[#6E6E73] dark:text-[#8E8E93] mt-0.5">
                {MATCH_STATUS_LABELS[match.status]}
              </span>
            </div>

            <div className="flex flex-col items-center text-center gap-2 min-w-0">
              {isTennis ? (
                <PlayerAvatar
                  name={match.participantB}
                  photoUrl={match.participantBPhotoUrl}
                  country={match.participantBCountry}
                  countryCode={match.participantBCountryCode}
                  size="xl"
                  showFlagBadge
                />
              ) : (
                <TeamLogo
                  name={match.participantB}
                  logoUrl={match.participantBLogoUrl}
                  size="xl"
                />
              )}
              <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                {match.participantB}
              </span>
            </div>
          </div>

          <p className="text-center text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            {match.venue}, {match.city}
          </p>
        </section>
      </div>

      {/* Компактный переключатель вкладок под шапкой */}
      <div className="border-b border-[#E5E5EA] dark:border-[#2C2C2E] bg-white dark:bg-black sticky top-0 z-20">
        <div
          role="tablist"
          aria-label="Разделы матча"
          className="px-3.5 sm:px-4 flex items-center justify-between gap-1.5 overflow-x-auto no-scrollbar"
        >
          {MATCH_TABS.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  triggerHaptic('selection');
                  setActiveTab(tab.id);
                }}
                className={`relative py-2.5 px-0.5 text-[12px] min-[390px]:text-[12.5px] sm:text-[14px] font-medium whitespace-nowrap shrink-0 transition-colors ${
                  active
                    ? 'text-[#007AFF] dark:text-[#0A84FF] font-semibold'
                    : 'text-[#6E6E73] dark:text-[#8E8E93]'
                }`}
              >
                {tab.label}
                {active && (
                  <span
                    className="absolute bottom-0 left-0 right-0 h-[2px] rounded-full bg-[#007AFF] dark:bg-[#0A84FF]"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Содержимое активной вкладки */}
      <div className="px-4 space-y-4">
        {activeTab === 'overview' && (
          <>
            {/* Итоговый прогноз */}
            <section
              aria-label="Результат анализа"
              className="space-y-3 pb-6 border-b border-[#E5E5EA] dark:border-[#2C2C2E]"
            >
              <div className="space-y-3 px-1">
                <div className="flex items-center justify-between gap-2">
                  <PredictionStatusLabel status={prediction.status} isChanged={prediction.isChanged} />
                  <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                    {formatDateTimeInTimezone(prediction.generatedAt, settings.timezone)}
                  </span>
                </div>

                <div className="flex items-baseline justify-between gap-3">
                  <p className="text-[17px] font-bold text-[#111111] dark:text-[#F5F5F7]">
                    {prediction.outcomeText}
                  </p>
                  <OddsValue odds={prediction.odds} size="lg" />
                </div>

                {match.analyticsAvailable && (
                  <div className="text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                    {OUTCOME_TYPE_LABELS[prediction.outcomeType]} · {prediction.gamePeriod}
                    {prediction.recheckScheduledAt
                      ? ` · Следующая проверка в ${formatTimeInTimezone(
                          prediction.recheckScheduledAt,
                          settings.timezone,
                        )}`
                      : ''}
                  </div>
                )}

                <p className="text-[14px] text-[#111111] dark:text-[#E5E5EA] leading-relaxed">
                  {prediction.reasoning}
                </p>

                <p className="text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                  Ограничения: {prediction.limitations}
                </p>

                {prediction.precheck && (
                  <div className="space-y-1.5 pt-2 border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                    <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                      Новости, составы, отдых и погода
                    </p>
                    <PrecheckDetails
                      precheck={prediction.precheck}
                      teams={{ home: match.participantA, away: match.participantB }}
                    />
                  </div>
                )}

                {prediction.previousVersion && (
                  <div className="space-y-1 text-[13px] pt-2 border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                    <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                      Предыдущий прогноз
                    </p>
                    <p className="text-[#3A3A3C] dark:text-[#D1D1D6]">
                      {prediction.previousVersion.outcomeText} (
                      {OUTCOME_TYPE_LABELS[prediction.previousVersion.outcomeType]} ·{' '}
                      {prediction.previousVersion.gamePeriod}) · кэф{' '}
                      {prediction.previousVersion.odds !== null
                        ? prediction.previousVersion.odds.toFixed(2)
                        : '—'}
                    </p>
                    {prediction.changeReason && (
                      <p className="text-[#6E6E73] dark:text-[#8E8E93]">
                        Причина: {prediction.changeReason}
                      </p>
                    )}
                  </div>
                )}
              </div>

              <div className="pt-3 px-1 flex items-center justify-between gap-2 text-[13px]">
                <span className="text-[#6E6E73] dark:text-[#8E8E93]">
                  Расчётная вероятность (backend)
                </span>
                <span className="font-medium tabular-nums text-[#111111] dark:text-[#F5F5F7]">
                  {formatCalculatedProbability(prediction.calculatedProbabilityPct)}
                </span>
              </div>
            </section>

            {/* Переключение предварительного и повторного отчёта */}
            <section className="space-y-3 pb-6 border-b border-[#E5E5EA] dark:border-[#2C2C2E] px-1">
              <div
                className="grid grid-cols-2 gap-2"
                role="tablist"
                aria-label="Версия отчёта"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={reportVersion === 'preliminary'}
                  onClick={() => {
                    triggerHaptic('selection');
                    setReportVersion('preliminary');
                  }}
                  className={`min-h-[38px] px-3 py-1 rounded-[10px] text-[13px] leading-tight transition-colors border ${
                    reportVersion === 'preliminary'
                      ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white border-transparent font-semibold'
                      : 'border-[#E5E5EA] dark:border-[#2C2C2E] text-[#6E6E73] dark:text-[#8E8E93] font-medium'
                  }`}
                >
                  Предварительный
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={reportVersion === 'recheck'}
                  onClick={() => {
                    triggerHaptic('selection');
                    setReportVersion('recheck');
                  }}
                  className={`min-h-[38px] px-3 py-1 rounded-[10px] text-[13px] leading-tight transition-colors border ${
                    reportVersion === 'recheck'
                      ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white border-transparent font-semibold'
                      : 'border-[#E5E5EA] dark:border-[#2C2C2E] text-[#6E6E73] dark:text-[#8E8E93] font-medium'
                  }`}
                >
                  Повторный отчёт
                </button>
              </div>

              {selectedReport ? (
                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                    <span>{selectedReport.windowLabel}</span>
                    <span className="tabular-nums shrink-0">
                      {formatDateTimeInTimezone(selectedReport.generatedAt, settings.timezone)}
                    </span>
                  </div>

                  <p className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                    {selectedReport.verdict}
                  </p>

                  <p className="text-[13.5px] text-[#3A3A3C] dark:text-[#AEAEB2] leading-relaxed">
                    {selectedReport.summary}
                  </p>

                  {(selectedReport.previousVersionNote ||
                    (selectedReport.changesSincePreliminary &&
                      selectedReport.changesSincePreliminary.length > 0)) && (
                    <div className="p-3 rounded-[10px] bg-[#F5F5F7] dark:bg-[#2C2C2E] space-y-1.5 text-[13px]">
                      <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        Сравнение с предварительным отчётом
                      </p>
                      {selectedReport.previousVersionNote && (
                        <p className="text-[#6E6E73] dark:text-[#8E8E93]">
                          {selectedReport.previousVersionNote}
                        </p>
                      )}
                      {selectedReport.changesSincePreliminary && (
                        <ul className="space-y-1 text-[#3A3A3C] dark:text-[#D1D1D6]">
                          {selectedReport.changesSincePreliminary.map((change, idx) => (
                            <li key={idx}>— {change}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  {selectedReport.factors.length > 0 && (
                    <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                      {selectedReport.factors.map((factor, idx) => (
                        <div key={idx} className="py-2.5 space-y-0.5">
                          <p className="text-[13.5px] font-medium text-[#111111] dark:text-[#F5F5F7]">
                            {factor.title}
                          </p>
                          <p className="text-[13px] text-[#3A3A3C] dark:text-[#AEAEB2]">
                            {factor.explanation}
                          </p>
                          <p className="text-[11.5px] text-[#8E8E93]">
                            Источник: {factor.source}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}

                  {selectedReport.risks.length > 0 && (
                    <div className="pt-1 space-y-1 border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                      <p className="text-[12.5px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
                        Риски
                      </p>
                      {selectedReport.risks.map((r, idx) => (
                        <p key={idx} className="text-[13px] text-[#6E6E73] dark:text-[#AEAEB2]">
                          — {r}
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <NoDataMessage
                  text={
                    reportVersion === 'recheck'
                      ? hasPrelim
                        ? 'Повторный отчёт (за 30 минут до начала матча) ещё не сформирован.'
                        : 'Данные недоступны.'
                      : 'Предварительный отчёт ещё не сформирован.'
                  }
                />
              )}
            </section>

            {/* История изменений */}
            <SectionBlock title="История изменений">
              {prediction.changeHistory.length === 0 ? (
                <NoDataMessage text="Изменений прогноза не зафиксировано." />
              ) : (
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  {prediction.changeHistory.map((item) => (
                    <div key={item.id} className="py-2.5 first:pt-0 last:pb-0 space-y-1 text-[13px]">
                      <div className="flex items-baseline justify-between gap-2">
                        <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                          {item.title}
                        </p>
                        <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums shrink-0">
                          {formatDateTimeInTimezone(item.changedAt, settings.timezone)}
                        </span>
                      </div>
                      <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">{item.reason}</p>
                      {(item.previousValue || item.newValue) && (
                        <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                          {item.previousValue ? `${item.previousValue} → ` : ''}
                          {item.newValue}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>
          </>
        )}

        {activeTab === 'stats' && (
          <>
            <FootballDetailsNotice loading={football.loading} error={football.error} />
            {football.details && (
              <>
                <FootballTeamStats details={football.details} />
                {match.sport === 'football' && <FootballPitch details={football.details} />}
                <FootballIncidents details={football.details} />
                <FootballPlayerStats details={football.details} />
                {match.sport === 'football' && <FootballMetrics details={football.details} />}
                <FootballLimitations details={football.details} />
              </>
            )}
            {/* Составы и травмы */}
            <SectionBlock
              title="Составы"
              subtitle={match.lineups.confirmed ? 'Подтверждены' : 'Предварительная заявка'}
            >
              {match.lineups.sideAPlayers.length === 0 &&
              match.lineups.sideBPlayers.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="space-y-4">
                  <div className="flex items-center justify-between text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                    <span>
                      {match.lineups.confirmed
                        ? `Подтверждены ${match.lineups.confirmedAt ? formatTimeInTimezone(match.lineups.confirmedAt, settings.timezone) : ''}`
                        : 'Предварительная заявка'}
                    </span>
                    {match.lineups.formationOrFormat && (
                      <span>{match.lineups.formationOrFormat}</span>
                    )}
                  </div>
                  {[
                    { name: match.lineups.sideAName, list: match.lineups.sideAPlayers },
                    { name: match.lineups.sideBName, list: match.lineups.sideBPlayers },
                  ].map((side) => (
                    <div key={side.name} className="space-y-1.5">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {side.name}
                      </p>
                      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                        {side.list.map((p, idx) => (
                          <div
                            key={idx}
                            className="py-2 flex items-start justify-between gap-2 text-[13px]"
                          >
                            <div className="min-w-0">
                              <span className="text-[#111111] dark:text-[#F5F5F7] font-medium">
                                {p.name}
                              </span>
                              <span className="text-[#6E6E73] dark:text-[#8E8E93]">
                                {' '}
                                · {p.role}
                                {p.reason ? ` (${p.reason})` : ''}
                              </span>
                            </div>
                            <span
                              className={`shrink-0 text-[12px] font-medium ${
                                p.status === 'out'
                                  ? 'text-[#D93025] dark:text-[#FF453A]'
                                  : p.status === 'questionable'
                                    ? 'text-[#B25000] dark:text-[#FF9F0A]'
                                    : 'text-[#6E6E73] dark:text-[#8E8E93]'
                              }`}
                            >
                              {p.status === 'starting'
                                ? 'В заявке'
                                : p.status === 'questionable'
                                  ? 'Под вопросом'
                                  : 'Отсутствует'}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                  {match.lineups.source && (
                    <p className="text-[11.5px] text-[#8E8E93]">
                      Источник: {match.lineups.source}
                    </p>
                  )}
                </div>
              )}
            </SectionBlock>

            {/* Травмы и отсутствующие */}
            <SectionBlock title="Травмы и отсутствующие" subtitle={match.injuries?.source}>
              {!match.injuries &&
              match.lineups.sideAPlayers.length === 0 &&
              match.lineups.sideBPlayers.length === 0 ? (
                <NoDataMessage />
              ) : injuredOrQuestionableA.length === 0 &&
                injuredOrQuestionableB.length === 0 ? (
                <p className="text-[13.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                  {match.injuries
                    ? 'Источник не сообщает о травмированных и отсутствующих.'
                    : 'Травмированных и отсутствующих игроков в заявке не отмечено.'}
                </p>
              ) : (
                <div className="space-y-3">
                  {[
                    { name: match.lineups.sideAName, list: injuredOrQuestionableA },
                    { name: match.lineups.sideBName, list: injuredOrQuestionableB },
                  ]
                    .filter((side) => side.list.length > 0)
                    .map((side) => (
                      <div key={side.name} className="space-y-1">
                        <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                          {side.name}
                        </p>
                        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                          {side.list.map((p, idx) => (
                            <div
                              key={idx}
                              className="py-1.5 flex items-start justify-between gap-2 text-[13px]"
                            >
                              <div>
                                <span className="font-medium text-[#111111] dark:text-[#F5F5F7]">
                                  {p.name}
                                </span>
                                <span className="text-[#6E6E73] dark:text-[#8E8E93]">
                                  {' '}
                                  · {p.role}
                                  {p.reason ? ` — ${p.reason}` : ''}
                                </span>
                              </div>
                              <span
                                className={`shrink-0 text-[12px] font-medium ${
                                  p.status === 'out'
                                    ? 'text-[#D93025] dark:text-[#FF453A]'
                                    : 'text-[#B25000] dark:text-[#FF9F0A]'
                                }`}
                              >
                                {p.status === 'out' ? 'Отсутствует' : 'Под вопросом'}
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    ))}
                </div>
              )}
            </SectionBlock>

            {/* Последние матчи */}
            <SectionBlock title="Последние матчи" subtitle={match.recentSource}>
              {match.recentA.length === 0 && match.recentB.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="space-y-4">
                  {[
                    { name: match.participantA, list: match.recentA },
                    { name: match.participantB, list: match.recentB },
                  ].map((side) => (
                    <div key={side.name} className="space-y-1.5">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {side.name}
                      </p>
                      {side.list.length === 0 ? (
                        <NoDataMessage />
                      ) : (
                        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                          {side.list.slice(0, 5).map((item, idx) => (
                            <div
                              key={idx}
                              className="py-2 flex items-center justify-between gap-2 text-[13px]"
                            >
                              <div className="min-w-0">
                                <span className="text-[#111111] dark:text-[#F5F5F7] truncate block">
                                  {item.opponent}
                                </span>
                                <span className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                                  {formatDisplayDate(item.date)} · {item.tournament}
                                  {item.source === 'google' ? ' · Google Sports' : ''}
                                </span>
                              </div>
                              <div className="flex items-center gap-2 shrink-0 tabular-nums">
                                <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                                  {item.score}
                                </span>
                                <span
                                  className={`w-5 h-5 rounded-[5px] text-[11px] font-bold inline-flex items-center justify-center ${
                                    item.outcome === 'W'
                                      ? 'bg-[#1E8E3E]/12 text-[#1E8E3E] dark:text-[#30D158]'
                                      : item.outcome === 'D'
                                        ? 'bg-[#8E8E93]/15 text-[#6E6E73] dark:text-[#AEAEB2]'
                                        : 'bg-[#D93025]/12 text-[#D93025] dark:text-[#FF453A]'
                                  }`}
                                >
                                  {item.outcome === 'W' ? 'В' : item.outcome === 'D' ? 'Н' : 'П'}
                                </span>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>

            {/* Личные встречи */}
            <SectionBlock title="Личные встречи" subtitle={match.headToHeadSource}>
              {match.headToHead.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  {match.headToHead.map((item, idx) => (
                    <div
                      key={idx}
                      className="py-2 first:pt-0 last:pb-0 flex items-center justify-between gap-2 text-[13px]"
                    >
                      <div className="min-w-0">
                        <p className="text-[#111111] dark:text-[#F5F5F7] truncate">
                          {item.homeTeam} — {item.awayTeam}
                        </p>
                        <p className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                          {formatDisplayDate(item.date)} · {item.tournament}
                        </p>
                      </div>
                      <span className="tabular-nums font-semibold text-[#111111] dark:text-[#F5F5F7] shrink-0">
                        {item.score}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>

            {/* Турнирное положение */}
            <SectionBlock title="Турнирная таблица" subtitle={match.standingsSource}>
              {match.standings.length === 0 ? (
                <NoDataMessage text={match.standingsSource} />
              ) : (
                <div className="overflow-x-auto space-y-1.5">
                  <table className="w-full text-[13px] text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[#E5E5EA] dark:border-[#2C2C2E] text-[#6E6E73] dark:text-[#8E8E93]">
                        <th className="py-1.5 pr-2 font-medium">#</th>
                        <th className="py-1.5 pr-2 font-medium">Участник</th>
                        <th className="py-1.5 px-1.5 text-right font-medium">И</th>
                        <th className="py-1.5 px-1.5 text-right font-medium">В</th>
                        {hasDraws && <th className="py-1.5 px-1.5 text-right font-medium">Н</th>}
                        <th className="py-1.5 px-1.5 text-right font-medium">П</th>
                        {hasGoals && (
                          <th className="py-1.5 px-1.5 text-right font-medium">
                            {match.sport === 'football' ? 'Мячи' : 'Счёт'}
                          </th>
                        )}
                        <th className="py-1.5 pl-1.5 text-right font-medium">О</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                      {match.standings.map((row, idx) => [
                        row.group && row.group !== match.standings[idx - 1]?.group ? (
                          <tr key={'g-' + row.group}>
                            <td colSpan={8} className="pt-3 pb-1 text-[12px] font-medium text-[#6E6E73] dark:text-[#8E8E93]">
                              {row.group}
                            </td>
                          </tr>
                        ) : null,
                        <tr
                          key={(row.group ?? '') + row.position + row.participant}
                          className={
                            row.isHighlighted
                              ? 'font-semibold text-[#007AFF] dark:text-[#0A84FF]'
                              : 'text-[#111111] dark:text-[#F5F5F7]'
                          }
                        >
                          <td className="py-2 pr-2 tabular-nums">{row.position}</td>
                          <td className="py-2 pr-2 whitespace-nowrap">
                            <span className="inline-flex items-center gap-1.5">
                              {row.logoUrl && (
                                <img src={row.logoUrl} alt="" className="w-4 h-4 object-contain" loading="lazy" />
                              )}
                              {row.participant}
                            </span>
                          </td>
                          <td className="py-2 px-1.5 text-right tabular-nums">{row.played}</td>
                          <td className="py-2 px-1.5 text-right tabular-nums">{row.wins}</td>
                          {hasDraws && <td className="py-2 px-1.5 text-right tabular-nums">{row.draws ?? '—'}</td>}
                          <td className="py-2 px-1.5 text-right tabular-nums">
                            {row.losses}
                            {row.overtimeLosses ? '+' + row.overtimeLosses : ''}
                          </td>
                          {hasGoals && (
                            <td className="py-2 px-1.5 text-right tabular-nums whitespace-nowrap">
                              {row.goalsFor ?? '—'}:{row.goalsAgainst ?? '—'}
                            </td>
                          )}
                          <td className="py-2 pl-1.5 text-right tabular-nums">{row.points}</td>
                        </tr>,
                      ])}
                    </tbody>
                  </table>
                  {match.standings.some((r) => r.overtimeLosses) && (
                    <p className="text-[11.5px] text-[#8E8E93]">«+N» в поражениях — поражения в овертайме.</p>
                  )}
                </div>
              )}
            </SectionBlock>

            {/* Лидеры турнира */}
            {match.competitionLeaders && match.competitionLeaders.categories.length > 0 && (
              <SectionBlock title="Лидеры турнира" subtitle={match.competitionLeaders.source}>
                <div className="space-y-3">
                  {match.competitionLeaders.categories.map((cat) => (
                    <div key={cat.category} className="space-y-1">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {LEADER_CATEGORY_RU[cat.category] ?? cat.category}
                      </p>
                      <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                        {cat.players.slice(0, 3).map((pl) => (
                          <div
                            key={pl.name}
                            className={
                              'py-1.5 flex items-center justify-between gap-2 text-[13px] ' +
                              (pl.highlighted
                                ? 'text-[#007AFF] dark:text-[#0A84FF] font-medium'
                                : 'text-[#111111] dark:text-[#F5F5F7]')
                            }
                          >
                            <span className="min-w-0 truncate">
                              {pl.name}
                              {pl.team && <span className="text-[#6E6E73] dark:text-[#8E8E93]"> · {pl.team}</span>}
                            </span>
                            <span className="tabular-nums font-semibold shrink-0">{pl.value ?? '—'}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </SectionBlock>
            )}

            {/* Следующие матчи */}
            <SectionBlock title="Ближайший календарь" subtitle={match.upcomingSource}>
              {match.upcomingSchedule.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  {match.upcomingSchedule.map((item, idx) => (
                    <div
                      key={idx}
                      className="py-2 first:pt-0 last:pb-0 flex items-center justify-between gap-2 text-[13px]"
                    >
                      <span className="text-[#111111] dark:text-[#F5F5F7]">
                        {formatDisplayDate(item.date)} · {item.team} — {item.opponent}
                      </span>
                      <span className="tabular-nums text-[#6E6E73] dark:text-[#8E8E93] shrink-0">
                        Отдых: {item.daysRest} дн.
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>
          </>
        )}

        {activeTab === 'analytics' && (
          <>
            <SectionBlock title="Условия и контекст">
              <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                <FactorRow title="Мотивация и турнирная задача" detail={match.motivation} />
                <FactorRow title="Усталость и перелёты" detail={match.fatigueAndTravel} />
                <FactorRow title="Принципиальность встречи" detail={match.rivalryContext} />
                <FactorRow title="Смена тренера" detail={match.coachingChange} />
                <FactorRow title="Атмосфера внутри команды" detail={match.teamAtmosphere} />
                <FactorRow title="Значимые даты клуба и игроков" detail={match.significantDates} />
                <FactorRow title="Адаптация к климату и покрытию" detail={match.climateAdaptation} />
              </div>
            </SectionBlock>

            <SectionBlock title="Погодные условия">
              {match.weather.applicable ? (
                <div className="space-y-1 text-[13px]">
                  <p className="font-medium text-[#111111] dark:text-[#F5F5F7]">
                    {match.weather.temperatureC} °C · {match.weather.condition}
                  </p>
                  <p className="text-[#3A3A3C] dark:text-[#AEAEB2] tabular-nums">
                    Ветер {match.weather.windSpeedMs} м/с · Влажность{' '}
                    {match.weather.humidityPct}% · Осадки {match.weather.precipitationPct}%
                  </p>
                  {match.weather.surfaceCondition && (
                    <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                      Покрытие: {match.weather.surfaceCondition}
                    </p>
                  )}
                  {match.weather.source && (
                    <p className="text-[11.5px] text-[#8E8E93]">
                      Источник: {match.weather.source}
                    </p>
                  )}
                </div>
              ) : (
                <NoDataMessage
                  text={match.weather.noteIfNotApplicable ?? 'Данные недоступны.'}
                />
              )}
            </SectionBlock>

            <SectionBlock title="Престиж и призовой фонд турнира">
              {!match.tournamentPrestige ? (
                <NoDataMessage />
              ) : (
                <div className="space-y-1 text-[13px]">
                  <p className="font-medium text-[#111111] dark:text-[#F5F5F7]">
                    {match.tournamentPrestige.tier}
                  </p>
                  {match.tournamentPrestige.prizePool && (
                    <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                      {match.tournamentPrestige.prizePool}
                    </p>
                  )}
                  <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                    {match.tournamentPrestige.significanceNote}
                  </p>
                  <p className="text-[11.5px] text-[#8E8E93]">
                    Источник: {match.tournamentPrestige.source}
                  </p>
                </div>
              )}
            </SectionBlock>

            {isTennis && (
              <SectionBlock title="Теннисные факторы">
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  <FactorRow
                    title="Особенности участников (рука, подача, стиль)"
                    detail={match.tennisPlayerTraits}
                  />
                  <div className="pt-3 space-y-1 text-[13px]">
                    <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                      Участие в парном разряде и миксте
                    </p>
                    {!match.tennisDoublesParticipation?.available ? (
                      <NoDataMessage />
                    ) : (
                      <>
                        <p className="text-[#111111] dark:text-[#E5E5EA]">
                          {match.tennisDoublesParticipation.playerADoubles}
                        </p>
                        <p className="text-[#111111] dark:text-[#E5E5EA]">
                          {match.tennisDoublesParticipation.playerBDoubles}
                        </p>
                        <p className="text-[#6E6E73] dark:text-[#AEAEB2]">
                          {match.tennisDoublesParticipation.extraLoadNote}
                        </p>
                        <p className="text-[11.5px] text-[#8E8E93]">
                          Источник: {match.tennisDoublesParticipation.source}
                        </p>
                      </>
                    )}
                  </div>
                </div>
              </SectionBlock>
            )}

            <SectionBlock title="Новости и интервью">
              {match.news.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  {match.news.map((item) => (
                    <div key={item.id} className="py-2.5 first:pt-0 last:pb-0 space-y-0.5">
                      <p className="text-[13.5px] font-medium text-[#111111] dark:text-[#F5F5F7]">
                        {item.title}
                      </p>
                      <p className="text-[13px] text-[#3A3A3C] dark:text-[#AEAEB2]">
                        {item.summary}
                      </p>
                      <p className="text-[11.5px] text-[#8E8E93] tabular-nums">
                        {item.url ? (
                          <a
                            href={item.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => {
                              const tg = getTelegramWebApp() as { openLink?: (url: string) => void } | null;
                              if (tg?.openLink) {
                                e.preventDefault();
                                tg.openLink(item.url as string);
                              }
                            }}
                            className="text-[#007AFF] dark:text-[#0A84FF]"
                          >
                            {item.source}
                          </a>
                        ) : (
                          item.source
                        )}
                        {item.publishedAt ? ` · ${formatDateTimeInTimezone(item.publishedAt, settings.timezone)}` : ''}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>
          </>
        )}

        {activeTab === 'odds' && (
          <>
            <SectionBlock title="Все коэффициенты">
              <OddsTableView
                table={oddsTable.table}
                loading={oddsTable.loading}
                error={oddsTable.error}
                formatTime={(iso) => formatDateTimeInTimezone(iso, settings.timezone)}
              />
            </SectionBlock>
            {football.details && <FootballOddsOpenLatest details={football.details} />}
            <SectionBlock title="Движение коэффициентов" subtitle={match.oddsHistory.source}>
              {!match.oddsHistory.available ? (
                <NoDataMessage />
              ) : (
                <div className="space-y-3 text-[13px]">
                  <div className="grid grid-cols-2 gap-3 p-3 rounded-[10px] bg-[#F5F5F7] dark:bg-[#2C2C2E]">
                    <div>
                      <span className="block text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                        Открытие линии
                      </span>
                      <OddsValue odds={match.oddsHistory.openingOdds ?? null} size="md" muted />
                    </div>
                    <div>
                      <span className="block text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                        Текущий коэффициент
                      </span>
                      <OddsValue odds={match.oddsHistory.currentOdds ?? null} size="md" />
                    </div>
                  </div>

                  {match.oddsHistory.movementSummary && (
                    <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                      {match.oddsHistory.movementSummary}
                    </p>
                  )}

                  <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                    {match.oddsHistory.timeline.map((pt, idx) => (
                      <div
                        key={idx}
                        className="py-2 flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <span className="block text-[#111111] dark:text-[#F5F5F7] truncate">
                            {pt.outcomeLabel}
                          </span>
                          <span className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                            {formatDateTimeInTimezone(pt.recordedAt, settings.timezone)} · {pt.source}
                          </span>
                        </div>
                        <OddsValue odds={pt.odds} size="sm" />
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </SectionBlock>

            <SectionBlock title="Сведения об объёмах ставок">
              {!match.bettingVolume.available ? (
                <NoDataMessage
                  text={match.bettingVolume.unavailableReason ?? 'Данные недоступны.'}
                />
              ) : (
                <div className="space-y-1 text-[13px]">
                  <p className="font-medium text-[#111111] dark:text-[#F5F5F7]">
                    {match.bettingVolume.totalVolumeText}
                  </p>
                  {match.bettingVolume.distributionNote && (
                    <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                      {match.bettingVolume.distributionNote}
                    </p>
                  )}
                  {match.bettingVolume.source && (
                    <p className="text-[11.5px] text-[#8E8E93]">
                      Источник: {match.bettingVolume.source}
                    </p>
                  )}
                </div>
              )}
            </SectionBlock>
          </>
        )}

        {activeTab === 'sources' && (
          <>
            <SectionBlock
              title="Мнения сторонних аналитиков"
              subtitle={
                match.externalOpinions.available
                  ? `Публикаций: ${match.externalOpinions.publicationsStudied}`
                  : undefined
              }
            >
              {!match.externalOpinions.available ? (
                <NoDataMessage />
              ) : (
                <div className="space-y-3 text-[13px]">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[#111111] dark:text-[#F5F5F7] tabular-nums">
                    <span>Совпадающие: {match.externalOpinions.alignedCount}</span>
                    <span>Противоположные: {match.externalOpinions.opposingCount}</span>
                    {match.externalOpinions.neutralCount > 0 && (
                      <span>Нейтральные: {match.externalOpinions.neutralCount}</span>
                    )}
                  </div>
                  <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                    Количество совпадающих мнений не является вероятностью спортивного результата.
                  </p>

                  {match.externalOpinions.outcomeDistribution.length > 0 && (
                    <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-b border-[#E5E5EA] dark:border-[#2C2C2E]">
                      {match.externalOpinions.outcomeDistribution.map((bucket, idx) => (
                        <div
                          key={idx}
                          className="py-1.5 flex items-center justify-between gap-2"
                        >
                          <span className="text-[#111111] dark:text-[#F5F5F7]">
                            {bucket.outcomeLabel}
                          </span>
                          <span className="tabular-nums font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
                            {bucket.count}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  {match.externalOpinions.preliminaryVsFinalComparison && (
                    <div className="p-3 rounded-[10px] bg-[#F5F5F7] dark:bg-[#2C2C2E] space-y-0.5">
                      <p className="text-[12px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        Динамика оценок
                      </p>
                      <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                        {match.externalOpinions.preliminaryVsFinalComparison}
                      </p>
                    </div>
                  )}

                  <div className="space-y-3">
                    {opinionCategoryOrder.map((categoryKey) => {
                      const list = groupedOpinions[categoryKey];
                      if (list.length === 0) return null;
                      const CategoryIcon =
                        categoryKey === 'youtube' ? IoLogoYoutube : IoGlobeOutline;

                      return (
                        <div key={categoryKey} className="space-y-1.5">
                          <p className="text-[12px] font-semibold text-[#6E6E73] dark:text-[#8E8E93] flex items-center gap-1.5">
                            <CategoryIcon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                            <span>{EXTERNAL_SOURCE_CATEGORY_LABELS[categoryKey]}</span>
                          </p>
                          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-t border-[#E5E5EA] dark:border-[#2C2C2E]">
                            {list.map((op) => (
                              <div key={op.id} className="py-2 last:pb-0 space-y-1">
                                <div className="flex items-center justify-between gap-2">
                                  {op.url ? (
                                    <a
                                      href={op.url}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="font-semibold text-[#007AFF] dark:text-[#0A84FF] hover:underline inline-flex items-center gap-1 min-w-0"
                                    >
                                      <span className="truncate">
                                        {op.author} · {op.outlet}
                                      </span>
                                      <IoOpenOutline className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                                    </a>
                                  ) : (
                                    <span className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                                      {op.author} · {op.outlet}
                                    </span>
                                  )}
                                  <span
                                    className={`text-[12px] font-medium shrink-0 ${
                                      op.alignment === 'aligned'
                                        ? 'text-[#1E8E3E] dark:text-[#30D158]'
                                        : op.alignment === 'opposing'
                                          ? 'text-[#D93025] dark:text-[#FF453A]'
                                          : 'text-[#6E6E73] dark:text-[#8E8E93]'
                                    }`}
                                  >
                                    {op.alignment === 'aligned'
                                      ? 'Совпадает'
                                      : op.alignment === 'opposing'
                                        ? 'Противоположно'
                                        : 'Нейтрально'}
                                  </span>
                                </div>
                                <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">
                                  {op.stance}
                                </p>
                                <p className="text-[11.5px] text-[#8E8E93] tabular-nums">
                                  {formatDateTimeInTimezone(op.publishedAt, settings.timezone)}
                                </p>
                              </div>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </SectionBlock>

            <SectionBlock title="Первичные источники">
              {match.sources.length === 0 ? (
                <NoDataMessage />
              ) : (
                <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                  {match.sources.map((src) => (
                    <div
                      key={src.id}
                      className="py-2 first:pt-0 last:pb-0 flex items-center justify-between gap-2 text-[13px]"
                    >
                      <div className="min-w-0">
                        <a
                          href={src.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-medium text-[#007AFF] dark:text-[#0A84FF] hover:underline inline-flex items-center gap-1"
                        >
                          <span className="truncate">{src.name}</span>
                          <IoOpenOutline className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                        </a>
                        <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                          {src.category}
                        </p>
                      </div>
                      <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums shrink-0">
                        {formatTimeInTimezone(src.updatedAt, settings.timezone)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </SectionBlock>

            <SectionBlock
              title="Полнота входных данных"
              subtitle={`${match.limitations.completenessPct}%`}
            >
              <div className="space-y-1.5 text-[13px]">
                <p className="text-[#111111] dark:text-[#F5F5F7]">
                  {match.limitations.notes}
                </p>
                {match.limitations.missingBlocks.length > 0 && (
                  <p className="text-[#6E6E73] dark:text-[#8E8E93]">
                    Отсутствует: {match.limitations.missingBlocks.join(', ')}.
                  </p>
                )}
              </div>
            </SectionBlock>
          </>
        )}
      </div>
    </div>
  );
}
