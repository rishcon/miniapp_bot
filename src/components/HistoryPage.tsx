import { useEffect, useMemo, useState } from 'react';
import {
  IoCheckmark,
  IoChevronForward,
  IoOptionsOutline,
  IoRefresh,
} from 'react-icons/io5';
import { DEMO_RESULTS_BADGE } from '../data/mockData';
import { triggerHaptic } from '../services/telegram';
import {
  EventHistoryItem,
  ExpressHistoryItem,
  HistoryFilters,
  HistoryStatus,
  HistoryStatusFilter,
  HistorySubTab,
  LegResultStatus,
  SportId,
} from '../types/analytics';
import {
  computeBookmakerStats,
  computeHistorySummaryStats,
  filterEventHistory,
  filterExpressHistory,
  formatDisplayDate,
  formatRussianEventCount,
  HISTORY_STATUS_LABELS,
  OUTCOME_TYPE_LABELS,
  shiftIsoDate,
  SPORT_LABELS,
  matchWhere,
} from '../utils/analyticsLogic';
import { HistoryStats, StatItem } from './HistoryStats';
import { TrackRecord } from './TrackRecord';
import { BookmakerIcon } from './ui/BookmakerIcon';
import { BookTotals } from './ui/BookTotals';
import { BottomSheet } from './ui/BottomSheet';
import { CARD, CARD_DIVIDE, liveLabel, LiveTime, TINT } from './ui/ExpressCard';
import { LargeTitle } from './ui/LargeTitle';
import { Segmented } from './ui/Segmented';
import {
  CountryFlag,
  getHistoryStatusColor,
  getHistoryStatusDotClass,
  LeagueLogo,
  OddsValue,
  SportIcon,
  TeamLogo,
} from './ui/SportPrimitives';

interface HistoryPageProps {
  expressHistory: ExpressHistoryItem[];
  eventHistory: EventHistoryItem[];
  todayDate: string;
  availableMatchIds: Set<string>;
  isDemoMode: boolean;
  onSelectMatch?: (matchId: string) => void;
  onRefresh: () => void;
  /** Сервер вернул не все записи за период (есть следующая страница). */
  isTruncated?: boolean;
  /** Период фильтра изменился — загрузить историю за него с сервера. */
  onRangeChange?: (dateFrom: string, dateTo: string) => void;
}

const HISTORY_DOT: Record<HistoryStatus, LegResultStatus> = {
  won: 'won',
  lost: 'lost',
  pending: 'pending',
  refund: 'refund',
  cancelled: 'cancelled',
};

/** Итог события в «Истории»: до расчёта начавшийся матч — «идёт». */
function historyLegStatus(leg: ExpressHistoryItem['legs'][number], now: Date): LegResultStatus {
  if (leg.status === 'pending' && leg.startTimeIso && Date.parse(leg.startTimeIso) <= now.getTime()) return 'live';
  return HISTORY_DOT[leg.status];
}

