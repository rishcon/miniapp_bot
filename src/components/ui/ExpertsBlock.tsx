import { useState } from 'react';
import { ExpertsSummary, ExpertTipItem, ExpressLeg } from '../../types/analytics';
import { CARD, CARD_DIVIDE } from './ExpressCard';

const RESULT: Record<string, string> = { won: 'прошёл', lost: 'не прошёл', refund: 'возврат' };
const CONFIDENCE: Record<string, string> = { low: 'низкая уверенность', medium: 'средняя уверенность', high: 'высокая уверенность' };

function AiVerdict({ ai }: { ai: NonNullable<ExpertsSummary['ai']> }) {
  const [open, setOpen] = useState(false);
  const more = (ai.for?.length ?? 0) + (ai.against?.length ?? 0) > 0;
  return (
    <div className="py-3 space-y-1 border-b border-black/[0.07] dark:border-white/[0.08]">
      <p className="text-[13px] text-[#8E8E93]">Вывод ИИ по мнениям</p>
      <p className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{ai.pick}</p>
      <p className="text-[13px] text-[#8E8E93]">
        {[ai.confidence && CONFIDENCE[ai.confidence], ai.result && RESULT[ai.result]].filter(Boolean).join(' · ')}
      </p>
      {ai.summary && <p className="text-[14px] leading-snug text-[#3C3C43] dark:text-[#D1D1D6]">{ai.summary}</p>}
      {more && open && (
        <div className="pt-1 space-y-1 text-[14px] leading-snug text-[#3C3C43] dark:text-[#D1D1D6]">
          {ai.for?.map((x, i) => <p key={`f${i}`}>За: {x}</p>)}
          {ai.against?.map((x, i) => <p key={`a${i}`}>Против: {x}</p>)}
        </div>
      )}
      {more && (
        <button type="button" onClick={() => setOpen((v) => !v)} className="text-[14px] text-[#007AFF] dark:text-[#0A84FF]">
          {open ? 'Свернуть' : 'Доводы'}
        </button>
      )}
    </div>
  );
}

function pluralTips(n: number): string {
  const d = n % 10;
  const dd = n % 100;
  if (d === 1 && dd !== 11) return 'прогноз';
  if (d >= 2 && d <= 4 && (dd < 12 || dd > 14)) return 'прогноза';
  return 'прогнозов';
}

function Tip({ tip }: { tip: ExpertTipItem }) {
  const [open, setOpen] = useState(false);
  const long = (tip.text?.length ?? 0) > 160;
  return (
    <div className="py-3 space-y-1">
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{tip.pick}</p>
        {tip.odds ? <span className="text-[15px] tabular-nums text-[#111111] dark:text-[#F5F5F7]">{tip.odds.toFixed(2)}</span> : null}
      </div>
      <p className="text-[13px] text-[#8E8E93]">
        {[tip.author, tip.stats, tip.result && RESULT[tip.result]].filter(Boolean).join(' · ')}
      </p>
      {tip.text && (
        <p
          onClick={() => long && setOpen((v) => !v)}
          className={`text-[14px] leading-snug text-[#3C3C43] dark:text-[#D1D1D6] ${!open && long ? 'line-clamp-3' : ''}`}
        >
          {tip.text}
        </p>
      )}
      {tip.url && (
        <a href={tip.url} target="_blank" rel="noreferrer" className="text-[14px] text-[#007AFF] dark:text-[#0A84FF]">
          {/youtu\.?be/.test(tip.url) ? 'Смотреть' : 'Читать'}
        </a>
      )}
    </div>
  );
}

/** «Мнения экспертов»: сколько прогнозов за какую сторону и сами прогнозы. На выбор исхода не влияют. */
export function ExpertsBlock({ experts }: { experts?: ExpertsSummary | null }) {
  const [all, setAll] = useState(false);
  if (!experts || experts.count === 0) return null;
  const top = experts.groups[0]?.count ?? 0;
  const tips = all ? experts.tips : experts.tips.slice(0, 3);
  return (
    <section className="space-y-2">
      <h2 className="px-1 text-[15px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
        Мнения экспертов · {experts.count} {pluralTips(experts.count)}
      </h2>
      <div className={`${CARD} px-4`}>
        {experts.ai?.pick && <AiVerdict ai={experts.ai} />}
        {experts.groups.length > 0 && (
          <div className="py-3 flex flex-wrap gap-x-4 gap-y-1 border-b border-black/[0.07] dark:border-white/[0.08]">
            {experts.groups.map((g) => (
              <span
                key={g.key}
                className={`text-[15px] ${g.count === top ? 'font-semibold text-[#111111] dark:text-[#F5F5F7]' : 'text-[#8E8E93]'}`}
              >
                {g.label} <span className="tabular-nums">{g.count}</span>
              </span>
            ))}
          </div>
        )}
        <div className={CARD_DIVIDE}>
          {tips.map((t, i) => (
            <Tip key={`${t.author}-${i}`} tip={t} />
          ))}
        </div>
        {experts.tips.length > 3 && (
          <button
            type="button"
            onClick={() => setAll((v) => !v)}
            className="w-full py-3 text-left text-[15px] text-[#007AFF] dark:text-[#0A84FF] border-t border-black/[0.07] dark:border-white/[0.08] pressable"
          >
            {all ? 'Свернуть' : `Показать ещё ${experts.tips.length - 3}`}
          </button>
        )}
      </div>
      <p className="px-1 text-[13px] text-[#8E8E93] leading-snug">
        Учитываются при отборе: исход, против которого большинство экспертов, в экспресс не берётся.
      </p>
    </section>
  );
}

/** Мнения экспертов в событии экспресса: сколько за наш исход, вывод ИИ и сами прогнозы по нажатию. */
export function LegExperts({ leg }: { leg: ExpressLeg }) {
  const [open, setOpen] = useState(false);
  const card = leg.expertsCard;
  const st = leg.experts;
  if (!st && !card?.count) return null;
  const line = st && st.total > 0
    ? `Эксперты: ${st.support} из ${st.total} ${pluralTips(st.total)} за этот исход${st.against ? `, против — ${st.against}` : ''}`
    : card?.count ? `Мнения экспертов: ${card.count} ${pluralTips(card.count)}` : null;
  return (
    <div className="pt-1 space-y-1">
      {line && <p className="text-[14px] font-semibold text-[#111111] dark:text-[#F5F5F7]">{line}</p>}
      {card?.ai?.pick && <AiVerdict ai={card.ai} />}
      {card && card.tips.length > 0 && (
        <>
          {open && (
            <div className={CARD_DIVIDE}>
              {card.tips.slice(0, 5).map((t, i) => (
                <Tip key={`${t.author}-${i}`} tip={t} />
              ))}
            </div>
          )}
          <button type="button" onClick={() => setOpen((v) => !v)} className="text-[14px] text-[#007AFF] dark:text-[#0A84FF]">
            {open ? 'Скрыть прогнозы' : 'Прогнозы экспертов'}
          </button>
        </>
      )}
    </div>
  );
}
