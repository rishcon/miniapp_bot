import { useEffect, useMemo, useRef, useState } from 'react';
import { IoCheckmark, IoClose, IoCloseCircle, IoOptionsOutline, IoRefresh, IoSearch } from 'react-icons/io5';
import { triggerHaptic } from '../services/telegram';
import { MatchFilters, MatchItem, SportId, UserSettings } from '../types/analytics';
import {
  filterMatches,
  groupMatchesByTournament,
  isAllowedCatalogMatch,
  searchMatches,
  shiftIsoDate,
  SPORT_LABELS,
} from '../utils/analyticsLogic';
import { BottomSheet } from './ui/BottomSheet';
import { LargeTitle } from './ui/LargeTitle';
import { Segmented } from './ui/Segmented';
import { CARD, CARD_DIVIDE } from './ui/ExpressCard';
import { MatchRow } from './ui/MatchRow';
import { CountryFlag, LeagueLogo, SportIcon } from './ui/SportPrimitives';

interface MatchesPageProps {
  matches: MatchItem[];
  settings: UserSettings;
  onSelectMatch: (matchId: string) => void;
  onRefresh: () => void;
  /** Текущий игровой день (06:00–06:00), YYYY-MM-DD. */
  todayDate: string;
}

/** Окно, из которого строятся прогнозы: результаты вчера, матчи сегодня и завтра. */
const DAY_TABS: Array<{ offset: number; label: string }> = [
  { offset: -1, label: 'Вчера' },
  { offset: 0, label: 'Сегодня' },
  { offset: 1, label: 'Завтра' },
];

