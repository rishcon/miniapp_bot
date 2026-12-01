import { useEffect, useMemo, useState } from 'react';
import { IoCalendarOutline, IoChevronBack, IoChevronForward, IoRefresh } from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { triggerHaptic } from '../services/telegram';
import { ExpressLeg, ExpressPrediction, UserSettings } from '../types/analytics';
import {
  formatTimeInTimezone,
  getExpressesByDate,
  getNextScheduledCheck,
  shiftIsoDate,
} from '../utils/analyticsLogic';
import { ExpressCard } from './ui/ExpressCard';
import { LargeTitle } from './ui/LargeTitle';
import { Segmented } from './ui/Segmented';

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

/** Текущее время, обновляемое раз в 30 секунд (обратный отсчёт до матча). */
function useNow(intervalMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}

function dayTitle(date: string, today: string): string {
  if (date === today) return 'Сегодня';
  if (date === shiftIsoDate(today, -1)) return 'Вчера';
  if (date === shiftIsoDate(today, 1)) return 'Завтра';
  const [y, m, d] = date.split('-').map(Number);
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', timeZone: 'UTC' }).format(
    new Date(Date.UTC(y, m - 1, d)),
  );
}

function dayLine(date: string): string {
  const [y, m, d] = date.split('-').map(Number);
  const s = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' }).format(
    new Date(Date.UTC(y, m - 1, d)),
  );
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function formatCountdown(ms: number): string {
  const min = Math.max(0, Math.round(ms / 60_000));
  if (min < 1) return 'сейчас';
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h === 0) return `через ${m} мин`;
  if (h >= 24) return `через ${Math.floor(h / 24)} д ${h % 24} ч`;
  return m ? `через ${h} ч ${m} мин` : `через ${h} ч`;
}

type LegState = 'won' | 'lost' | 'live' | 'pending' | 'other';

function legState(leg: ExpressLeg, now: Date): LegState {
  const s = leg.result?.status;
  if (s === 'won' || s === 'lost') return s;
  if (s === 'refund' || s === 'cancelled' || leg.status === 'cancelled') return 'other';
  if (s === 'live' || Date.parse(leg.startTimeIso) <= now.getTime()) return 'live';
  return 'pending';
}

