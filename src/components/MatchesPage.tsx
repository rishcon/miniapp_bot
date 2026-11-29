import { useMemo, useState } from 'react';
import {
  IoCheckmark,
  IoOptionsOutline,
  IoRefresh,
} from 'react-icons/io5';
import { triggerHaptic } from '../services/telegram';
import { MatchFilters, MatchItem, SportId, UserSettings } from '../types/analytics';
import {
  filterMatches,
  formatDisplayDate,
  groupMatchesByTournament,
  isAllowedCatalogMatch,
  SPORT_LABELS,
} from '../utils/analyticsLogic';
import { BottomSheet } from './ui/BottomSheet';
import { MatchRow } from './ui/MatchRow';
import { CountryFlag, LeagueLogo, SportIcon } from './ui/SportPrimitives';

interface MatchesPageProps {
  matches: MatchItem[];
  settings: UserSettings;
  onSelectMatch: (matchId: string) => void;
  onRefresh: () => void;
}

const SPORT_TABS: Array<{ id: SportId | 'all'; label: string }> = [
  { id: 'all', label: 'Все' },
  { id: 'football', label: 'Футбол' },
  { id: 'hockey', label: 'Хоккей' },
  { id: 'volleyball', label: 'Волейбол' },
  { id: 'basketball', label: 'Баскетбол' },
  { id: 'tennis', label: 'Теннис' },
];

