import {
  IoCalendarOutline,
  IoChevronBack,
  IoChevronForward,
  IoRefresh,
} from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { triggerHaptic } from '../services/telegram';
import { ExpressPrediction, UserSettings } from '../types/analytics';
import {
  formatDayHeading,
  getExpressesByDate,
  shiftIsoDate,
} from '../utils/analyticsLogic';
import { ExpressCard } from './ui/ExpressCard';

interface TodayPageProps {
  expresses: ExpressPrediction[];
  selectedDate: string;
  todayDate: string;
  settings: UserSettings;
  onChangeDate: (nextDate: string) => void;
  onSelectExpress: (expressId: string) => void;
  onSelectMatch: (matchId: string) => void;
  onRefresh: () => void;
  /** Идёт загрузка экспрессов за выбранную дату. */
  isLoadingExpresses?: boolean;
  /** Ошибка загрузки экспрессов за выбранную дату. */
  expressesError?: string | null;
}

export function TodayPage({
  expresses,
  selectedDate,
  todayDate,
  settings,
  onChangeDate,
  onSelectExpress,
  onSelectMatch,
  onRefresh,
  isLoadingExpresses = false,
  expressesError = null,
}: TodayPageProps) {
  const dayExpresses = getExpressesByDate(expresses, selectedDate, {
    enabledSports: settings.selectedSports,
    enabledCompetitionIds: settings.selectedCompetitionIds,
    todayDate,
  });

  const quickDates = [
    { label: 'Вчера', date: shiftIsoDate(todayDate, -1) },
    { label: 'Сегодня', date: todayDate },
    { label: 'Завтра', date: shiftIsoDate(todayDate, 1) },
  ];

  const handleDateChange = (nextDate: string) => {
    triggerHaptic('selection');
    onChangeDate(nextDate);
  };

  return (
    <div className="page-enter px-4 py-4 space-y-5">
      {/* Шапка дня без рамок и фонов */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <h1 className="text-[22px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7] leading-tight">
            {formatDayHeading(selectedDate, todayDate)}
          </h1>
          <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            {settings.dataMode === 'demo' || dayExpresses.some((e) => e.isDemo)
              ? DEMO_DATA_BADGE
              : 'Актуальные прогнозы'}
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            onRefresh();
          }}
          aria-label="Обновить данные"
          className="min-h-[38px] min-w-[38px] inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] ios-pressable shrink-0"
        >
          <IoRefresh className="w-[18px] h-[18px]" aria-hidden="true" />
        </button>
      </div>

      {/* Переключатель даты без рамок */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => handleDateChange(shiftIsoDate(selectedDate, -1))}
          aria-label="Предыдущий день"
          className="min-h-[38px] min-w-[38px] inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] ios-pressable shrink-0"
        >
          <IoChevronBack className="w-4 h-4" aria-hidden="true" />
        </button>

        <div
          className="flex-1 flex items-center justify-center gap-4 py-1"
          role="tablist"
          aria-label="Быстрый выбор даты"
        >
          {quickDates.map((item) => {
            const active = selectedDate === item.date;
            return (
              <button
                key={item.label}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => handleDateChange(item.date)}
                className={`text-[13px] font-medium transition-colors whitespace-nowrap ${
                  active
                    ? 'text-[#007AFF] dark:text-[#0A84FF] font-semibold underline underline-offset-4'
                    : 'text-[#6E6E73] dark:text-[#8E8E93]'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={() => handleDateChange(shiftIsoDate(selectedDate, 1))}
          aria-label="Следующий день"
          className="min-h-[38px] min-w-[38px] inline-flex items-center justify-center text-[#007AFF] dark:text-[#0A84FF] ios-pressable shrink-0"
        >
          <IoChevronForward className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>

      {/* Экспрессы дня с вертикальным отступом 24px (space-y-6) */}
      {isLoadingExpresses ? (
        <div className="py-10 text-center text-[14px] text-[#6E6E73] dark:text-[#8E8E93]" role="status">
          Загрузка отчётов…
        </div>
      ) : expressesError ? (
        <div className="px-4 py-10 text-center space-y-2" role="alert">
          <p className="text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7]">
            {expressesError}
          </p>
          <button
            type="button"
            onClick={onRefresh}
            className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
          >
            Повторить
          </button>
        </div>
      ) : dayExpresses.length === 0 ? (
        <div className="px-4 py-10 text-center space-y-2">
          <IoCalendarOutline
            className="w-7 h-7 mx-auto text-[#8E8E93]"
            aria-hidden="true"
          />
          <p className="text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7]">
            На выбранную дату экспрессов нет.
          </p>
          {selectedDate !== todayDate && (
            <button
              type="button"
              onClick={() => handleDateChange(todayDate)}
              className="min-h-[40px] px-3 text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF]"
            >
              Вернуться к сегодняшней дате
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-6">
          {dayExpresses.map((express) => (
            <ExpressCard
              key={express.id}
              express={express}
              timezone={settings.timezone}
              onSelectExpress={onSelectExpress}
              onSelectMatch={onSelectMatch}
            />
          ))}
        </div>
      )}
    </div>
  );
}
