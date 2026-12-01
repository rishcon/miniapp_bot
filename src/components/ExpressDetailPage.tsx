import { ReactNode, useState } from 'react';
import {
  IoAlertCircleOutline,
  IoCheckmarkCircleOutline,
  IoChevronBack,
  IoChevronDown,
  IoChevronForward,
  IoDocumentTextOutline,
  IoLinkOutline,
  IoNewspaperOutline,
  IoOpenOutline,
  IoTimeOutline,
} from 'react-icons/io5';
import { DEMO_DATA_BADGE } from '../data/mockData';
import { PrecheckDetails, precheckSummaryLine } from './PrecheckBlock';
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
  SportIcon,
  TeamLogo,
} from './ui/SportPrimitives';

interface ExpressDetailPageProps {
  express: ExpressPrediction;
  settings: UserSettings;
  isTelegram: boolean;
  onBack: () => void;
  onSelectMatch: (matchId: string) => void;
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
        <span className="flex items-center gap-2.5 min-w-0">
          <span className="text-[#6E6E73] dark:text-[#AEAEB2] shrink-0">{icon}</span>
          <span className="text-[15px] font-medium text-[#111111] dark:text-[#F5F5F7] truncate">
            {title}
          </span>
        </span>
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
}: ExpressDetailPageProps) {
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({
    conclusion: true,
    precheck: true,
    stages: true,
    changes: express.changeHistory.length > 0,
    limitations: false,
    sources: false,
  });

  const toggleSection = (id: string) => {
    setOpenSections((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const probabilityText = formatCalculatedProbability(
    express.calculatedProbabilityPct,
  );

  return (
    <div className="page-enter px-4 py-3 space-y-6">
      {/* Навигационная строка */}
      <div className="flex items-center justify-between gap-2">
        {!isTelegram ? (
          <button
            type="button"
            onClick={() => {
              triggerHaptic('light');
              onBack();
            }}
            className="-ml-1.5 min-h-[40px] px-1.5 inline-flex items-center gap-1 text-[15px] font-medium text-[#007AFF] dark:text-[#0A84FF] ios-pressable"
          >
            <IoChevronBack className="w-5 h-5" aria-hidden="true" />
            <span>{backLabel(express.date, settings.timezone)}</span>
          </button>
        ) : (
          <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
            {settings.dataMode === 'demo' ? DEMO_DATA_BADGE : express.title}
          </span>
        )}

        <span className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93] tabular-nums">
          {formatDisplayDate(express.date)}
        </span>
      </div>

      {/* Сводка экспресса (плоская без рамок и фонов) */}
      <section
        aria-label="Сводка экспресса"
        className="space-y-4 pb-6 border-b border-[#E5E5EA] dark:border-[#2C2C2E]"
      >
        <div className="space-y-2.5 px-1">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                <span>{formatRussianEventCount(express.legs.length)}</span>
                {settings.dataMode === 'demo' && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>{DEMO_DATA_BADGE}</span>
                  </>
                )}
              </div>
              <h1 className="text-[20px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">
                {express.title}
              </h1>
              <PredictionStatusLabel status={express.status} isChanged={express.isChanged} />
            </div>

            <div className="text-right shrink-0">
              <span className="block text-[11px] text-[#6E6E73] dark:text-[#8E8E93]">
                Общий кэф
              </span>
              <OddsValue odds={express.totalOdds} size="lg" />
            </div>
          </div>

          <p className="text-[13.5px] text-[#3A3A3C] dark:text-[#AEAEB2]">
            {express.summaryNote}
          </p>
        </div>

        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E] text-[13px] px-1">
          <div className="py-2.5 flex items-center justify-between gap-2">
            <span className="text-[#6E6E73] dark:text-[#8E8E93]">Обновлено</span>
            <span className="font-medium tabular-nums text-[#111111] dark:text-[#F5F5F7]">
              {formatDateTimeInTimezone(express.lastUpdatedIso, settings.timezone)}
            </span>
          </div>
          <div className="py-2.5 flex items-center justify-between gap-2">
            <span className="text-[#6E6E73] dark:text-[#8E8E93]">Повторная проверка</span>
            <span className="font-medium tabular-nums text-[#111111] dark:text-[#F5F5F7]">
              {formatTimeInTimezone(express.recheckScheduledIso, settings.timezone)}
            </span>
          </div>
          <div className="py-2.5 flex items-center justify-between gap-2">
            <span className="text-[#6E6E73] dark:text-[#8E8E93]">
              Расчётная вероятность (backend)
            </span>
            <span className="font-medium tabular-nums text-[#111111] dark:text-[#F5F5F7]">
              {probabilityText}
            </span>
          </div>
        </div>
      </section>

      {/* События экспресса (плоский список) */}
      <section aria-label="События в экспрессе" className="space-y-2">
        <h2 className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
          События
        </h2>

        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          {express.legs.map((leg, index) => {
            const isTennis = leg.sport === 'tennis';
            return (
              <button
                key={leg.id}
                type="button"
                onClick={() => {
                  triggerHaptic('light');
                  onSelectMatch(leg.matchId);
                }}
                className="w-full text-left py-3 px-1 flex items-center justify-between gap-3 ios-pressable hover:opacity-75 transition-opacity"
              >
                <div className="min-w-0 flex-1 space-y-2">
                  <div className="flex items-center justify-between gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                    <span className="inline-flex items-center gap-1.5 min-w-0">
                      <SportIcon sport={leg.sport} className="w-3.5 h-3.5 shrink-0" />
                      <CountryFlag country={leg.country} code={leg.countryCode} />
                      <span className="truncate">
                        {index + 1}. {SPORT_LABELS[leg.sport]} · {leg.tournament}
                      </span>
                    </span>
                    <span className="tabular-nums shrink-0">
                      {formatTimeInTimezone(leg.startTimeIso, settings.timezone)}
                    </span>
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center gap-2 min-w-0">
                      {isTennis ? (
                        <PlayerAvatar
                          name={leg.participantA}
                          photoUrl={leg.participantAPhotoUrl}
                          country={leg.participantACountry}
                          size="sm"
                        />
                      ) : (
                        <TeamLogo
                          name={leg.participantA}
                          logoUrl={leg.participantALogoUrl}
                          size="sm"
                        />
                      )}
                      <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                        {leg.participantA}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 min-w-0">
                      {isTennis ? (
                        <PlayerAvatar
                          name={leg.participantB}
                          photoUrl={leg.participantBPhotoUrl}
                          country={leg.participantBCountry}
                          size="sm"
                        />
                      ) : (
                        <TeamLogo
                          name={leg.participantB}
                          logoUrl={leg.participantBLogoUrl}
                          size="sm"
                        />
                      )}
                      <span className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7] leading-snug break-words">
                        {leg.participantB}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0 space-y-0.5">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {leg.outcomeText}
                      </p>
                      <p className="text-[12px] text-[#6E6E73] dark:text-[#8E8E93]">
                        {OUTCOME_TYPE_LABELS[leg.outcomeType]} · {leg.gamePeriod}
                      </p>
                    </div>
                    <OddsValue odds={leg.odds} size="md" className="shrink-0" />
                  </div>

                  <PredictionStatusLabel status={leg.status} isChanged={leg.isChanged} />
                  <OddsSourceNote quote={leg.oddsQuote} timezone={settings.timezone} />
                  {leg.precheck && (
                    <p className="text-[11.5px] text-[#6E6E73] dark:text-[#8E8E93]">
                      {precheckSummaryLine(leg.precheck)}
                    </p>
                  )}
                </div>

                <IoChevronForward
                  className="w-4 h-4 text-[#C7C7CC] dark:text-[#48484A] shrink-0"
                  aria-hidden="true"
                />
              </button>
            );
          })}
        </div>
      </section>

      {/* Разделы отчёта экспресса (плоские секции с разделителями) */}
      <section className="space-y-2">
        <h2 className="px-1 text-[13px] font-semibold text-[#6E6E73] dark:text-[#8E8E93]">
          Аналитика и отчёт
        </h2>
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          <ExpandableSection
            id="conclusion"
            title="Аналитическая оценка"
            icon={<IoDocumentTextOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
            isOpen={openSections.conclusion}
            onToggle={toggleSection}
          >
            {express.aiExplanation ? (
              <div className="space-y-3">
                <p className="text-[14px] text-[#111111] dark:text-[#F5F5F7] leading-relaxed">
                  {express.aiExplanation.summary}
                </p>
                {express.aiExplanation.legs.map((item) => {
                  const leg = express.legs.find((l) => l.matchId === item.matchId);
                  if (!leg) return null;
                  return (
                    <div key={item.matchId} className="space-y-1">
                      <p className="text-[13px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                        {leg.participantA} — {leg.participantB}: {leg.outcomeText}
                      </p>
                      <p className="text-[13.5px] text-[#3A3A3C] dark:text-[#D1D1D6] leading-relaxed">
                        {item.explanation}
                      </p>
                      {item.risks.length > 0 && (
                        <ul className="list-disc pl-5 text-[12.5px] text-[#6E6E73] dark:text-[#8E8E93] space-y-0.5">
                          {item.risks.map((risk) => (
                            <li key={risk}>{risk}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
                <p className="text-[11.5px] text-[#8E8E93]">
                  {express.aiExplanation.note} Модель: {express.aiExplanation.model}.
                </p>
              </div>
            ) : (
              <p className="text-[14px] text-[#111111] dark:text-[#F5F5F7] leading-relaxed">
                {express.analyticalConclusion}
              </p>
            )}
          </ExpandableSection>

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
                  проверяют отдых и погоду. Проверка может только снять событие — исход выбирают коэффициенты.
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

          <ExpandableSection
            id="limitations"
            title="Ограничения и риски"
            icon={<IoAlertCircleOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
            isOpen={openSections.limitations}
            onToggle={toggleSection}
          >
            {express.limitations.length === 0 ? (
              <p className="text-[14px] text-[#6E6E73] dark:text-[#8E8E93]">
                Существенных ограничений не зафиксировано.
              </p>
            ) : (
              <ul className="space-y-1.5 text-[13px] text-[#3A3A3C] dark:text-[#AEAEB2]">
                {express.limitations.map((item, idx) => (
                  <li key={idx}>— {item}</li>
                ))}
              </ul>
            )}
          </ExpandableSection>

          <ExpandableSection
            id="sources"
            title="Источники"
            icon={<IoLinkOutline className="w-[18px] h-[18px]" aria-hidden="true" />}
            isOpen={openSections.sources}
            onToggle={toggleSection}
          >
            {express.sources.length === 0 ? (
              <p className="text-[14px] text-[#6E6E73] dark:text-[#8E8E93]">
                Данные недоступны.
              </p>
            ) : (
              <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
                {express.sources.map((src) => (
                  <div
                    key={src.id}
                    className="py-2.5 first:pt-1 last:pb-0 flex items-center justify-between gap-2 text-[13px]"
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
          </ExpandableSection>
        </div>
      </section>
    </div>
  );
}
