import { ReactNode, useState } from 'react';
import {
  IoCheckmarkCircleOutline,
  IoChevronBack,
  IoChevronDown,
  IoChevronForward,
  IoDocumentTextOutline,
  IoNewspaperOutline,
  IoShareOutline,
  IoTimeOutline,
} from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { PrecheckDetails, precheckSummaryLine } from './PrecheckBlock';
import { BookTotals } from './ui/BookTotals';
import { ShareSheet } from './ShareSheet';
import { WhyDetails } from './ui/WhyList';
import { LegExperts } from './ui/ExpertsBlock';
import { PrematchSection } from './ui/PrematchBlock';
import { CARD, CARD_DIVIDE, expressResultStatus, expressStarted, LegRow } from './ui/ExpressCard';
import { sportiqApi } from '../services/api';
import { triggerHaptic } from '../services/telegram';
import { ExpressPrediction, UserSettings } from '../types/analytics';
import {
  formatCalculatedProbability,
  formatDateTimeInTimezone,
  formatDisplayDate,
  formatRussianEventCount,
  formatTimeInTimezone,
  getCurrentGameDay,
  OUTCOME_TYPE_LABELS,
  shiftIsoDate,
  SPORT_LABELS,
} from '../utils/analyticsLogic';
import {
  CountryFlag,
  OddsValue,
  PlayerAvatar,
  OddsSourceNote,
  PredictionStatusLabel,
  ResultBadge,
  SportIcon,
  TeamLogo,
} from './ui/SportPrimitives';

interface ExpressDetailPageProps {
  express: ExpressPrediction;
  settings: UserSettings;
  isTelegram: boolean;
  onBack: () => void;
  onSelectMatch: (matchId: string) => void;
  onReplaceLeg?: (expressId: string, matchId: string, option?: string) => Promise<void>;
  /** Матч, для которого сразу открыть варианты замены (кнопка «Заменить событие» в сообщении бота). */
  replaceMatchId?: string | null;
  onReplaceOpened?: () => void;
}

/** «Сегодня» / «Вчера» / «Завтра» или дата экспресса — куда ведёт «Назад» (экран дня этого экспресса). */
function backLabel(date: string, timezone: string): string {
  const today = getCurrentGameDay(timezone);
  if (date === today) return 'Сегодня';
  if (date === shiftIsoDate(today, -1)) return 'Вчера';
  if (date === shiftIsoDate(today, 1)) return 'Завтра';
  return formatDisplayDate(date);
}

interface ExpandableSectionProps {
  id: string;
  title: string;
  icon: ReactNode;
  isOpen: boolean;
  onToggle: (id: string) => void;
  children: ReactNode;
}

function ExpandableSection({
  id,
  title,
  icon,
  isOpen,
  onToggle,
  children,
}: ExpandableSectionProps) {
  return (
    <div className="border-b border-[#E5E5EA] dark:border-[#2C2C2E] last:border-b-0">
      <button
        type="button"
        onClick={() => {
          triggerHaptic('selection');
          onToggle(id);
        }}
        aria-expanded={isOpen}
        aria-controls={`exp-sec-${id}`}
        className="w-full py-3 px-1 flex items-center justify-between gap-3 text-left min-h-[48px] ios-pressable hover:opacity-75 transition-opacity"
      >
        <span className="text-[15px] text-[#111111] dark:text-[#F5F5F7] truncate">{title}</span>
        <IoChevronDown
          className={`w-4 h-4 text-[#8E8E93] shrink-0 transition-transform duration-200 ${
            isOpen ? 'rotate-180' : ''
          }`}
          aria-hidden="true"
        />
      </button>
      {isOpen && (
        <div
          id={`exp-sec-${id}`}
          className="pb-4 pt-1 px-1 accordion-enter space-y-2"
        >
          {children}
        </div>
      )}
    </div>
  );
}

