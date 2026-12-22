import { useEffect, useMemo, useState } from 'react';
import { IoAdd, IoCalendarOutline, IoChevronBack, IoChevronForward, IoRefresh } from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { triggerHaptic } from '../services/telegram';
import { CustomExpressParams, ExpressLeg, ExpressPrediction, LegResultStatus, UserSettings } from '../types/analytics';
import {
  formatTimeInTimezone,
  getExpressesByDate,
  shiftIsoDate,
} from '../utils/analyticsLogic';
import { CustomExpressSheet } from './CustomExpressSheet';
import { CARD, CARD_DIVIDE, ExpressCard } from './ui/ExpressCard';
import { LargeTitle } from './ui/LargeTitle';
import { Segmented } from './ui/Segmented';

const ODDS_HINT_AFTER_MIN = 15;

function formatAgo(minutes: number): string {
  if (minutes < 60) return `${minutes} мин назад`;
  const h = Math.floor(minutes / 60);
  if (h < 24) return `${h} ч назад`;
  return 'больше суток назад';
}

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
  /** «Собрать свой экспресс»: ошибка — исключение с понятным текстом. */
  onBuildCustom?: (params: CustomExpressParams) => Promise<void>;
  onDeleteExpress?: (expressId: string) => Promise<void>;
  onReplaceLeg?: (expressId: string, matchId: string, option?: string) => Promise<void>;
  /** «Обновить»: свежие кэфы трёх контор по матчам экспрессов дня и пересчёт общего кэфа; возвращает итог. */
  onRefreshOdds?: (date: string) => Promise<string>;
  /** Виды спорта с предстоящими матчами (для своего экспресса). */
  customSports?: UserSettings['selectedSports'];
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