export function MatchesPage({
  matches,
  settings,
  onSelectMatch,
  onRefresh,
}: MatchesPageProps) {
  const [filters, setFilters] = useState<MatchFilters>({
    sport: 'all',
    competitionId: 'all',
    date: 'all',
  });
  const [filterSheetOpen, setFilterSheetOpen] = useState(false);

  const allowedMatches = useMemo(
    () => matches.filter(isAllowedCatalogMatch),
    [matches],
  );

  const dates = useMemo(
    () => Array.from(new Set(allowedMatches.map((m) => m.date))).sort(),
    [allowedMatches],
  );

  const tournaments = useMemo(() => {
    const base =
      filters.sport === 'all'
        ? allowedMatches
        : allowedMatches.filter((m) => m.sport === filters.sport);
    const byId = new Map<string, string>();
    for (const m of base) byId.set(m.competitionId, m.tournament);
    return Array.from(byId, ([id, name]) => ({ id, name })).sort((a, b) =>
      a.name.localeCompare(b.name, 'ru'),
    );
  }, [allowedMatches, filters.sport]);

  const filteredMatches = useMemo(
    () =>
      filterMatches(
        allowedMatches,
        filters,
        settings.selectedSports,
        settings.selectedCompetitionIds,
      ),
    [allowedMatches, filters, settings.selectedSports, settings.selectedCompetitionIds],
  );

  const tournamentGroups = useMemo(
    () => groupMatchesByTournament(filteredMatches),
    [filteredMatches],
  );

  const activeFiltersCount =
    (filters.date !== 'all' ? 1 : 0) + (filters.competitionId !== 'all' ? 1 : 0);

  const filterSummaryText = [
    filters.date === 'all' ? 'Все даты' : formatDisplayDate(filters.date),
    filters.competitionId === 'all'
      ? 'Все турниры'
      : (tournaments.find((t) => t.id === filters.competitionId)?.name ?? 'Турнир'),
  ].join(' · ');

  return (
    <div className="page-enter px-4 py-4 space-y-4">
      {/* Заголовок и кнопки действий (без рамок) */}
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-[22px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
          Матчи
        </h1>

        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              setFilterSheetOpen(true);
            }}
            aria-label="Открыть фильтры турниров и дат"
            className={`min-h-[38px] px-1 inline-flex items-center gap-1.5 text-[13px] font-medium ios-pressable ${
              activeFiltersCount > 0
                ? 'text-[#007AFF] dark:text-[#0A84FF] font-semibold'
                : 'text-[#111111] dark:text-[#F5F5F7]'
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
            aria-label="Обновить список матчей"
            className="min-h-[38px] min-w-[38px] inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
          >
            <IoRefresh className="w-[18px] h-[18px]" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Горизонтальное переключение видов спорта (без рамок и фонов) */}
      <div
        className="flex items-center gap-3 overflow-x-auto no-scrollbar pb-0.5"
        role="tablist"
        aria-label="Вид спорта"
      >
        {SPORT_TABS.map((tab) => {
          const active = filters.sport === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({
                  ...prev,
                  sport: tab.id,
                  competitionId: 'all',
                }));
              }}
              className={`min-h-[32px] text-[13px] font-medium whitespace-nowrap shrink-0 inline-flex items-center gap-1.5 transition-colors ios-pressable ${
                active
                  ? 'text-[#007AFF] dark:text-[#0A84FF] font-semibold underline underline-offset-4'
                  : 'text-[#6E6E73] dark:text-[#8E8E93]'
              }`}
            >
              <SportIcon sport={tab.id} className="w-4 h-4 shrink-0" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Компактная строка выбранных фильтров (без рамок) */}
      <button
        type="button"
        onClick={() => {
          triggerHaptic('light');
          setFilterSheetOpen(true);
        }}
        className="w-full py-1.5 flex items-center justify-between gap-2 text-[13px] ios-pressable"
      >
        <span className="text-[#6E6E73] dark:text-[#8E8E93] truncate">
          {filterSummaryText}
        </span>
        <span className="text-[#007AFF] dark:text-[#0A84FF] font-medium shrink-0">
          Изменить
        </span>
      </button>

      {/* Списки матчей, сгруппированные по чемпионатам (полностью плоские без карточек) */}
      {tournamentGroups.length === 0 ? (
        <div className="px-4 py-10 text-center space-y-2">
          <p className="text-[15px] text-[#6E6E73] dark:text-[#8E8E93]">
            Матчи по выбранным фильтрам не найдены.
          </p>
          <button
            type="button"
            onClick={() => {
              triggerHaptic('selection');
              setFilters({ sport: 'all', competitionId: 'all', date: 'all' });
            }}
            className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
          >
            Сбросить фильтры
          </button>
        </div>
      ) : (
        <div className="space-y-6">
          {tournamentGroups.map((group) => (
            <section
              key={group.competitionId}
              className="space-y-2"
            >
              <div className="px-1 py-1 flex items-center justify-between gap-2">
                <h2 className="text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93] flex items-center gap-2 min-w-0">
                  <LeagueLogo
                    logoUrl={group.leagueLogoUrl}
                    sport={group.sport}
                    name={group.tournament}
                    size="xs"
                  />
                  <CountryFlag country={group.country} code={group.countryCode} />
                  <span className="truncate">
                    {SPORT_LABELS[group.sport]} · {group.tournament}
                  </span>
                </h2>
                <span className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums shrink-0">
                  {group.matches.length}
                </span>
              </div>

              <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                {group.matches.map((match) => (
                  <MatchRow
                    key={match.id}
                    match={match}
                    timezone={settings.timezone}
                    showDate={filters.date === 'all'}
                    onSelect={onSelectMatch}
                  />
                ))}
              </div>
            </section>
          ))}
        </div>
      )}

      {/* Нижняя панель фильтров */}
      <BottomSheet
        open={filterSheetOpen}
        title="Фильтры матчей"
        onClose={() => setFilterSheetOpen(false)}
        onReset={() => {
          triggerHaptic('selection');
          setFilters((prev) => ({ ...prev, date: 'all', competitionId: 'all' }));
        }}
        onApply={() => {
          triggerHaptic('light');
          setFilterSheetOpen(false);
        }}
      >
        <div className="space-y-2">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
            Дата
          </p>
          <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] overflow-hidden divide-y divide-[#E5E5EA] dark:divide-[#38383A]">
            <button
              type="button"
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({ ...prev, date: 'all' }));
              }}
              className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
            >
              <span>Все даты</span>
              {filters.date === 'all' && (
                <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
              )}
            </button>
            {dates.map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => {
                  triggerHaptic('selection');
                  setFilters((prev) => ({ ...prev, date: d }));
                }}
                className="w-full px-4 py-3 flex items-center justify-between text-[15px] tabular-nums text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
              >
                <span>{formatDisplayDate(d)}</span>
                {filters.date === d && (
                  <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
                )}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-2">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
            Турнир
          </p>
          <div className="rounded-[12px] bg-[#F5F5F7] dark:bg-[#2C2C2E] overflow-hidden divide-y divide-[#E5E5EA] dark:divide-[#38383A]">
            <button
              type="button"
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({ ...prev, competitionId: 'all' }));
              }}
              className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px]"
            >
              <span>Все турниры</span>
              {filters.competitionId === 'all' && (
                <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
              )}
            </button>
            {tournaments.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  triggerHaptic('selection');
                  setFilters((prev) => ({ ...prev, competitionId: t.id }));
                }}
                className="w-full px-4 py-3 flex items-center justify-between text-[15px] text-[#111111] dark:text-[#F5F5F7] min-h-[46px] text-left"
              >
                <span className="truncate pr-2">{t.name}</span>
                {filters.competitionId === t.id && (
                  <IoCheckmark className="w-4 h-4 text-[#007AFF] dark:text-[#0A84FF] shrink-0" aria-hidden="true" />
                )}
              </button>
            ))}
          </div>
        </div>
      </BottomSheet>
    </div>
  );
}
