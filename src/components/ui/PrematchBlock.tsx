import { ExpressPrediction } from '../../types/analytics';
import { CARD, CARD_DIVIDE } from './ExpressCard';

/** «Предматчевый анализ»: проверка за 30 минут до первого матча — плюсы и минусы каждой ставки текстом. */
export function PrematchSection({ express, timeLabel, started, onReplace }: {
  express: ExpressPrediction;
  timeLabel: string;
  started: boolean;
  /** Открыть варианты замены события; нет — заменить уже нельзя. */
  onReplace?: (matchId: string) => void;
}) {
  const reviewed = express.legs.filter((l) => l.prematch);
  if (!reviewed.length && started) return null;
  return (
    <section aria-label="Предматчевый анализ" className="space-y-3">
      <h2 className="px-1 text-[20px] font-bold tracking-tight text-[#111111] dark:text-[#F5F5F7]">Предматчевый анализ</h2>
      {!reviewed.length ? (
        <p className="px-1 text-[15px] leading-relaxed text-[#6E6E73] dark:text-[#8E8E93]">
          Появится в {timeLabel} — за 30 минут до первого матча: свежие новости, составы и кэфы, плюсы и минусы каждой ставки.
        </p>
      ) : (
        <div className={`${CARD} ${CARD_DIVIDE}`}>
          {express.legs.map((leg) => {
            const r = leg.prematch;
            if (!r) return null;
            const empty = !r.pros.length && !r.cons.length;
            return (
              <div key={leg.id} className="px-4 py-3.5 space-y-2.5">
                <p className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
                  {leg.outcomeText}
                  <span className="block text-[13px] font-normal text-[#8E8E93]">
                    {leg.participantA} — {leg.participantB}
                  </span>
                </p>
                {r.pros.length > 0 && <Items title="Плюсы" sign="+" items={r.pros} tone="text-[#157A36] dark:text-[#30D158]" />}
                {r.cons.length > 0 && <Items title="Минусы" sign="−" items={r.cons} tone="text-[#D70015] dark:text-[#FF453A]" />}
                {empty && <p className="text-[15px] text-[#3C3C43] dark:text-[#D1D1D6]">Важных новостей за и против не найдено.</p>}
                {(r.info.length > 0 || !r.newsChecked) && (
                  <p className="text-[13px] leading-snug text-[#8E8E93]">
                    {[...r.info, ...(r.newsChecked ? [] : ['Свежий поиск новостей не удался — показаны новости утренней проверки.'])].join(' ')}
                  </p>
                )}
                {r.doubt && onReplace && leg.status !== 'cancelled' && (
                  <button
                    type="button"
                    onClick={() => onReplace(leg.matchId)}
                    className="min-h-[44px] text-[16px] font-semibold text-[#007AFF] dark:text-[#0A84FF] pressable"
                  >
                    Заменить событие
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
      {reviewed.length > 0 && (
        <p className="px-1 text-[12px] text-[#8E8E93]">
          Проверено в {timeLabel}. Плюсы и минусы только подсказывают — событие из экспресса не убирается, решение за вами.
        </p>
      )}
    </section>
  );
}

function Items({ title, sign, items, tone }: { title: string; sign: string; items: { text: string; url?: string }[]; tone: string }) {
  return (
    <div className="space-y-1">
      <p className={`text-[13px] font-semibold uppercase tracking-wide ${tone}`}>{title}</p>
      <ul className="space-y-1.5">
        {items.map((it, i) => (
          <li key={i} className="flex gap-2 text-[15px] leading-snug text-[#111111] dark:text-[#F5F5F7]">
            <span className={`shrink-0 w-3 font-semibold ${tone}`} aria-hidden="true">{sign}</span>
            <span>
              {it.text}
              {it.url && (
                <a href={it.url} target="_blank" rel="noreferrer" className="ml-1 text-[13px] text-[#0A84FF]">
                  источник
                </a>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
