import { BookmakerIcon } from './ui/BookmakerIcon';
import { CARD, CARD_DIVIDE } from './ui/ExpressCard';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  IoChevronBack,
  IoChevronForward,
  IoGlobeOutline,
  IoRefresh,
  IoLogoYoutube,
  IoOpenOutline,
} from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { PrecheckDetails } from './PrecheckBlock';
import { OddsTableView, useOddsTable } from './OddsTable';
import { Segmented } from './ui/Segmented';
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
  // источник/пояснение — сноской под разделом, а не рядом с заголовком
  return (
    <section className="space-y-2">
      <h2 className="text-[13px] font-medium text-[#8E8E93]">{title}</h2>
      <div>{children}</div>
      {subtitle && <p className="text-[12px] text-[#8E8E93] leading-snug">{subtitle}</p>}
    </section>
  );
}

const REPORT_OPTIONS = [
  { id: 'preliminary', label: 'Предварительный' },
  { id: 'recheck', label: 'Повторный' },
] as const;

/** Текст в три строки с «Ещё» — длинные обоснования не занимают экран. */
function ClampText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 180;
  return (
    <div className="text-[15px] leading-relaxed text-[#111111] dark:text-[#E5E5EA]">
      <p className={!open && long ? 'line-clamp-3' : ''}>{text}</p>
      {long && (
        <button type="button" onClick={() => setOpen((x) => !x)} className="mt-0.5 text-[15px] text-[#007AFF] dark:text-[#0A84FF]">
          {open ? 'Свернуть' : 'Ещё'}
        </button>
      )}
    </div>
  );
}

/** Строка «название — значение». */
function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="py-2.5 flex items-baseline justify-between gap-4 text-[15px]">
      <span className="text-[#8E8E93] shrink-0">{label}</span>
      <span className="text-[#111111] dark:text-[#F5F5F7] text-right min-w-0">{value}</span>
    </div>
  );
}

/** Раскрывающийся блок: заголовок со стрелкой, содержимое по нажатию. */
function Disclosure({ title, children, flat = false }: { title: string; children: React.ReactNode; flat?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={flat ? '' : 'border-y border-[#E5E5EA] dark:border-[#2C2C2E]'}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          triggerHaptic('selection');
          setOpen((x) => !x);
        }}
        className="w-full py-2.5 flex items-center justify-between gap-3 text-left text-[15px] text-[#111111] dark:text-[#F5F5F7] pressable"
      >
        {title}
        <IoChevronForward
          className={`w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] transition-transform duration-300 ${open ? 'rotate-90' : ''}`}
          aria-hidden="true"
        />
      </button>
      {open && <div className="pb-3 accordion-enter">{children}</div>}
    </div>
  );
}

function NoDataMessage({ text = 'Данные недоступны.' }: { text?: string }) {
  return (
    <p className="text-[13.5px] text-[#6E6E73] dark:text-[#8E8E93]">{text}</p>
  );
}

function FactorRow({ title, detail }: { title: string; detail?: FactorDetail }) {
  return (
    <div className="py-3 first:pt-0 space-y-1">
      <p className="text-[13px] text-[#8E8E93]">{title}</p>
      {detail ? (
        <>
          <p className="text-[15px] text-[#111111] dark:text-[#F5F5F7] leading-snug">{detail.summary}</p>
          {detail.explanation && <p className="text-[14px] text-[#8E8E93] leading-snug">{detail.explanation}</p>}
          <p className="text-[12px] text-[#AEAEB2] dark:text-[#636366]">{detail.source}</p>
        </>
      ) : (
        <NoDataMessage />
      )}
    </div>
  );
}