/** Сводка дня: сколько событий прошло/идёт/ждёт, ближайший матч и повторная проверка. */
export function DaySummary({
  expresses,
  timezone,
  onSelectMatch,
}: {
  expresses: ExpressPrediction[];
  timezone: string;
  onSelectMatch: (matchId: string) => void;
}) {
  const now = useNow();
  const { counts, next, check } = useMemo(() => {
    const legs = new Map<string, ExpressLeg>();
    for (const e of expresses) for (const l of e.legs) legs.set(l.matchId, l);
    const c = { won: 0, lost: 0, live: 0, pending: 0, other: 0 };
    let nextLeg: ExpressLeg | null = null;
    for (const l of legs.values()) {
      const st = legState(l, now);
      c[st] += 1;
      if (st === 'pending' && (!nextLeg || Date.parse(l.startTimeIso) < Date.parse(nextLeg.startTimeIso))) nextLeg = l;
    }
    const checks = expresses
      .map((e) => getNextScheduledCheck(e))
      .filter((x): x is string => Boolean(x) && Date.parse(x as string) > now.getTime())
      .sort((a, b) => Date.parse(a) - Date.parse(b));
    return { counts: c, next: nextLeg, check: checks[0] ?? null };
  }, [expresses, now]);

  const stats: Array<{ key: string; label: string; value: number; dot: string }> = [
    { key: 'won', label: 'Прошло', value: counts.won, dot: 'bg-[#157A36] dark:bg-[#30D158]' },
    { key: 'lost', label: 'Не прошло', value: counts.lost, dot: 'bg-[#E5352B] dark:bg-[#FF453A]' },
    { key: 'live', label: 'Идёт', value: counts.live, dot: 'bg-[#F5B300]' },
    { key: 'pending', label: 'Ждёт', value: counts.pending, dot: 'bg-[#C7C7CC] dark:bg-[#48484A]' },
  ];

  return (
    <section aria-label="Сводка дня" className="space-y-3">
      <div className="grid grid-cols-4">
        {stats.map((s) => (
          <div key={s.key} className="min-w-0">
            <div
              className={`text-[22px] font-semibold tabular-nums leading-none tracking-tight value-transition ${
                s.value ? 'text-[#111111] dark:text-[#F5F5F7]' : 'text-[#C7C7CC] dark:text-[#48484A]'
              }`}
            >
              {s.value}
            </div>
            <div className="mt-1.5 inline-flex items-center gap-1.5 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
              <span className={`w-1.5 h-1.5 rounded-full ${s.dot}`} aria-hidden="true" />
              {s.label}
            </div>
          </div>
        ))}
      </div>

      {(next || check) && (
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-y border-[#E5E5EA] dark:border-[#2C2C2E]">
          {next && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onSelectMatch(next.matchId);
              }}
              className="w-full py-2.5 flex items-center justify-between gap-3 text-left pressable"
            >
              <span className="min-w-0">
                <span className="block text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">Ближайший матч</span>
                <span className="block text-[14px] font-medium text-[#111111] dark:text-[#F5F5F7] truncate">
                  {next.participantA} — {next.participantB}
                </span>
              </span>
              <span className="shrink-0 text-right">
                <span className="block text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7] tabular-nums">
                  {formatCountdown(Date.parse(next.startTimeIso) - now.getTime())}
                </span>
                <span className="block text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                  {formatTimeInTimezone(next.startTimeIso, timezone)}
                </span>
              </span>
            </button>
          )}
          {check && (
            <div className="py-2.5 flex items-center justify-between gap-3">
              <span className="text-[14px] text-[#111111] dark:text-[#F5F5F7]">Повторная проверка</span>
              <span className="text-[14px] tabular-nums text-[#6E6E73] dark:text-[#8E8E93]">
                в {formatTimeInTimezone(check, timezone)}
              </span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function ExpressSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true" aria-label="Загрузка">
      {[0, 1].map((i) => (
        <div key={i} className="space-y-3 pb-5">
          <div className="flex justify-between">
            <div className="skeleton h-5 w-32" />
            <div className="skeleton h-6 w-14" />
          </div>
          {[0, 1, 2].map((r) => (
            <div key={r} className="space-y-2 py-2">
              <div className="skeleton h-3 w-40" />
              <div className="skeleton h-4 w-56" />
              <div className="skeleton h-3.5 w-28" />
            </div>
          ))}
        </div>
      ))}
    </div>
  );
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

  const quick = [
    { id: shiftIsoDate(todayDate, -1), label: 'Вчера' },
    { id: todayDate, label: 'Сегодня' },
    { id: shiftIsoDate(todayDate, 1), label: 'Завтра' },
  ] as const;
  const quickValue = quick.some((q) => q.id === selectedDate) ? selectedDate : null;

  const changeDate = (next: string) => {
    triggerHaptic('selection');
    onChangeDate(next);
  };
  const isDemo = settings.dataMode === 'demo' || dayExpresses.some((e) => e.isDemo);

  const refreshButton = (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light');
        onRefresh();
      }}
      aria-label="Обновить данные"
      className="w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
    >
      <IoRefresh className="w-[19px] h-[19px]" aria-hidden="true" />
    </button>
  );

  return (
    <div className="px-4 pt-3 pb-4 space-y-5">
      <LargeTitle
        title={dayTitle(selectedDate, todayDate)}
        subtitle={
          <>
            {dayLine(selectedDate)}
            {isDemo && <span> · {DEMO_DATA_BADGE}</span>}
          </>
        }
        actions={refreshButton}
      />

      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => changeDate(shiftIsoDate(selectedDate, -1))}
          aria-label="Предыдущий день"
          className="w-8 h-8 shrink-0 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
        >
          <IoChevronBack className="w-[18px] h-[18px]" aria-hidden="true" />
        </button>
        <Segmented
          options={quick}
          value={quickValue}
          onChange={(d) => onChangeDate(d)}
          label="Выбор дня"
          className="flex-1"
        />
        <button
          type="button"
          onClick={() => changeDate(shiftIsoDate(selectedDate, 1))}
          aria-label="Следующий день"
          className="w-8 h-8 shrink-0 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
        >
          <IoChevronForward className="w-[18px] h-[18px]" aria-hidden="true" />
        </button>
      </div>

      <div key={selectedDate} className="tab-enter space-y-6">
        {isLoadingExpresses ? (
          <ExpressSkeleton />
        ) : expressesError ? (
          <div className="py-12 text-center space-y-2" role="alert">
            <p className="text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7]">{expressesError}</p>
            <button type="button" onClick={onRefresh} className="min-h-[40px] px-3 text-[15px] text-[#007AFF] dark:text-[#0A84FF]">
              Повторить
            </button>
          </div>
        ) : dayExpresses.length === 0 ? (
          <div className="py-14 text-center space-y-2">
            <IoCalendarOutline className="w-8 h-8 mx-auto text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
            <p className="text-[17px] font-semibold text-[#111111] dark:text-[#F5F5F7]">Экспрессов нет</p>
            <p className="text-[14px] text-[#6E6E73] dark:text-[#8E8E93] max-w-[260px] mx-auto">
              На этот день рынок не дал событий по правилам отбора.
            </p>
            {selectedDate !== todayDate && (
              <button
                type="button"
                onClick={() => changeDate(todayDate)}
                className="min-h-[40px] px-3 text-[15px] text-[#007AFF] dark:text-[#0A84FF]"
              >
                К сегодняшнему дню
              </button>
            )}
          </div>
        ) : (
          <>
            <DaySummary expresses={dayExpresses} timezone={settings.timezone} onSelectMatch={onSelectMatch} />
            <div className="space-y-7 stagger">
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
          </>
        )}
      </div>
    </div>
  );
}