export function ExpressDetailPage({
  express,
  settings,
  isTelegram,
  onBack,
  onSelectMatch,
  onReplaceLeg,
  replaceMatchId,
  onReplaceOpened,
}: ExpressDetailPageProps) {
  const [replaceTarget, setReplaceTarget] = useState<string | null>(replaceMatchId ?? null);
  const [shareOpen, setShareOpen] = useState(false);
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({
    conclusion: true,
    precheck: false,
    stages: false,
    changes: false,
    limitations: false,
    sources: false,
  });

  const toggleSection = (id: string) => {
    setOpenSections((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const probabilityText = formatCalculatedProbability(
    express.calculatedProbabilityPct,
  );

  const result = expressResultStatus(express);
  const canShare = settings.dataMode !== 'demo' && !express.isDemo;
  return (
    <div className="pb-6">
      <ShareSheet open={shareOpen} onClose={() => setShareOpen(false)} expressId={express.id} title={express.title} />
      {/* Навигация */}
      <div className="sticky top-0 z-20 bg-white/85 dark:bg-black/80 backdrop-blur-xl">
        <div className="h-11 px-2 flex items-center">
          {canShare && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                setShareOpen(true);
              }}
              aria-label="Поделиться экспрессом"
              className="order-last ml-auto h-11 px-3 inline-flex items-center gap-1.5 text-[17px] text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoShareOutline className="w-[21px] h-[21px]" aria-hidden="true" />
              Поделиться
            </button>
          )}
          {!isTelegram && (
            <button
              type="button"
              onClick={() => {
                triggerHaptic('light');
                onBack();
              }}
              className="h-11 pr-3 pl-1 inline-flex items-center gap-0.5 text-[17px] text-[#007AFF] dark:text-[#0A84FF] pressable"
            >
              <IoChevronBack className="w-[22px] h-[22px]" aria-hidden="true" />
              {backLabel(express.date, settings.timezone)}
            </button>
          )}
        </div>
      </div>

      <div className="px-4 space-y-7">
        {/* Шапка */}
        <section aria-label="Сводка экспресса" className="pt-2 space-y-2">
          <div className="flex items-end justify-between gap-3">
            <div className="min-w-0">
              <h1 className="text-[28px] leading-tight font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
                {express.title}
              </h1>
              <p className="text-[13px] text-[#8E8E93]">
                {formatRussianEventCount(express.legs.length)} · {formatDisplayDate(express.date)}
                {settings.dataMode === 'demo' ? ` · ${DEMO_DATA_BADGE}` : ''}
              </p>
            </div>
            <OddsValue odds={express.totalOdds} size="lg" className="text-[28px] shrink-0" />
          </div>
          <BookTotals rows={express.bookmakerTotals} bookmaker={express.bookmaker} now={new Date()} started={expressStarted(express, new Date())} />
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <ResultBadge status={result} wonLabel="Прошёл" lostLabel="Не прошёл" />
            {result === 'pending' || result === 'live' ? (
              <PredictionStatusLabel status={express.status} isChanged={express.isChanged} />
            ) : null}
          </div>
          {express.summaryNote && <p className="text-[15px] text-[#8E8E93] leading-snug">{express.summaryNote}</p>}
        </section>

        {/* События */}
        <section aria-label="События в экспрессе">
          <div className={`${CARD} ${CARD_DIVIDE}`}>
            {express.legs.map((leg) => (
              <LegRow
                key={leg.id}
                leg={leg}
                timezone={settings.timezone}
                onSelectMatch={onSelectMatch}
                detailed
                onReplace={onReplaceLeg && !expressStarted(express, new Date()) ? (option) => onReplaceLeg(express.id, leg.matchId, option) : undefined}
                loadAlternatives={() => sportiqApi.fetchLegAlternatives(express.id, leg.matchId)}
                openReplace={replaceTarget === leg.matchId}
                onReplaceOpened={() => {
                  setReplaceTarget(null);
                  onReplaceOpened?.();
                }}
              />
            ))}
          </div>
        </section>

        {/* Почему эти события: доводы с числами по каждому событию + краткий текст ИИ по тем же фактам */}
        {express.legs.some((l) => (l.rationale ?? []).length > 0 || l.experts || l.expertsCard?.count || l.sharp || express.aiExplanation) && (
          <section aria-label="Почему эти события" className="space-y-3">
            <h2 className="px-1 text-[20px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">Прогноз</h2>
            {express.aiExplanation?.summary && (
              <p className="px-1 text-[15px] leading-relaxed text-[#3C3C43] dark:text-[#EBEBF5]/80">{express.aiExplanation.summary}</p>
            )}
            <div className={`${CARD} ${CARD_DIVIDE}`}>
              {express.legs.map((leg) => {
                const ai = express.aiExplanation?.legs.find((x) => x.matchId === leg.matchId);
                if (!ai && !(leg.rationale ?? []).length && !leg.experts && !leg.expertsCard?.count && !leg.sharp) return null;
                return (
                  <div key={leg.id} className="px-4 py-3.5 space-y-2">
                    <p className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                      {leg.outcomeText}
                      <span className="block text-[13px] font-normal text-[#8E8E93]">
                        {leg.participantA} — {leg.participantB}
                      </span>
                    </p>
                    {ai?.explanation && (
                      <p className="text-[16px] leading-relaxed text-[#111111] dark:text-[#F5F5F7]">{ai.explanation}</p>
                    )}
                    {leg.sharp && (
                      <p className="text-[14px] text-[#3C3C43] dark:text-[#D1D1D6]">
                        Честный кэф по {leg.sharp.book}: <span className="tabular-nums">{leg.sharp.fairOdds.toFixed(2)}</span>
                        {' '}({leg.sharp.probabilityPct.toFixed(0)}%) · наш {leg.odds.toFixed(2)} —{' '}
                        {leg.sharp.edgePct >= 0 ? `выгоднее на ${leg.sharp.edgePct.toFixed(1)}%` : `ниже на ${Math.abs(leg.sharp.edgePct).toFixed(1)}%`}
                        {leg.sharp.stale && leg.sharp.fetchedAt && (
                          <span className="text-[#8E8E93]">
                            {' '}· оценка от {new Date(leg.sharp.fetchedAt).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}
                          </span>
                        )}
                      </p>
                    )}
                    <LegExperts leg={leg} />
                    <WhyDetails points={leg.rationale} defaultOpen={!ai?.explanation} />
                  </div>
                );
              })}
            </div>
            {express.aiExplanation && (
              <p className="px-1 text-[12px] text-[#8E8E93]">
                Описание составлено ИИ только по фактам из «На чём основано». Исходы выбирает рынок букмекеров с учётом мнений экспертов и проверки новостей.
              </p>
            )}
          </section>
        )}

        {/* Предматчевый анализ: плюсы и минусы по проверке за 30 минут до первого матча */}
        <PrematchSection
          express={express}
          timeLabel={formatTimeInTimezone(
            express.legs.find((l) => l.prematch)?.prematch?.checkedAt ?? express.recheckScheduledIso,
            settings.timezone,
          )}
          started={expressStarted(express, new Date())}
          onReplace={onReplaceLeg && !expressStarted(express, new Date()) ? setReplaceTarget : undefined}
        />

        {/* Ключевые данные */}
        <section className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] border-y border-[#E5E5EA] dark:border-[#2C2C2E] text-[15px]">
          {[
            ['Повторная проверка', formatTimeInTimezone(express.recheckScheduledIso, settings.timezone)],
            ['Обновлено', formatDateTimeInTimezone(express.lastUpdatedIso, settings.timezone)],
            ['Вероятность', probabilityText],
          ].map(([k, v]) => (
            <div key={k} className="py-2.5 flex items-baseline justify-between gap-4">
              <span className="text-[#8E8E93]">{k}</span>
              <span className="text-[#111111] dark:text-[#F5F5F7] tabular-nums text-right">{v}</span>
            </div>
          ))}
        </section>

        {/* Разделы отчёта: по нажатию */}
      <section>
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          {(express.legs.some((l) => l.precheck) || (express.rejectedCandidates ?? []).length > 0) && (
            <ExpandableSection
              id="precheck"
              title="Новости, составы, отдых и погода"
              icon={<IoNewspaperOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
              isOpen={openSections.precheck}
              onToggle={toggleSection}
            >
              <div className="space-y-4">
                <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                  Перед сборкой ИИ ищет в интернете травмы, дисквалификации, ротацию и смену тренера, а правила
                  проверяют отдых и погоду. Проверка только предупреждает о доводах против — исход выбирают коэффициенты.
                  Факт принимается, только если ссылка ведёт на страницу, которую ИИ действительно открыл.
                </p>
                {express.legs
                  .filter((leg) => leg.precheck)
                  .map((leg) => (
                    <div key={leg.id} className="space-y-1.5">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {leg.participantA} — {leg.participantB}: {leg.outcomeText}
                      </p>
                      <PrecheckDetails
                        precheck={leg.precheck!}
                        teams={{ home: leg.participantA, away: leg.participantB }}
                      />
                    </div>
                  ))}
                {(express.rejectedCandidates ?? []).length > 0 && (
                  <div className="space-y-3 pt-1">
                    <p className="text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
                      Снятые события
                    </p>
                    {express.rejectedCandidates!.map((r) => (
                      <div key={r.matchId} className="space-y-1.5">
                        <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                          {r.participantA} — {r.participantB}: {r.outcomeText} ({r.odds.toFixed(2)})
                        </p>
                        <PrecheckDetails precheck={r.precheck} teams={{ home: r.participantA, away: r.participantB }} />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </ExpandableSection>
          )}

          <ExpandableSection
            id="stages"
            title="Этапы проверки"
            icon={<IoCheckmarkCircleOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
            isOpen={openSections.stages}
            onToggle={toggleSection}
          >
            <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
              {express.verificationStages.map((stage) => {
                const timeValue = stage.completedAt ?? stage.scheduledAt;
                return (
                  <div key={stage.id} className="py-2.5 first:pt-1 last:pb-0 space-y-1">
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-[14px] font-medium text-[#111111] dark:text-[#F5F5F7]">
                        {stage.title}
                      </p>
                      <span
                        className={`text-[12px] font-medium shrink-0 ${
                          stage.status === 'completed'
                            ? 'text-[#1E8E3E] dark:text-[#30D158]'
                            : stage.status === 'scheduled'
                              ? 'text-[#007AFF] dark:text-[#0A84FF]'
                              : 'text-[#6E6E73] dark:text-[#8E8E93]'
                        }`}
                      >
                        {stage.status === 'completed'
                          ? 'Выполнено'
                          : stage.status === 'scheduled'
                            ? 'Запланировано'
                            : 'Ожидает'}
                      </span>
                    </div>
                    <p className="text-[13px] text-[#3A3A3C] dark:text-[#AEAEB2]">
                      {stage.note}
                    </p>
                    {timeValue && (
                      <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                        {formatDateTimeInTimezone(timeValue, settings.timezone)}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </ExpandableSection>

          <ExpandableSection
            id="changes"
            title="Причины изменений"
            icon={<IoTimeOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
            isOpen={openSections.changes}
            onToggle={toggleSection}
          >
            {express.changeHistory.length === 0 ? (
              <p className="text-[14px] text-[#6E6E73] dark:text-[#8E8E93]">
                Изменений не зафиксировано.
              </p>
            ) : (
              <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                {express.changeHistory.map((entry) => (
                  <div key={entry.id} className="py-2.5 first:pt-1 last:pb-0 space-y-1 text-[13px]">
                    <div className="flex items-baseline justify-between gap-2">
                      <p className="font-medium text-[#111111] dark:text-[#F5F5F7]">
                        {entry.title}
                      </p>
                      <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums shrink-0">
                        {formatDateTimeInTimezone(entry.changedAt, settings.timezone)}
                      </span>
                    </div>
                    <p className="text-[#3A3A3C] dark:text-[#AEAEB2]">{entry.reason}</p>
                    {(entry.previousValue || entry.newValue) && (
                      <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
                        {entry.previousValue ? `${entry.previousValue} → ` : ''}
                        {entry.newValue}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </ExpandableSection>

        </div>
      </section>
      </div>
    </div>
  );
}