/** Факторы: заполненные — списком, отсутствующие — одной строкой (без пустых блоков). */
function FactorList({ title, items }: { title: string; items: Array<[string, FactorDetail | undefined]> }) {
  const present = items.filter(([, d]) => d);
  const missing = items.filter(([, d]) => !d).map(([n]) => n.toLowerCase());
  return (
    <SectionBlock title={title}>
      {present.length > 0 && (
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          {present.map(([name, d]) => (
            <FactorRow key={name} title={name} detail={d} />
          ))}
        </div>
      )}
      {missing.length > 0 && (
        <p className={`text-[13px] text-[#8E8E93] leading-snug ${present.length ? 'pt-3' : ''}`}>
          Нет данных: {missing.join(', ')}.
        </p>
      )}
    </SectionBlock>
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

  const sideHeader = (s: 'A' | 'B') => {
    const name = s === 'A' ? match.participantA : match.participantB;
    return (
      <div className="flex flex-col items-center text-center gap-2 min-w-0">
        {isTennis ? (
          <PlayerAvatar
            name={name}
            photoUrl={s === 'A' ? match.participantAPhotoUrl : match.participantBPhotoUrl}
            country={s === 'A' ? match.participantACountry : match.participantBCountry}
            countryCode={s === 'A' ? match.participantACountryCode : match.participantBCountryCode}
            size="lg"
          />
        ) : (
          <TeamLogo name={name} logoUrl={s === 'A' ? match.participantALogoUrl : match.participantBLogoUrl} size="lg" />
        )}
        <span className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">{name}</span>
      </div>
    );
  };
  const metaLine = [
    match.analyticsAvailable ? prediction.gamePeriod : null,
    prediction.recheckScheduledAt
      ? `проверка ${formatTimeInTimezone(prediction.recheckScheduledAt, settings.timezone)}`
      : null,
  ].filter(Boolean);

  return (
    <div className="pb-6">
      {/* Навигация: «Назад» и обновление — без лишних подписей */}
      <div className="sticky top-0 z-20 bg-white/85 dark:bg-black/80 backdrop-blur-xl">
        <div className="h-11 px-2 flex items-center justify-between gap-2">
          {!isTelegram ? (
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onBack();
              }}
              aria-label="Назад"
              className="h-11 pr-3 pl-1 inline-flex items-center gap-0.5 text-[17px] text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoChevronBack className="w-[22px] h-[22px]" aria-hidden="true" />
              Назад
            </button>
          ) : (
            <span className="w-10" aria-hidden="true" />
          )}
          {canRefresh ? (
            <button
              type="button"
              disabled={refreshBusy}
              onClick={() => {
                triggerHaptic('light');
                void runRefresh(false);
              }}
              aria-label="Обновить данные матча"
              className="w-10 h-10 inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] pressable disabled:opacity-40"
            >
              <IoRefresh className={`w-[20px] h-[20px] ${refreshBusy ? 'animate-spin' : ''}`} aria-hidden="true" />
            </button>
          ) : (
            <span className="w-10" aria-hidden="true" />
          )}
        </div>

        {/* Вкладки */}
        <div
          role="tablist"
          aria-label="Разделы матча"
          className="px-4 flex items-center gap-5 overflow-x-auto no-scrollbar border-b border-[#E5E5EA] dark:border-[#2C2C2E]"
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
                className={`relative py-2.5 text-[15px] whitespace-nowrap shrink-0 transition-colors duration-200 ${
                  active ? 'text-[#111111] dark:text-[#F5F5F7] font-semibold' : 'text-[#8E8E93]'
                }`}
              >
                {tab.label}
                <span
                  aria-hidden="true"
                  className={`absolute bottom-0 left-0 right-0 h-[2px] rounded-full bg-[#111111] dark:bg-[#F5F5F7] transition-opacity duration-200 ${
                    active ? 'opacity-100' : 'opacity-0'
                  }`}
                />
              </button>
            );
          })}
        </div>
      </div>

      {refreshNote && (
        <p className="px-4 pt-2 text-[12px] text-[#8E8E93]" role="status" aria-live="polite">
          {refreshNote}
        </p>
      )}

      {/* Шапка матча */}
      {activeTab === 'overview' && (
        <section className="px-4 pt-4 pb-6 space-y-4 tab-enter">
          <div className="flex items-center justify-center gap-1.5 text-[13px] text-[#8E8E93]">
            <LeagueLogo logoUrl={match.leagueLogoUrl} sport={match.sport} name={match.tournament} size="xs" />
            <span className="truncate">
              {match.tournament}
              {match.round ? ` · ${match.round}` : ''}
            </span>
          </div>
          <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3">
            {sideHeader('A')}
            <div className="min-w-[88px] text-center tabular-nums">
              <div className="text-[30px] font-semibold tracking-tight leading-none text-[#111111] dark:text-[#F5F5F7]">
                {match.score ?? formatTimeInTimezone(match.startTimeIso, settings.timezone)}
              </div>
              <div className="mt-1.5 text-[12px] text-[#8E8E93]">
                {match.score ? MATCH_STATUS_LABELS[match.status] : formatDisplayDate(match.date).slice(0, 5)}
              </div>
            </div>
            {sideHeader('B')}
          </div>
        </section>
      )}

      {/* Содержимое активной вкладки */}
      <div key={activeTab} className={`px-4 space-y-7 tab-enter ${activeTab === 'overview' ? '' : 'pt-5'}`}>
        {activeTab === 'overview' && (
          <>
            {/* Прогноз */}
            <section aria-label="Результат анализа" className={`${CARD} px-4 py-4 space-y-2`}>
              <div className="flex items-baseline justify-between gap-3">
                <p className="text-[19px] font-semibold leading-snug text-[#111111] dark:text-[#F5F5F7]">
                  {prediction.outcomeText}
                </p>
                <span className="shrink-0 inline-flex items-center gap-1.5">
                  {prediction.bookmaker && <BookmakerIcon name={prediction.bookmaker} size={20} />}
                  <OddsValue odds={prediction.odds} size="lg" />
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-x-1 text-[14px] text-[#8E8E93]">
                <PredictionStatusLabel status={prediction.status} isChanged={prediction.isChanged} />
                {metaLine.map((m) => (
                  <span key={m as string}>· {m}</span>
                ))}
              </div>
              {prediction.reasoning && <ClampText text={prediction.reasoning} />}
            </section>

            {prediction.precheck && (
              <div className={`${CARD} px-4`}>
              <Disclosure title="Новости, составы, отдых и погода" flat>
                <PrecheckDetails
                  precheck={prediction.precheck}
                  teams={{ home: match.participantA, away: match.participantB }}
                />
              </Disclosure>
              </div>
            )}

            {/* Отчёты */}
            {(hasPrelim || hasRecheck) && (
              <section className="space-y-3">
                <Segmented
                  options={REPORT_OPTIONS}
                  value={reportVersion}
                  onChange={(v) => setReportVersion(v)}
                  label="Версия отчёта"
                />
                {selectedReport ? (
                  <div key={reportVersion} className={`${CARD} px-4 py-4 space-y-3 tab-enter`}>
                    <div className="flex items-baseline justify-between gap-2">
                      <p className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{selectedReport.verdict}</p>
                      <span className="text-[12px] text-[#8E8E93] tabular-nums shrink-0">
                        {formatDateTimeInTimezone(selectedReport.generatedAt, settings.timezone)}
                      </span>
                    </div>
                    <ClampText text={selectedReport.summary} />
                    {selectedReport.changesSincePreliminary && selectedReport.changesSincePreliminary.length > 0 && (
                      <ul className="space-y-1 text-[14px] text-[#111111] dark:text-[#F5F5F7]">
                        {selectedReport.changesSincePreliminary.map((c, idx) => (
                          <li key={idx} className="flex gap-2">
                            <span className="text-[#8E8E93]">—</span>
                            <span>{c}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                    {(selectedReport.factors.length > 0 || selectedReport.risks.length > 0) && (
                      <div className="border-t border-black/[0.07] dark:border-white/[0.08]">
                        <Disclosure title="Факторы и риски" flat>
                          <div className="space-y-3">
                    {selectedReport.factors.length > 0 && (
                      <div className="divide-y divide-black/[0.07] dark:divide-white/[0.08]">
                        {selectedReport.factors.map((factor, idx) => (
                          <div key={idx} className="py-2.5 space-y-0.5">
                            <p className="text-[15px] text-[#111111] dark:text-[#F5F5F7]">{factor.title}</p>
                            <p className="text-[14px] text-[#8E8E93] leading-snug">{factor.explanation}</p>
                          </div>
                        ))}
                      </div>
                    )}
                    {selectedReport.risks.length > 0 && (
                      <div className="space-y-1">
                        <p className="text-[13px] text-[#8E8E93]">Риски</p>
                        {selectedReport.risks.map((r, idx) => (
                          <p key={idx} className="text-[14px] text-[#111111] dark:text-[#F5F5F7]">
                            {r}
                          </p>
                        ))}
                      </div>
                    )}
                          </div>
                        </Disclosure>
                      </div>
                    )}
                  </div>
                ) : (
                  <NoDataMessage
                    text={
                      reportVersion === 'recheck'
                        ? 'Повторный отчёт появится за 30 минут до начала.'
                        : 'Предварительный отчёт ещё не сформирован.'
                    }
                  />
                )}
              </section>
            )}

            {/* Подробнее: служебное и вторичное */}
            <section className={`${CARD} ${CARD_DIVIDE} px-4`}>
              {(match.venue || match.city) && (
                <InfoRow label="Место" value={[match.venue, match.city].filter(Boolean).join(', ')} />
              )}
              <InfoRow label="Начало" value={formatDateTimeInTimezone(match.startTimeIso, settings.timezone)} />
              {prediction.calculatedProbabilityPct !== null && prediction.calculatedProbabilityPct !== undefined && (
                <InfoRow label="Вероятность (модель)" value={formatCalculatedProbability(prediction.calculatedProbabilityPct)} />
              )}
              {match.modelV1 && (
                <InfoRow
                  label="Модель: исход"
                  value={[
                    match.modelV1.win.home !== undefined ? `П1 ${Math.round(match.modelV1.win.home)}%` : null,
                    match.modelV1.win.draw !== undefined ? `Х ${Math.round(match.modelV1.win.draw)}%` : null,
                    match.modelV1.win.away !== undefined ? `П2 ${Math.round(match.modelV1.win.away)}%` : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                />
              )}
              {prediction.limitations && (
                <Disclosure title="Ограничения" flat>
                  <p className="text-[14px] text-[#8E8E93] leading-snug">{prediction.limitations}</p>
                </Disclosure>
              )}
              {(prediction.previousVersion || prediction.changeHistory.length > 0) && (
                <Disclosure title={`История изменений${prediction.changeHistory.length ? ` · ${prediction.changeHistory.length}` : ''}`} flat>
                  <div className="space-y-3">
                    {prediction.previousVersion && (
                      <div className="space-y-0.5 text-[14px]">
                        <p className="text-[#111111] dark:text-[#F5F5F7]">
                          Было: {prediction.previousVersion.outcomeText}
                          {prediction.previousVersion.odds !== null ? ` · ${prediction.previousVersion.odds.toFixed(2)}` : ''}
                        </p>
                        {prediction.changeReason && <p className="text-[#8E8E93]">{prediction.changeReason}</p>}
                      </div>
                    )}
                    {prediction.changeHistory.map((item) => (
                      <div key={item.id} className="space-y-0.5 text-[14px]">
                        <div className="flex items-baseline justify-between gap-2">
                          <p className="text-[#111111] dark:text-[#F5F5F7]">{item.title}</p>
                          <span className="text-[12px] text-[#8E8E93] tabular-nums shrink-0">
                            {formatDateTimeInTimezone(item.changedAt, settings.timezone)}
                          </span>
                        </div>
                        <p className="text-[#8E8E93]">{item.reason}</p>
                        {(item.previousValue || item.newValue) && (
                          <p className="text-[12px] text-[#8E8E93] tabular-nums">
                            {item.previousValue ? `${item.previousValue} → ` : ''}
                            {item.newValue}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </Disclosure>
              )}
            </section>
            {settings.dataMode === 'demo' && <p className="text-[12px] text-[#8E8E93]">{DEMO_DATA_BADGE}</p>}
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
                              className="shrink-0 text-[12px] text-[#8E8E93]"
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
                                className="shrink-0 text-[12px] text-[#8E8E93]"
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
                                  className={`w-5 h-5 rounded-full text-[10.5px] font-semibold inline-flex items-center justify-center ${
                                    item.outcome === 'W'
                                      ? 'bg-[#111111] text-white dark:bg-[#F5F5F7] dark:text-black'
                                      : item.outcome === 'D'
                                        ? 'bg-[#E5E5EA] text-[#111111] dark:bg-[#3A3A3C] dark:text-[#F5F5F7]'
                                        : 'border border-[#C7C7CC] text-[#8E8E93] dark:border-[#48484A]'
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
                              ? 'font-semibold text-[#111111] dark:text-[#F5F5F7] bg-[#7676801F] dark:bg-[#7676803D]'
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
                                ? 'text-[#111111] dark:text-[#F5F5F7] font-semibold'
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
            <FactorList
              title="Условия и контекст"
              items={[
                ['Мотивация и турнирная задача', match.motivation],
                ['Усталость и перелёты', match.fatigueAndTravel],
                ['Принципиальность встречи', match.rivalryContext],
                ['Смена тренера', match.coachingChange],
                ['Атмосфера в команде', match.teamAtmosphere],
                ['Значимые даты', match.significantDates],
                ['Адаптация к климату и покрытию', match.climateAdaptation],
              ]}
            />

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
                                    className="text-[12px] shrink-0 text-[#8E8E93]"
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
