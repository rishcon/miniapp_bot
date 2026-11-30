import { getTelegramWebApp } from '../services/telegram';
import type { PickPrecheck, PrecheckFinding } from '../types/analytics';

const TEXT = 'text-[#111111] dark:text-[#F5F5F7]';
const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';

const KIND_RU: Record<PrecheckFinding['kind'], string> = {
  injury: 'Травма',
  suspension: 'Дисквалификация',
  lineup: 'Состав',
  rotation: 'Ротация',
  coach: 'Тренер',
  conflict: 'Конфликт',
  travel: 'Дорога',
  other: 'Другое',
};
const STATUS_RU: Record<string, string> = { out: 'не сыграет', doubtful: 'под вопросом', available: 'вернулся' };
const IMPACT_RU = { against: 'против исхода', for: 'за исход', neutral: 'нейтрально' } as const;
const SEVERITY_RU = { high: 'важно', medium: 'заметно', low: 'слабо' } as const;
const CERTAINTY_RU = { confirmed: 'подтверждено', reported: 'сообщают СМИ', speculation: 'слух' } as const;
const IMPACT_COLOR = {
  against: 'text-[#FF3B30] dark:text-[#FF453A]',
  for: 'text-[#34C759] dark:text-[#30D158]',
  neutral: MUTED,
} as const;

function openExternal(url: string, e: React.MouseEvent) {
  const tg = getTelegramWebApp() as { openLink?: (u: string) => void } | null;
  if (tg?.openLink) {
    e.preventDefault();
    tg.openLink(url);
  }
}

/** Короткая строка итога проверки (для списка событий; без ссылок). */
export function precheckSummaryLine(p: PickPrecheck): string {
  const against = p.findings.filter((f) => f.impact === 'against').length + p.flags.filter((f) => f.impact === 'against').length;
  const how = p.aiUsed ? `ИИ: открыто страниц ${p.sourcesOpened}` : 'без ИИ — только погода и отдых';
  if (p.verdict === 'veto') return `Снято проверкой (${how})`;
  return against > 0 ? `Проверено: факторов против — ${against}, не критично (${how})` : `Проверено: против ничего не найдено (${how})`;
}

/** Подробности проверки: факты со ссылками, правила, пометки. Плоский список без рамок. */
export function PrecheckDetails({ precheck, teams }: { precheck: PickPrecheck; teams: { home: string; away: string } }) {
  const teamName = (t: PrecheckFinding['team']) => (t === 'home' ? teams.home : t === 'away' ? teams.away : 'Обе команды');
  return (
    <div className="space-y-2">
      <p className={`text-[12.5px] ${MUTED}`}>{precheckSummaryLine(precheck)}</p>
      {precheck.summary && <p className={`text-[13.5px] ${TEXT} leading-relaxed`}>{precheck.summary}</p>}
      {precheck.reasons.length > 0 && (
        <ul className="list-disc pl-5 text-[13px] text-[#FF3B30] dark:text-[#FF453A] space-y-0.5">
          {precheck.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
      {precheck.findings.length > 0 && (
        <div className="divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]">
          {precheck.findings.map((f) => (
            <div key={`${f.url}-${f.statement}`} className="py-2 space-y-0.5">
              <p className={`text-[13px] ${TEXT}`}>
                <span className="font-semibold">
                  {teamName(f.team)} · {KIND_RU[f.kind]}
                  {f.player ? ` · ${f.player}` : ''}
                  {f.status && STATUS_RU[f.status] ? ` (${STATUS_RU[f.status]})` : ''}
                </span>
                {' — '}
                {f.statement}
              </p>
              <p className="text-[12px]">
                <span className={IMPACT_COLOR[f.impact]}>{IMPACT_RU[f.impact]}</span>
                <span className={MUTED}>
                  {' · '}
                  {SEVERITY_RU[f.severity]} · {CERTAINTY_RU[f.certainty]}
                  {f.impactReason ? ` · ${f.impactReason}` : ''}
                </span>
              </p>
              {f.stale && (
                <p className={`text-[11.5px] ${MUTED}`}>
                  Известно{f.firstReported ? ` с ${f.firstReported}` : ' давно'} — рынок, скорее всего, уже учёл; на решение не влияет.
                </p>
              )}
              <a
                href={f.url}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => openExternal(f.url, e)}
                className="text-[12px] text-[#007AFF] dark:text-[#0A84FF] break-all"
              >
                {f.sourceName}
                {f.published ? `, ${f.published}` : ''}
              </a>
            </div>
          ))}
        </div>
      )}
      {precheck.flags.map((f) => (
        <p key={f.code} className="text-[13px]">
          <span className={IMPACT_COLOR[f.impact]}>{f.text}</span>
          <span className={`block text-[11.5px] ${MUTED}`}>{f.source}</span>
        </p>
      ))}
      {(precheck.notes.length > 0 || precheck.droppedCount > 0) && (
        <p className={`text-[11.5px] ${MUTED}`}>
          {[...precheck.notes, precheck.droppedCount > 0 ? `Отброшено фактов без подтверждённой ссылки или устаревших: ${precheck.droppedCount}.` : '']
            .filter(Boolean)
            .join(' ')}
        </p>
      )}
    </div>
  );
}