function plural(n: number, one: string, few: string, many: string): string {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

const GENDER_OPTIONS = [
  { id: 'all', label: 'Все' },
  { id: 'men', label: 'Мужчины' },
  { id: 'women', label: 'Женщины' },
] as const;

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
  todayDate,
}: MatchesPageProps) {
  const [filters, setFilters] = useState<MatchFilters>({
    sport: 'all',
    competitionId: 'all',
    date: todayDate,
    gender: 'all',
  });

  // В 06:00 «завтра» становится «сегодня»: выбранный день сдвигается вместе с календарём
  const prevToday = useRef(todayDate);
  useEffect(() => {
    if (prevToday.current === todayDate) return;
    const offset = DAY_TABS.find((t) => shiftIsoDate(prevToday.current, t.offset) === filters.date)?.offset ?? 0;
    prevToday.current = todayDate;
    setFilters((prev) => ({ ...prev, date: shiftIsoDate(todayDate, offset) }));
  }, [todayDate, filters.date]);
  const [filterSheetOpen, setFilterSheetOpen] = useState(false);

  const allowedMatches = useMemo(
    () => matches.filter(isAllowedCatalogMatch),
    [matches],
  );

  // Виды спорта без матчей в выбранный день не показываются (например, теннис в межсезонье)
  const sportsOnDay = useMemo(
    () => new Set(allowedMatches.filter((m) => m.date === filters.date).map((m) => m.sport)),
    [allowedMatches, filters.date],
  );

  const tournaments = useMemo(() => {
    const base = allowedMatches.filter(
      (m) =>
        m.date === filters.date &&
        (filters.sport === 'all' || m.sport === filters.sport) &&
        (!filters.gender || filters.gender === 'all' || m.gender === filters.gender),
    );
    const byId = new Map<string, string>();
    for (const m of base) byId.set(m.competitionId, m.tournament);
    return Array.from(byId, ([id, name]) => ({ id, name })).sort((a, b) =>
      a.name.localeCompare(b.name, 'ru'),
    );
  }, [allowedMatches, filters.sport, filters.date, filters.gender]);

  const [query, setQuery] = useState('');
  const searching = query.trim().length >= 2;
  const dayWindow = useMemo(() => DAY_TABS.map((t) => shiftIsoDate(todayDate, t.offset)), [todayDate]);

  const filteredMatches = useMemo(() => {
    if (!searching) {
      return filterMatches(allowedMatches, filters, settings.selectedSports, settings.selectedCompetitionIds);
    }
    // Поиск — по всем трём дням, с учётом вида спорта, пола и выбранного турнира
    return searchMatches(
      filterMatches(allowedMatches, { ...filters, date: 'all' }, settings.selectedSports, settings.selectedCompetitionIds)
        .filter((m) => dayWindow.includes(m.date)),
      query,
    );
  }, [allowedMatches, filters, settings.selectedSports, settings.selectedCompetitionIds, searching, query, dayWindow]);

  const dayOptions = useMemo(
    () => DAY_TABS.map((t) => ({ id: shiftIsoDate(todayDate, t.offset), label: t.label })),
    [todayDate],
  );

  const tournamentGroups = useMemo(
    () => groupMatchesByTournament(filteredMatches),
    [filteredMatches],
  );

  const activeFiltersCount =
    (filters.competitionId !== 'all' ? 1 : 0) + (filters.gender && filters.gender !== 'all' ? 1 : 0);

  const genderText = filters.gender === 'men' ? 'Мужчины' : filters.gender === 'women' ? 'Женщины' : null;

  return (
    <div className="px-4 pt-3 pb-4 space-y-4">
      <LargeTitle
        title="Матчи"
        subtitle={`${filteredMatches.length} ${plural(filteredMatches.length, 'матч', 'матча', 'матчей')}${
          searching ? ' · поиск за 3 дня' : ''
        }`}
        actions={
          <>
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                setFilterSheetOpen(true);
              }}
              aria-label="Фильтры"
              className="relative w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoOptionsOutline className="w-[20px] h-[20px]" aria-hidden="true" />
              {activeFiltersCount > 0 && (
                <span className="absolute top-0.5 right-0.5 min-w-[16px] h-4 px-1 rounded-full bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[10px] font-semibold leading-4 text-center">
                  {activeFiltersCount}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onRefresh();
              }}
              aria-label="Обновить список матчей"
              className="w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoRefresh className="w-[19px] h-[19px]" aria-hidden="true" />
            </button>
          </>
        }
      />

      {/* Поиск в стиле iOS */}
      <div className="flex items-center gap-2">
        <label className="flex-1 flex items-center gap-2 h-9 px-2.5 rounded-[10px] bg-[#7676801F] dark:bg-[#7676803D]">
          <IoSearch className="w-[17px] h-[17px] text-[#8E8E93] shrink-0" aria-hidden="true" />
          <input
            type="search"
            inputMode="search"
            enterKeyHint="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Команда, игрок или турнир"
            aria-label="Поиск матчей"
            className="flex-1 min-w-0 bg-transparent outline-none text-[16px] text-[#111111] dark:text-[#F5F5F7] placeholder:text-[#8E8E93] [&::-webkit-search-cancel-button]:hidden"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="Очистить поиск"
              className="shrink-0 text-[#8E8E93] pressable"
            >
              <IoCloseCircle className="w-[18px] h-[18px]" aria-hidden="true" />
            </button>
          )}
        </label>
        {query && (
          <button
            type="button"
            onClick={() => setQuery('')}
            className="shrink-0 text-[16px] text-[#007AFF] dark:text-[#0A84FF] tab-enter"
          >
            Отменить
          </button>
        )}
      </div>

      {!searching && (
        <Segmented
          options={dayOptions}
          value={filters.date}
          onChange={(day) => setFilters((prev) => ({ ...prev, date: day, competitionId: 'all' }))}
          label="День"
        />
      )}

      {/* Виды спорта — «таблетки» с горизонтальной прокруткой */}
      <div className="-mx-4 px-4 flex items-center gap-2 overflow-x-auto no-scrollbar" role="tablist" aria-label="Вид спорта">
        {SPORT_TABS.filter((tab) => tab.id === 'all' || tab.id === filters.sport || sportsOnDay.has(tab.id)).map((tab) => {
          const active = filters.sport === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                triggerHaptic('selection');
                setFilters((prev) => ({ ...prev, sport: tab.id, competitionId: 'all' }));
              }}
              className={`h-8 px-3 rounded-full text-[13px] font-medium whitespace-nowrap shrink-0 inline-flex items-center gap-1.5 transition-colors duration-200 pressable ${
                active
                  ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white'
                  : 'bg-[#7676801F] dark:bg-[#7676803D] text-[#111111] dark:text-[#F5F5F7]'
              }`}
            >
              {tab.id !== 'all' && <SportIcon sport={tab.id} className="w-[15px] h-[15px] shrink-0" />}
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Активные фильтры — снимаются одним нажатием */}
      {activeFiltersCount > 0 && (
        <div className="flex flex-wrap gap-2">
          {filters.competitionId !== 'all' && (
            <button
              type="button"
              onClick={() => setFilters((prev) => ({ ...prev, competitionId: 'all' }))}
              className="h-7 pl-3 pr-2 rounded-full text-[12.5px] inline-flex items-center gap-1 bg-[#007AFF]/10 dark:bg-[#0A84FF]/20 text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              {tournaments.find((t) => t.id === filters.competitionId)?.name ?? 'Турнир'}
              <IoClose className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {genderText && (
            <button
              type="button"
              onClick={() => setFilters((prev) => ({ ...prev, gender: 'all' }))}
              className="h-7 pl-3 pr-2 rounded-full text-[12.5px] inline-flex items-center gap-1 bg-[#007AFF]/10 dark:bg-[#0A84FF]/20 text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              {genderText}
              <IoClose className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      )}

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
              setFilters((prev) => ({ ...prev, sport: 'all', competitionId: 'all' }));
            }}
            className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
          >
            Сбросить фильтры
          </button>
        </div>
      ) : (
        <div key={`${filters.date}-${filters.sport}`} className="space-y-5 stagger">
          {tournamentGroups.map((group) => (
            <section key={group.competitionId} className="space-y-2">
              <h2 className="px-1 text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7] flex items-center gap-2 min-w-0">
                <LeagueLogo logoUrl={group.leagueLogoUrl} sport={group.sport} name={group.tournament} size="xs" />
                <CountryFlag country={group.country} code={group.countryCode} />
                <span className="truncate" title={SPORT_LABELS[group.sport]}>
                  {group.tournament}
                </span>
                <span className="ml-auto pl-2 text-[13px] font-normal text-[#8E8E93] tabular-nums shrink-0">{group.matches.length}</span>
              </h2>
              <div className={`${CARD} ${CARD_DIVIDE}`}>
                {group.matches.map((match) => (
                  <MatchRow
                    key={match.id}
                    match={match}
                    timezone={settings.timezone}
                    showDate={searching}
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
        title="Фильтры"
        onClose={() => setFilterSheetOpen(false)}
        onReset={() => {
          triggerHaptic('selection');
          setFilters((prev) => ({ ...prev, competitionId: 'all', gender: 'all' }));
        }}
        onApply={() => {
          triggerHaptic('light');
          setFilterSheetOpen(false);
        }}
      >
        <div className="space-y-2 mb-5">
          <p className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">Пол</p>
          <Segmented
            options={GENDER_OPTIONS}
            value={filters.gender ?? 'all'}
            onChange={(g) => setFilters((prev) => ({ ...prev, gender: g, competitionId: 'all' }))}
            label="Пол"
          />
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
