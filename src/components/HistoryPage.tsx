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
  SportId,
} from '../types/analytics';
import {
  computeHistorySummaryStats,
  filterEventHistory,
  filterExpressHistory,
  formatDisplayDate,
  formatRussianEventCount,
  HISTORY_STATUS_LABELS,
  OUTCOME_TYPE_LABELS,
  shiftIsoDate,
  SPORT_LABELS,
} from '../utils/analyticsLogic';
import { BottomSheet } from './ui/BottomSheet';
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
  const initialFilters: HistoryFilters = {
    sport: 'all',
    dateFrom: shiftIsoDate(todayDate, -90),
    dateTo: todayDate,
    status: 'all',
  };

  const [subTab, setSubTab] = useState<HistorySubTab>('expresses');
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

  return (
    <div className="page-enter px-4 py-4 space-y-3.5">
      {/* Заголовок и кнопки */}
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-[22px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
          История
        </h1>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              setFilterSheetOpen(true);
            }}
            aria-label="Открыть фильтры истории"
            className={`min-h-[38px] px-3 rounded-[10px] border inline-flex items-center gap-1.5 text-[13px] font-medium ios-pressable ${
              activeFiltersCount > 0
                ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white border-transparent'
                : 'bg-[#F5F5F7] dark:bg-[#1C1C1E] text-[#111111] dark:text-[#F5F5F7] border-[#E5E5EA] dark:border-[#2C2C2E]'
            }`}
          >
            <IoOptionsOutline className="w-4 h-4" aria-hidden="true" />
            <span>Фильтры{activeFiltersCount > 0 ? ` (${activeFiltersCount})` : ''}</span>
          </button>

          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              onRefresh();
            }}
            aria-label="Обновить историю"
            className="min-h-[38px] min-w-[38px] rounded-[10px] bg-[#F5F5F7] dark:bg-[#1C1C1E] border border-[#E5E5EA] dark:border-[#2C2C2E] inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
          >
            <IoRefresh className="w-[18px] h-[18px]" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Переключатель: Экспрессы / События */}
      <div
        className="grid grid-cols-2 gap-1 p-1 rounded-[10px] bg-[#F5F5F7] dark:bg-[#1C1C1E] border border-[#E5E5EA] dark:border-[#2C2C2E]"
        role="tablist"
        aria-label="Раздел истории"
      >
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'expresses'}
          onClick={() => {
            triggerHaptic('selection');
            setSubTab('expresses');
          }}
          className={`min-h-[32px] px-2 rounded-[7px] text-[13px] font-semibold transition-colors ${
            subTab === 'expresses'
              ? 'bg-white dark:bg-[#2C2C2E] text-[#111111] dark:text-[#F5F5F7] shadow-xs'
              : 'text-[#6E6E73] dark:text-[#8E8E93]'
          }`}
        >
          Экспрессы
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'events'}
          onClick={() => {
            triggerHaptic('selection');
            setSubTab('events');
          }}
          className={`min-h-[32px] px-2 rounded-[7px] text-[13px] font-semibold transition-colors ${
            subTab === 'events'
              ? 'bg-white dark:bg-[#2C2C2E] text-[#111111] dark:text-[#F5F5F7] shadow-xs'
              : 'text-[#6E6E73] dark:text-[#8E8E93]'
          }`}
        >
          События
        </button>
      </div>

      {/* Компактная числовая сводка без выдуманных метрик */}
      <section
        aria-label="Статистика завершённых прогнозов"
        className="py-3 border-b border-[#E5E5EA] dark:border-[#2C2C2E] space-y-2"
      >
        <div className="grid grid-cols-5 text-center">
          <div className="px-1">
            <span className="block text-[16px] font-bold tabular-nums text-[#111111] dark:text-[#F5F5F7]">
              {stats.completedTotal}
            </span>
            <span className="block text-[10.5px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
              Завершено
            </span>
          </div>
          <div className="px-1">
            <span className="block text-[16px] font-bold tabular-nums text-[#1E8E3E] dark:text-[#30D158]">
              {stats.won}
            </span>
            <span className="block text-[10.5px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
              Успешно
            </span>
          </div>
          <div className="px-1">
            <span className="block text-[16px] font-bold tabular-nums text-[#D93025] dark:text-[#FF453A]">
              {stats.lost}
            </span>
            <span className="block text-[10.5px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
              Неусп.
            </span>
          </div>
          <div className="px-1">
            <span className="block text-[16px] font-bold tabular-nums text-[#B25000] dark:text-[#FF9F0A]">
              {stats.refund}
            </span>
            <span className="block text-[10.5px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
              Возврат
            </span>
          </div>
          <div className="px-1">
            <span className="block text-[16px] font-bold tabular-nums text-[#007AFF] dark:text-[#0A84FF]">
              {stats.accuracyPct !== null ? `${stats.accuracyPct}%` : '—'}
            </span>
            <span className="block text-[10.5px] text-[#6E6E73] dark:text-[#8E8E93] truncate">
              Точность
            </span>
          </div>
        </div>

        <div className="space-y-0.5 text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] px-1">
          <p className="tabular-nums">
            Период {formatDisplayDate(filters.dateFrom)} – {formatDisplayDate(filters.dateTo)} ·
            выборка для процента: {stats.decidedTotal}
          </p>
          <p className="tabular-nums">
            Исключены: в ожидании ({stats.pending}), отменено ({stats.cancelled}), возвраты ({stats.refund}).
          </p>
          {isDemoMode && <p>{DEMO_RESULTS_BADGE}</p>}
          {isTruncated && (
            <p>Показаны не все записи за период: статистика рассчитана по загруженной части.</p>
          )}
        </div>
      </section>

      {/* Хронологический список */}
      {subTab === 'expresses' ? (
        filteredExpresses.length === 0 ? (
          <div className="px-4 py-10 text-center space-y-2">
            <p className="text-[15px] text-[#6E6E73] dark:text-[#8E8E93]">
              Экспрессов за выбранный период нет.
            </p>
            <button
              type="button"
              onClick={() => {
                triggerHaptic('selection');
                setFilters(initialFilters);
              }}
              className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
            >
              Сбросить фильтры
            </button>
          </div>
        ) : (
          <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
            {filteredExpresses.map((exp) => (
              <button
                key={exp.id}
                type="button"
                onClick={() => {
                  triggerHaptic('light');
                  setSelectedDetail({ kind: 'express', item: exp });
                }}
                className="w-full text-left py-3 px-1 flex items-center justify-between gap-3 ios-pressable hover:opacity-75 transition-opacity"
              >
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                    <span>
                      {formatDisplayDate(exp.date)} · {formatRussianEventCount(exp.legs.length)}
                    </span>
                    <span className={`inline-flex items-center gap-1.5 font-medium ${getHistoryStatusColor(exp.status)}`}>
                      <span className={`w-1.5 h-1.5 rounded-full ${getHistoryStatusDotClass(exp.status)}`} aria-hidden="true" />
                      {HISTORY_STATUS_LABELS[exp.status]}
                    </span>
                  </div>

                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                      {exp.title}
                    </span>
                    <OddsValue odds={exp.totalOdds} size="md" />
                  </div>

                  <div className="space-y-1 text-[12.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                    {exp.legs.map((leg, idx) => (
                      <div key={idx} className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                        <span className="min-w-0 truncate">
                          {leg.participantA} — {leg.participantB} · {leg.outcomeText}
                        </span>
                        <span className="tabular-nums shrink-0 font-medium text-[#111111] dark:text-[#D1D1D6]">
                          {leg.actualScore}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>

                <IoChevronForward
                  className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0"
                  aria-hidden="true"
                />
              </button>
            ))}
          </div>
        )
      ) : filteredEvents.length === 0 ? (
        <div className="px-4 py-10 text-center space-y-2">
          <p className="text-[15px] text-[#6E6E73] dark:text-[#8E8E93]">
            Записей за выбранный период нет.
          </p>
          <button
            type="button"
            onClick={() => {
              triggerHaptic('selection');
              setFilters(initialFilters);
            }}
            className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
          >
            Сбросить фильтры
          </button>
        </div>
      ) : (
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          {filteredEvents.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                triggerHaptic('light');
                setSelectedDetail({ kind: 'event', item });
              }}
              className="w-full text-left py-3 px-1 flex items-center justify-between gap-3 ios-pressable hover:opacity-75 transition-opacity"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                  <span className="inline-flex items-center gap-1.5 min-w-0">
                    <LeagueLogo
                      logoUrl={item.leagueLogoUrl}
                      sport={item.sport}
                      name={item.tournament}
                      size="xs"
                    />
                    <CountryFlag code={item.countryCode} />
                    <span className="truncate">
                      {formatDisplayDate(item.date)} · {item.tournament}
                    </span>
                  </span>
                  <span className={`inline-flex items-center gap-1.5 font-medium shrink-0 ${getHistoryStatusColor(item.status)}`}>
                    <span className={`w-1.5 h-1.5 rounded-full ${getHistoryStatusDotClass(item.status)}`} aria-hidden="true" />
                    {HISTORY_STATUS_LABELS[item.status]}
                  </span>
                </div>

                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-[14.5px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug">
                    {item.participantA} — {item.participantB}
                  </span>
                  <span className="text-[14px] font-bold tabular-nums text-[#111111] dark:text-[#F5F5F7] shrink-0">
                    {item.actualScore}
                  </span>
                </div>

                <div className="flex items-baseline justify-between gap-2 text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                  <span className="truncate">{item.outcomeText}</span>
                  <OddsValue odds={item.odds} size="sm" />
                </div>
              </div>

              <IoChevronForward
                className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0"
                aria-hidden="true"
              />
            </button>
          ))}
        </div>
      )}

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
          <div className="space-y-4 text-[13.5px]">
            <div className="flex items-center justify-between gap-2">
              <span className={`inline-flex items-center gap-1.5 font-semibold ${getHistoryStatusColor(selectedDetail.item.status)}`}>
                <span className={`w-2 h-2 rounded-full ${getHistoryStatusDotClass(selectedDetail.item.status)}`} aria-hidden="true" />
                {HISTORY_STATUS_LABELS[selectedDetail.item.status]}
              </span>
              <span className="text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">
                Общий кэф <OddsValue odds={selectedDetail.item.totalOdds} size="md" />
              </span>
            </div>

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
                  <div key={idx} className="p-3.5 space-y-2">
                    <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                      <span className="inline-flex items-center gap-1.5 min-w-0">
                        <LeagueLogo
                          logoUrl={leg.leagueLogoUrl}
                          sport={leg.sport}
                          name={leg.tournament}
                          size="xs"
                        />
                        <CountryFlag code={leg.countryCode} />
                        <span className="truncate">{leg.tournament}</span>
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
                        Итог прогноза: {leg.outcomeText}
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
          <div className="space-y-4 text-[13.5px]">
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
                  {SPORT_LABELS[selectedDetail.item.sport]} · {selectedDetail.item.tournament}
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