/** Сводка дня одной строкой (только ненулевые) и ближайший матч с обратным отсчётом. */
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
  const { counts, next } = useMemo(() => {
    const legs = new Map<string, ExpressLeg>();
    for (const e of expresses) for (const l of e.legs) legs.set(l.matchId, l);
    const c = { won: 0, lost: 0, live: 0, pending: 0, other: 0 };
    let nextLeg: ExpressLeg | null = null;
    for (const l of legs.values()) {
      const st = legState(l, now);
      c[st] += 1;
      if (st === 'pending' && (!nextLeg || Date.parse(l.startTimeIso) < Date.parse(nextLeg.startTimeIso))) nextLeg = l;
    }
    return { counts: c, next: nextLeg };
  }, [expresses, now]);

  const parts: Array<{ key: LegResultStatus; text: string }> = [];
  if (counts.won) parts.push({ key: 'won', text: `${counts.won} прошло` });
  if (counts.lost) parts.push({ key: 'lost', text: `${counts.lost} не прошло` });
  if (counts.live) parts.push({ key: 'live', text: `${counts.live} ${counts.live > 1 ? 'идут' : 'идёт'}` });
  if (counts.pending) parts.push({ key: 'pending', text: `${counts.pending} ${counts.pending > 1 ? 'ждут' : 'ждёт'}` });

  if (parts.length === 0 && !next) return null;
  return (
    <section aria-label="Сводка дня" className={`${CARD} ${CARD_DIVIDE}`}>
      {parts.length > 0 && (
        <p className="px-4 py-3 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-[15px] tabular-nums text-[#8E8E93]">
          {parts.map((p) => {
            const [n, ...rest] = p.text.split(' ');
            return (
              <span key={p.key}>
                <span className="text-[17px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{n}</span> {rest.join(' ')}
              </span>
            );
          })}
        </p>
      )}
      {next && (
        <button
          type="button"
          onClick={() => {
            triggerHaptic('light');
            onSelectMatch(next.matchId);
          }}
          className="w-full text-left px-4 py-3 flex items-center justify-between gap-3 pressable"
        >
          <span className="min-w-0">
            <span className="block text-[13px] text-[#8E8E93]">
              Ближайший матч · {formatTimeInTimezone(next.startTimeIso, timezone)}
            </span>
            <span className="block text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7] truncate">
              {next.participantA} — {next.participantB}
            </span>
          </span>
          <span className="shrink-0 text-[15px] font-semibold tabular-nums text-[#007AFF] dark:text-[#0A84FF]">
            {formatCountdown(Date.parse(next.startTimeIso) - now.getTime())}
          </span>
        </button>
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
  onBuildCustom,
  onDeleteExpress,
  onReplaceLeg,
  onRefreshOdds,
  customSports,
}: TodayPageProps) {
  const [refreshing, setRefreshing] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  useEffect(() => {
    if (!refreshNote) return;
    const id = window.setTimeout(() => setRefreshNote(null), 8000);
    return () => window.clearTimeout(id);
  }, [refreshNote]);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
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
  const isMine = (e: ExpressPrediction) => Boolean(e.custom) || e.id.startsWith('my-');
  const botExpresses = dayExpresses.filter((e) => !isMine(e));
  const myExpresses = dayExpresses.filter(isMine);
  const canBuild = Boolean(onBuildCustom) && selectedDate >= todayDate && selectedDate <= shiftIsoDate(todayDate, 1);

  const rebuild = async (e: ExpressPrediction) => {
    if (!onBuildCustom || !e.custom) return;
    setBusyId(e.id);
    setActionError(null);
    try {
      await onBuildCustom({ ...e.custom.params, exclude: e.legs.map((l) => l.matchId) });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Не удалось собрать заново.');
    } finally {
      setBusyId(null);
    }
  };
  const remove = async (e: ExpressPrediction) => {
    if (!onDeleteExpress) return;
    setBusyId(e.id);
    setActionError(null);
    try {
      await onDeleteExpress(e.id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Не удалось удалить.');
    } finally {
      setBusyId(null);
    }
  };
  const buildButton = canBuild && (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light');
        setSheetOpen(true);
      }}
      className={`${CARD} w-full min-h-[52px] px-4 flex items-center justify-center gap-2 text-[17px] font-semibold text-[#007AFF] dark:text-[#0A84FF] pressable`}
    >
      <IoAdd className="w-[22px] h-[22px]" aria-hidden="true" />
      Собрать свой экспресс
    </button>
  );

  const canRefreshOdds = Boolean(onRefreshOdds) && dayExpresses.length > 0 && selectedDate >= todayDate;
  // Подсказка «обновите кэфы перед ставкой»: есть не начавшиеся события, а кэфы обновлялись давно
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 60_000);
    return () => window.clearInterval(id);
  }, []);
  const oddsHint = useMemo(() => {
    if (!canRefreshOdds) return null;
    const upcoming = dayExpresses
      .flatMap((e) => e.legs)
      .filter((l) => l.status !== 'cancelled' && Date.parse(l.startTimeIso) > nowMs);
    if (upcoming.length === 0) return null;
    const times = upcoming.map((l) => Date.parse(l.oddsQuote?.fetchedAt ?? '')).filter((t) => !Number.isNaN(t));
    const oldest = times.length ? Math.min(...times) : null;
    const minutes = oldest === null ? null : Math.floor((nowMs - oldest) / 60_000);
    if (minutes !== null && minutes < ODDS_HINT_AFTER_MIN) return null;
    const firstStart = Math.min(...upcoming.map((l) => Date.parse(l.startTimeIso)));
    const soon = firstStart - nowMs <= 3 * 3600_000;
    return { ago: minutes === null ? null : formatAgo(minutes), soon };
  }, [canRefreshOdds, dayExpresses, nowMs]);
  const refresh = async () => {
    if (refreshing) return;
    triggerHaptic('light');
    if (!canRefreshOdds || !onRefreshOdds) return onRefresh();
    setRefreshing(true);
    setRefreshNote(null);
    try {
      setRefreshNote(await onRefreshOdds(selectedDate));
      triggerHaptic('success');
    } catch (e) {
      setRefreshNote(e instanceof Error ? e.message : 'Не удалось обновить коэффициенты.');
    } finally {
      setRefreshing(false);
    }
  };
  const refreshButton = (
    <button
      type="button"
      onClick={() => void refresh()}
      disabled={refreshing}
      aria-label={canRefreshOdds ? 'Обновить коэффициенты' : 'Обновить данные'}
      aria-busy={refreshing}
      className="w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable disabled:opacity-60"
    >
      <IoRefresh className={`w-[19px] h-[19px] ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
    </button>
  );

  return (
    <div className="px-4 pt-3 pb-4 space-y-5">
      <LargeTitle
        title="Экспрессы"
        subtitle={
          <>
            {dayTitle(selectedDate, todayDate)}
            {dayTitle(selectedDate, todayDate) !== dayLine(selectedDate) && <span> · {dayLine(selectedDate).toLowerCase()}</span>}
            {isDemo && <span> · {DEMO_DATA_BADGE}</span>}
          </>
        }
        actions={
          <>
            {canBuild && (
              <button
                type="button"
                onClick={() => {
                  triggerHaptic('light');
                  setSheetOpen(true);
                }}
                aria-label="Собрать свой экспресс"
                className="w-9 h-9 inline-flex items-center justify-center rounded-full text-[#007AFF] dark:text-[#0A84FF] pressable"
              >
                <IoAdd className="w-[24px] h-[24px]" aria-hidden="true" />
              </button>
            )}
            {refreshButton}
          </>
        }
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

      {oddsHint && !refreshing && !refreshNote && (
        <div className={`${CARD} -mt-1 px-4 py-3 flex items-center gap-3`}>
          <p className="flex-1 text-[14px] leading-snug text-[#3C3C43] dark:text-[#EBEBF5]/80">
            {oddsHint.ago ? `Кэфы обновлены ${oddsHint.ago}.` : 'Кэфы давно не обновлялись.'}{' '}
            {oddsHint.soon ? 'Матчи скоро — обновите перед ставкой.' : 'Перед ставкой обновите их.'}
          </p>
          <button
            type="button"
            onClick={() => void refresh()}
            className="shrink-0 min-h-[36px] px-3 rounded-full inline-flex items-center gap-1.5 text-[15px] font-semibold text-[#007AFF] dark:text-[#0A84FF] bg-[#007AFF]/10 dark:bg-[#0A84FF]/15 pressable"
          >
            <IoRefresh className="w-[16px] h-[16px]" aria-hidden="true" />
            Обновить
          </button>
        </div>
      )}

      {(refreshing || refreshNote) && (
        <p role="status" aria-live="polite" className="-mt-2 px-1 text-[13px] text-[#8E8E93]">
          {refreshing ? 'Обновляю коэффициенты 1xBet, Winline и Olimpbet…' : refreshNote}
        </p>
      )}

      <div key={selectedDate} className="tab-enter space-y-4">
        {isLoadingExpresses ? (
          <ExpressSkeleton />
        ) : expressesError ? (
          <div className="py-12 text-center space-y-2" role="alert">
            <p className="text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7]">{expressesError}</p>
            <button type="button" onClick={onRefresh} className="min-h-[40px] px-3 text-[15px] text-[#007AFF] dark:text-[#0A84FF]">
              Повторить
            </button>
          </div>
        ) : (
          <>
            {botExpresses.length === 0 ? (
              <div className="py-10 text-center space-y-2">
                <IoCalendarOutline className="w-8 h-8 mx-auto text-[#C7C7CC] dark:text-[#48484A]" aria-hidden="true" />
                <p className="text-[17px] font-semibold text-[#111111] dark:text-[#F5F5F7]">Экспрессов бота нет</p>
                <p className="text-[15px] text-[#6E6E73] dark:text-[#8E8E93] max-w-[280px] mx-auto">
                  На этот день рынок не дал событий по правилам отбора{canBuild ? ' — можно собрать свой.' : '.'}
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
                <div className="space-y-4 stagger">
                  {botExpresses.map((express) => (
                    <ExpressCard
                      key={express.id}
                      express={express}
                      timezone={settings.timezone}
                      onSelectExpress={onSelectExpress}
                      onSelectMatch={onSelectMatch}
                      onReplaceLeg={onReplaceLeg}
                    />
                  ))}
                </div>
              </>
            )}

            {myExpresses.length > 0 && (
              <section aria-label="Мои экспрессы" className="space-y-3 pt-2">
                <h2 className="px-1 text-[20px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">Мои экспрессы</h2>
                {myExpresses.map((express) => {
                  const started = express.legs.some((l) => Date.parse(l.startTimeIso) <= Date.now());
                  return (
                    <div key={express.id} className="space-y-1.5">
                      <ExpressCard
                        express={express}
                        timezone={settings.timezone}
                        onSelectExpress={onSelectExpress}
                        onSelectMatch={onSelectMatch}
                        onReplaceLeg={onReplaceLeg}
                      />
                      {!started && (
                        <div className="flex justify-end gap-1 px-1">
                          {express.custom && (
                            <button
                              type="button"
                              disabled={busyId !== null}
                              onClick={() => void rebuild(express)}
                              className="min-h-[40px] px-3 text-[15px] text-[#007AFF] dark:text-[#0A84FF] disabled:opacity-50"
                            >
                              {busyId === express.id ? 'Собираю…' : 'Собрать заново'}
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busyId !== null}
                            onClick={() => void remove(express)}
                            className="min-h-[40px] px-3 text-[15px] text-[#E5352B] dark:text-[#FF453A] disabled:opacity-50"
                          >
                            Удалить
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </section>
            )}

            {actionError && (
              <p role="alert" className="px-1 text-[15px] text-[#111111] dark:text-[#F5F5F7]">
                {actionError}
              </p>
            )}
            {buildButton}
          </>
        )}
      </div>

      {onBuildCustom && (
        <CustomExpressSheet
          open={sheetOpen}
          onClose={() => setSheetOpen(false)}
          todayDate={todayDate}
          initialDate={selectedDate}
          sports={customSports && customSports.length ? customSports : settings.selectedSports}
          onBuild={onBuildCustom}
        />
      )}
    </div>
  );
}