/** Экспресс в «Истории» — как на вкладке «Экспрессы»: шапка с итогом и кэфом, события с заливкой итога. */
function HistoryExpressCard({
  item,
  now,
  onOpen,
  onSelectMatch,
}: {
  item: ExpressHistoryItem;
  now: Date;
  onOpen: () => void;
  onSelectMatch?: (matchId: string) => void;
}) {
  const legStatuses = item.legs.map((l) => historyLegStatus(l, now));
  const status: LegResultStatus =
    item.status === 'pending' && legStatuses.includes('live') ? 'live' : HISTORY_DOT[item.status];
  return (
    <section aria-label={`${item.title}: ${EXPRESS_STATUS[item.status]}`} className={`${CARD} ${CARD_DIVIDE}`}>
      <button
        type="button"
        onClick={onOpen}
        className={`relative overflow-hidden w-full text-left px-4 pt-3.5 pb-3 flex items-center justify-between gap-3 pressable result-tint ${TINT[status].bg}`}
      >
        <span className="min-w-0">
          <span className="block text-[18px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
            {item.title}
            {item.custom && <span className="ml-2 text-[14px] font-medium text-[#8E8E93]">мой</span>}
          </span>
          <span className="block mt-0.5 text-[15px] font-medium text-[#3C3C43] dark:text-[#EBEBF5]/80">
            {status === 'live' ? 'Идёт' : EXPRESS_STATUS[item.status]}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span className="inline-flex items-center gap-1.5 text-[24px] leading-none font-bold tabular-nums tracking-tight text-[#111111] dark:text-[#F5F5F7]">
            {item.bookmaker && <BookmakerIcon name={item.bookmaker} size={18} />}
            {item.totalOdds.toFixed(2)}
          </span>
          <span className="block mt-1 text-[12px] font-medium text-[#8E8E93]">общий кэф</span>
        </span>
      </button>
      {item.legs.map((leg, i) => {
        const st = legStatuses[i];
        const right =
          leg.actualScore && leg.actualScore !== '—'
            ? leg.actualScore
            : st === 'live' && leg.startTimeIso
              ? liveLabel(leg.startTimeIso, now)
              : '';
        return (
          <button
            key={`${leg.matchId ?? i}`}
            type="button"
            onClick={() => (leg.matchId && onSelectMatch ? onSelectMatch(leg.matchId) : onOpen())}
            className={`relative overflow-hidden w-full text-left px-4 py-3 block pressable result-tint ${TINT[st].bg} ${st === 'live' ? 'live-sheen' : ''}`}
          >
            <span className="mb-0.5 flex items-center gap-1.5 text-[13px] text-[#8E8E93] min-w-0">
              <SportIcon sport={leg.sport} className="w-[13px] h-[13px] shrink-0" />
              <span className="truncate">{matchWhere(leg)}</span>
            </span>
            <span className="flex items-baseline justify-between gap-3">
              <span className="min-w-0 flex items-center gap-1.5">
                <span className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
                  {leg.participantA} — {leg.participantB}
                </span>
              </span>
              <span className="text-[16px] font-semibold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
                {leg.odds.toFixed(2)}
              </span>
            </span>
            <span className="mt-0.5 flex items-baseline justify-between gap-3">
              <span className="text-[15px] leading-snug text-[#3C3C43] dark:text-[#EBEBF5]/75 min-w-0">{leg.outcomeText}</span>
              {right && (
                <span className="text-[15px] font-semibold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
                  {st === 'live' ? <LiveTime label={right} /> : right}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </section>
  );
}

const EXPRESS_STATUS: Record<HistoryStatus, string> = {
  won: 'Прошёл',
  lost: 'Не прошёл',
  pending: 'Ждёт итога',
  refund: 'Возврат',
  cancelled: 'Отменён',
};

/** «1 декабря, вторник» */
function dayHeader(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', weekday: 'long', timeZone: 'UTC' })
    .format(new Date(Date.UTC(y, m - 1, d)))
    .replace(/^(\S+), (.+)$/, '$2, $1');
}

function groupByDate<T extends { date: string }>(items: T[]): Array<[string, T[]]> {
  const m = new Map<string, T[]>();
  for (const i of items) {
    const list = m.get(i.date);
    if (list) list.push(i);
    else m.set(i.date, [i]);
  }
  return [...m.entries()];
}

type SelectedHistoryDetail =
  | { kind: 'express'; item: ExpressHistoryItem }
  | { kind: 'event'; item: EventHistoryItem }
  | null;

export function HistoryPage({
  expressHistory,
  eventHistory,
  todayDate,
  availableMatchIds,
  isDemoMode,
  onSelectMatch,
  onRefresh,
  isTruncated = false,
  onRangeChange,
}: HistoryPageProps) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(id);
  }, []);
  const initialFilters: HistoryFilters = {
    sport: 'all',
    dateFrom: shiftIsoDate(todayDate, -90),
    dateTo: todayDate,
    status: 'all',
  };

  // Вкладка «События» убрана (дублировала события экспрессов); статистика — по экспрессам
  const subTab: HistorySubTab = 'expresses';
  const [view, setView] = useState<'list' | 'record'>('list');
  const [filters, setFilters] = useState<HistoryFilters>(initialFilters);
  const [filterSheetOpen, setFilterSheetOpen] = useState(false);
  const [selectedDetail, setSelectedDetail] = useState<SelectedHistoryDetail>(null);

  useEffect(() => {
    onRangeChange?.(filters.dateFrom, filters.dateTo);
  }, [filters.dateFrom, filters.dateTo, onRangeChange]);

  const filteredExpresses = useMemo(
    () =>
      filterExpressHistory(expressHistory, filters).sort((a, b) =>
        b.date.localeCompare(a.date),
      ),
    [expressHistory, filters],
  );

  const filteredEvents = useMemo(
    () =>
      filterEventHistory(eventHistory, filters).sort((a, b) =>
        b.date.localeCompare(a.date),
      ),
    [eventHistory, filters],
  );

  const stats = useMemo(
    () =>
      computeHistorySummaryStats(
        subTab === 'expresses'
          ? filteredExpresses.map((e) => e.status)
          : filteredEvents.map((e) => e.status),
      ),
    [subTab, filteredExpresses, filteredEvents],
  );

  const activeFiltersCount =
    (filters.sport !== 'all' ? 1 : 0) +
    (filters.status !== 'all' ? 1 : 0) +
    (filters.dateFrom !== initialFilters.dateFrom ||
    filters.dateTo !== initialFilters.dateTo
      ? 1
      : 0);

  const statItems: StatItem[] =
    subTab === 'expresses'
      ? filteredExpresses.map((e) => ({ date: e.date, status: e.status, sports: e.legs.map((l) => l.sport) }))
      : filteredEvents.map((e) => ({ date: e.date, status: e.status, sports: [e.sport], outcomeType: e.outcomeType }));
  const footnotes = [
    ...(isDemoMode ? [DEMO_RESULTS_BADGE] : []),
    ...(isTruncated ? ['Показаны не все записи за период: статистика рассчитана по загруженной части.'] : []),
  ];

  return (
    <div className="px-4 pt-3 pb-4 space-y-4">
      <LargeTitle
        title="История"
        subtitle={
          view === 'record'
            ? 'Как бот работает на деле'
            : `${formatDisplayDate(filters.dateFrom)} – ${formatDisplayDate(filters.dateTo)}`
        }
        actions={
          <>
            {view === 'list' && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                setFilterSheetOpen(true);
              }}
              aria-label="Фильтры истории"
              className="relative w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoOptionsOutline className="w-[20px] h-[20px]" aria-hidden="true" />
              {activeFiltersCount > 0 && (
                <span className="absolute top-0.5 right-0.5 min-w-[16px] h-4 px-1 rounded-full bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[10px] font-semibold leading-4 text-center">
                  {activeFiltersCount}
                </span>
              )}
            </button>
            )}
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onRefresh();
              }}
              aria-label="Обновить историю"
              className="w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoRefresh className="w-[19px] h-[19px]" aria-hidden="true" />
            </button>
          </>
        }
      />

      {!isDemoMode && (
        <Segmented
          label="Раздел истории"
          value={view}
          onChange={setView}
          options={[
            { id: 'list', label: 'Экспрессы' },
            { id: 'record', label: 'Учёт' },
          ]}
        />
      )}

      {view === 'record' && (
        <div className="tab-enter">
          <TrackRecord reloadKey={expressHistory} />
        </div>
      )}

      <div key={subTab} className="tab-enter space-y-6" hidden={view === 'record'}>
        <HistoryStats
          items={statItems}
          kind={subTab}
          periodFrom={filters.dateFrom}
          periodTo={filters.dateTo}
          footnotes={footnotes}
          books={subTab === 'expresses' ? computeBookmakerStats(filteredExpresses) : []}
        />

      {/* Хронологический список по дням */}
      {(subTab === 'expresses' ? filteredExpresses.length : filteredEvents.length) === 0 ? (
        <div className="py-10 text-center space-y-2">
          <p className="text-[16px] text-[#8E8E93]">За выбранный период записей нет.</p>
          <button
            type="button"
            onClick={() => {
              triggerHaptic('selection');
              setFilters(initialFilters);
            }}
            className="min-h-[44px] px-3 text-[16px] text-[#007AFF] dark:text-[#0A84FF]"
          >
            Сбросить фильтры
          </button>
        </div>
      ) : subTab === 'expresses' ? (
        <div className="space-y-5">
          {groupByDate(filteredExpresses).map(([date, items]) => (
            <section key={date} aria-label={dayHeader(date)} className="space-y-2">
              <h3 className="px-1 text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{dayHeader(date)}</h3>
              <div className="space-y-3">
                {items.map((exp) => (
                  <HistoryExpressCard
                    key={exp.id}
                    item={exp}
                    now={now}
                    onOpen={() => {
                      triggerHaptic('light');
                      setSelectedDetail({ kind: 'express', item: exp });
                    }}
                    onSelectMatch={
                      onSelectMatch
                        ? (id) => {
                            if (availableMatchIds.has(id)) onSelectMatch(id);
                            else setSelectedDetail({ kind: 'express', item: exp });
                          }
                        : undefined
                    }
                  />
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <div className="space-y-5">
          {groupByDate(filteredEvents).map(([date, items]) => (
            <section key={date} aria-label={dayHeader(date)} className="space-y-2">
              <h3 className="px-1 text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{dayHeader(date)}</h3>
              <div className={`${CARD} ${CARD_DIVIDE}`}>
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      triggerHaptic('light');
                      setSelectedDetail({ kind: 'event', item });
                    }}
                    className={`relative overflow-hidden w-full text-left px-4 py-3 flex items-center gap-3 pressable result-tint ${TINT[HISTORY_DOT[item.status]].bg}`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-3">
                        <span className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
                          {item.participantA} — {item.participantB}
                        </span>
                        <span className="text-[16px] font-semibold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0 max-w-[40%] truncate">
                          {item.actualScore}
                        </span>
                      </div>
                      <div className="mt-0.5 flex items-baseline justify-between gap-3 text-[15px] text-[#8E8E93]">
                        <span className="truncate">{item.outcomeText}</span>
                        <span className="tabular-nums shrink-0">{item.odds.toFixed(2)}</span>
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
      </div>

      {/* Подробная карточка элемента истории (предыдущий прогноз, причина изменения, итоговый результат) */}
      <BottomSheet
        open={selectedDetail !== null}
        title={
          selectedDetail?.kind === 'express'
            ? `${selectedDetail.item.title} · ${formatDisplayDate(selectedDetail.item.date)}`
            : selectedDetail?.kind === 'event'
              ? formatDisplayDate(selectedDetail.item.date)
              : ''
        }
        applyLabel="Закрыть"
        onClose={() => setSelectedDetail(null)}
        onApply={() => setSelectedDetail(null)}
      >
        {selectedDetail?.kind === 'express' && (
          <div className="space-y-4 text-[15px]">
            <div className="flex items-center justify-between gap-2">
              <span className={`inline-flex items-center gap-1.5 font-semibold ${getHistoryStatusColor(selectedDetail.item.status)}`}>
                <span className={`w-2 h-2 rounded-full ${getHistoryStatusDotClass(selectedDetail.item.status)}`} aria-hidden="true" />
                {HISTORY_STATUS_LABELS[selectedDetail.item.status]}
              </span>
              <span className="text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                Общий кэф <OddsValue odds={selectedDetail.item.totalOdds} size="md" />
              </span>
            </div>

            <BookTotals rows={selectedDetail.item.bookmakerTotals} bookmaker={selectedDetail.item.bookmaker} now={new Date()} started />

            {selectedDetail.item.note && (
              <p className="text-[13px] text-[#3A3A3C] dark:text-[#AEAEB2]">
                {selectedDetail.item.note}
              </p>
            )}

            <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] divide-y divide-[#E5E5EA] dark:divide-[#38383A] overflow-hidden">
              {selectedDetail.item.legs.map((leg, idx) => {
                const canOpen =
                  leg.matchId &&
                  availableMatchIds.has(leg.matchId) &&
                  Boolean(onSelectMatch);
                return (
                  <div key={idx} className={`relative overflow-hidden px-3.5 py-3.5 space-y-2 ${TINT[HISTORY_DOT[leg.status]].bg}`}>
                    <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                      <span className="inline-flex items-center gap-1.5 min-w-0">
                        <LeagueLogo
                          logoUrl={leg.leagueLogoUrl}
                          sport={leg.sport}
                          name={leg.tournament}
                          size="xs"
                        />
                        <CountryFlag code={leg.countryCode} />
                        <span className="truncate">{matchWhere(leg)}</span>
                      </span>
                      <span className={`font-medium shrink-0 ${getHistoryStatusColor(leg.status)}`}>
                        {HISTORY_STATUS_LABELS[leg.status]}
                      </span>
                    </div>

                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <TeamLogo name={leg.participantA} logoUrl={leg.participantALogoUrl} size="sm" />
                        <span className="font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
                          {leg.participantA} — {leg.participantB}
                        </span>
                      </div>
                      <span className="font-bold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
                        {leg.actualScore}
                      </span>
                    </div>

                    <div className="flex items-center justify-between gap-2 text-[13px]">
                      <span className="text-[#111111] dark:text-[#E5E5EA] font-medium">
                        {leg.outcomeText}
                      </span>
                      <OddsValue odds={leg.odds} size="sm" />
                    </div>

                    {(leg.previousOutcomeText || leg.changeReason) && (
                      <div className="pt-1.5 border-t border-[#E5E5EA] dark:border-[#38383A] space-y-0.5 text-[12px] text-[#6E6E73] dark:text-[#AEAEB2]">
                        {leg.previousOutcomeText && (
                          <p>
                            Предыдущий прогноз: {leg.previousOutcomeText}
                            {leg.previousOdds ? ` (кэф ${leg.previousOdds.toFixed(2)})` : ''}
                          </p>
                        )}
                        {leg.changeReason && <p>Причина изменения: {leg.changeReason}</p>}
                      </div>
                    )}

                    {canOpen && (
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedDetail(null);
                          onSelectMatch!(leg.matchId!);
                        }}
                        className="inline-flex items-center gap-0.5 text-[13px] font-medium text-[#007AFF] dark:text-[#0A84FF] hover:underline"
                      >
                        <span>Открыть отчёт матча</span>
                        <IoChevronForward className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {selectedDetail?.kind === 'event' && (
          <div className="space-y-4 text-[15px]">
            <div className="flex items-center justify-between gap-2 text-[12.5px] text-[#6E6E73] dark:text-[#8E8E93]">
              <span className="inline-flex items-center gap-1.5 min-w-0">
                <LeagueLogo
                  logoUrl={selectedDetail.item.leagueLogoUrl}
                  sport={selectedDetail.item.sport}
                  name={selectedDetail.item.tournament}
                  size="xs"
                />
                <CountryFlag code={selectedDetail.item.countryCode} />
                <span className="truncate">
                  {matchWhere(selectedDetail.item)}
                </span>
              </span>
              <span className={`font-semibold shrink-0 ${getHistoryStatusColor(selectedDetail.item.status)}`}>
                {HISTORY_STATUS_LABELS[selectedDetail.item.status]}
              </span>
            </div>

            <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <TeamLogo
                    name={selectedDetail.item.participantA}
                    logoUrl={selectedDetail.item.participantALogoUrl}
                    size="sm"
                  />
                  <span className="text-[15px] font-bold text-[#111111] dark:text-[#F5F5F7]">
                    {selectedDetail.item.participantA} — {selectedDetail.item.participantB}
                  </span>
                </div>
                <span className="text-[15px] font-bold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
                  {selectedDetail.item.actualScore}
                </span>
              </div>

              <div className="flex items-baseline justify-between gap-2 pt-1 border-t border-[#E5E5EA] dark:border-[#38383A]">
                <div>
                  <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                    {selectedDetail.item.outcomeText}
                  </p>
                  <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                    {OUTCOME_TYPE_LABELS[selectedDetail.item.outcomeType]} · {selectedDetail.item.gamePeriod}
                  </p>
                </div>
                <OddsValue odds={selectedDetail.item.odds} size="md" />
              </div>
            </div>

            {(selectedDetail.item.previousOutcomeText || selectedDetail.item.changeReason) && (
              <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] p-3.5 space-y-1 text-[13px]">
                <p className="font-semibold text-[#111111] dark:text-[#F5F5F7]">
                  Предыдущий прогноз и корректировка
                </p>
                {selectedDetail.item.previousOutcomeText && (
                  <p className="text-[#3A3A3C] dark:text-[#D1D1D6]">
                    Ранее: {selectedDetail.item.previousOutcomeText}
                    {selectedDetail.item.previousOdds
                      ? ` (кэф ${selectedDetail.item.previousOdds.toFixed(2)})`
                      : ''}
                  </p>
                )}
                {selectedDetail.item.changeReason && (
                  <p className="text-[#6E6E73] dark:text-[#AEAEB2]">
                    Причина изменения: {selectedDetail.item.changeReason}
                  </p>
                )}
              </div>
            )}

            {selectedDetail.item.matchId &&
              availableMatchIds.has(selectedDetail.item.matchId) &&
              onSelectMatch && (
                <button
                  type="button"
                  onClick={() => {
                    const targetId = selectedDetail.item.matchId!;
                    setSelectedDetail(null);
                    onSelectMatch(targetId);
                  }}
                  className="w-full min-h-[44px] rounded-[10px] bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[14px] font-semibold ios-pressable"
                >
                  Открыть подробный отчёт матча
                </button>
              )}
          </div>
        )}
      </BottomSheet>

      {/* Выдвижная панель фильтров истории */}
      <BottomSheet
        open={filterSheetOpen}
        title="Фильтры истории"
        onClose={() => setFilterSheetOpen(false)}
        onReset={() => {
          triggerHaptic('selection');
          setFilters(initialFilters);
        }}
        onApply={() => {
          triggerHaptic('light');
          setFilterSheetOpen(false);
        }}
      >
        <div className="space-y-2">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
            Период дат
          </p>
          <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] p-3 grid grid-cols-2 gap-2.5">
            <label className="space-y-1 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
              <span>С</span>
              <input
                type="date"
                aria-label="Дата с"
                value={filters.dateFrom}
                onChange={(e) =>
                  setFilters((prev) => ({ ...prev, dateFrom: e.target.value }))
                }
                className="w-full min-h-[38px] px-2.5 rounded-[8px] bg-white dark:bg-[#1C1C1E] text-[13px] tabular-nums text-[#111111] dark:text-[#F5F5F7] focus:outline-none"
              />
            </label>
            <label className="space-y-1 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
              <span>По</span>
              <input
                type="date"
                aria-label="Дата по"
                value={filters.dateTo}
                onChange={(e) =>
                  setFilters((prev) => ({ ...prev, dateTo: e.target.value }))
                }
                className="w-full min-h-[38px] px-2.5 rounded-[8px] bg-white dark:bg-[#1C1C1E] text-[13px] tabular-nums text-[#111111] dark:text-[#F5F5F7] focus:outline-none"
              />
            </label>
          </div>
        </div>

        <div className="space-y-2">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
            Вид спорта
          </p>
          <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] overflow-hidden divide-y divide-[#E5E5EA] dark:divide-[#38383A]">
            <button
              type="button"
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({ ...prev, sport: 'all' }));
              }}
              className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
            >
              <span>Все виды спорта</span>
              {filters.sport === 'all' && (
                <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
              )}
            </button>
            {(Object.keys(SPORT_LABELS) as SportId[]).map((sportId) => (
              <button
                key={sportId}
                type="button"
                onClick={() => {
                  triggerHaptic('selection');
                  setFilters((prev) => ({ ...prev, sport: sportId }));
                }}
                className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
              >
                <span className="inline-flex items-center gap-2">
                  <SportIcon sport={sportId} className="w-4 h-4 text-[#6E6E73] dark:text-[#AEAEB2]" />
                  <span>{SPORT_LABELS[sportId]}</span>
                </span>
                {filters.sport === sportId && (
                  <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
                )}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-2">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
            Статус результата
          </p>
          <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] overflow-hidden divide-y divide-[#E5E5EA] dark:divide-[#38383A]">
            <button
              type="button"
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({ ...prev, status: 'all' }));
              }}
              className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
            >
              <span>Все статусы</span>
              {filters.status === 'all' && (
                <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
              )}
            </button>
            {(Object.keys(HISTORY_STATUS_LABELS) as HistoryStatus[]).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => {
                  triggerHaptic('selection');
                  setFilters((prev) => ({
                    ...prev,
                    status: st as HistoryStatusFilter,
                  }));
                }}
                className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
              >
                <span className={getHistoryStatusColor(st)}>
                  {HISTORY_STATUS_LABELS[st]}
                </span>
                {filters.status === st && (
                  <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
                )}
              </button>
            ))}
          </div>
        </div>
      </BottomSheet>
    </div>
  );
}
