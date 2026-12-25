import { useCallback, useEffect, useState } from 'react';
import { sportiqApi } from '../services/api';
import { HistoryStatus, TrackPeriod, TrackRecordData, TrackReplacedLeg, TrackSummary } from '../types/analytics';
import { formatDisplayDate, HISTORY_STATUS_LABELS } from '../utils/analyticsLogic';
import { CARD, CARD_DIVIDE, TINT } from './ui/ExpressCard';
import { Segmented } from './ui/Segmented';

/** «Учёт»: сколько прошло и сколько ожидалось по рынку, итог при одинаковой ставке, польза замен. */
const MUTED = 'text-[#6E6E73] dark:text-[#8E8E93]';
const INK = 'text-[#111111] dark:text-[#F5F5F7]';

const VERDICT: Record<TrackSummary['verdict'], string> = {
  few: 'Результатов пока мало, выводы делать рано.',
  normal: 'Разница с ожиданием в пределах обычного везения.',
  better: 'Прошло заметно больше, чем ожидалось.',
  worse: 'Прошло заметно меньше, чем ожидалось.',
};

function money(v: number): string {
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}`;
}

function num(v: number): string {
  return v.toFixed(1);
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="px-4 py-3 flex items-baseline justify-between gap-3 text-[16px]">
      <span className={MUTED}>{label}</span>
      <span className={`font-semibold tabular-nums shrink-0 ${INK}`}>{value}</span>
    </div>
  );
}

function Legs({ title, legs, status }: { title: string; legs: TrackReplacedLeg[]; status: HistoryStatus }) {
  return (
    <div className={`px-4 py-3 space-y-1.5 ${TINT[status].bg}`}>
      <div className="flex items-baseline justify-between gap-3 text-[15px]">
        <span className={`font-semibold ${INK}`}>{title}</span>
        <span className={`shrink-0 ${MUTED}`}>{HISTORY_STATUS_LABELS[status]}</span>
      </div>
      {legs.map((l) => (
        <div key={`${l.participantA}-${l.participantB}-${l.outcomeText}`} className="text-[15px] leading-snug">
          <div className={`flex items-baseline justify-between gap-3 ${INK}`}>
            <span>
              {l.participantA} — {l.participantB}
            </span>
            <span className="tabular-nums shrink-0">{l.odds.toFixed(2)}</span>
          </div>
          <div className={MUTED}>
            {l.outcomeText} · {HISTORY_STATUS_LABELS[l.status].toLowerCase()}
          </div>
        </div>
      ))}
    </div>
  );
}

function Period({ p }: { p: TrackPeriod }) {
  const e = p.expresses;
  const r = p.replacements;
  if (e.decided === 0 && r.items.length === 0) {
    return <p className={`py-8 text-center text-[16px] ${MUTED}`}>Рассчитанных экспрессов пока нет.</p>;
  }
  return (
    <div className="space-y-6">
      <section aria-label="Прошло и ожидалось" className="space-y-3">
        <div>
          <div className={`text-[15px] ${MUTED}`}>Прошло экспрессов</div>
          <div className={`text-[40px] leading-tight font-bold tracking-tight tabular-nums ${INK}`}>
            {e.won} из {e.decided}
          </div>
          <div className={`text-[15px] ${MUTED}`}>{VERDICT[e.verdict]}</div>
          {(p.events.verdict === 'worse' || p.events.verdict === 'better') && p.events.verdict !== e.verdict && (
            <div className={`text-[15px] ${MUTED}`}>
              По отдельным событиям прошло заметно {p.events.verdict === 'worse' ? 'меньше' : 'больше'}, чем ожидалось.
            </div>
          )}
        </div>
        <div className={`${CARD} ${CARD_DIVIDE}`}>
          <Row label="Ожидалось по рынку" value={num(e.expected)} />
          <Row label="Итог при ставке 1 на каждый" value={money(e.profit)} />
          <Row label="События: прошло" value={`${p.events.won} из ${p.events.decided}`} />
          <Row label="События: ожидалось" value={num(p.events.expected)} />
          {e.pending > 0 && <Row label="Ждут итога" value={String(e.pending)} />}
        </div>
      </section>

      {r.items.length > 0 && (
        <section aria-label="Замены событий" className="space-y-3">
          <h3 className={`text-[18px] font-bold tracking-tight ${INK}`}>Замены событий</h3>
          {r.final.decided > 0 && (
            <div className={`${CARD} ${CARD_DIVIDE}`}>
              <Row label="Без замен прошло бы" value={`${r.bot.won} из ${r.bot.decided}`} />
              <Row label="С заменами прошло" value={`${r.final.won} из ${r.final.decided}`} />
              <Row label="Итог без замен" value={money(r.bot.profit)} />
              <Row label="Итог с заменами" value={money(r.final.profit)} />
            </div>
          )}
          {r.items.map((i) => (
            <div key={`${i.date}-${i.title}`} className="space-y-1.5">
              <div className={`px-1 text-[15px] ${MUTED}`}>
                {formatDisplayDate(i.date)} · {i.title}
              </div>
              <div className={`${CARD} ${CARD_DIVIDE}`}>
                <Legs title={`Было · кэф ${i.botOdds.toFixed(2)}`} legs={i.removed} status={i.botStatus} />
                <Legs title={`Стало · кэф ${i.finalOdds.toFixed(2)}`} legs={i.added} status={i.finalStatus} />
              </div>
            </div>
          ))}
        </section>
      )}

      {p.variants && p.variants.length > 0 && (
        <section aria-label="Запасные варианты отбора" className="space-y-3">
          <div>
            <h3 className={`text-[18px] font-bold tracking-tight ${INK}`}>Запасные варианты отбора</h3>
            <p className={`text-[15px] ${MUTED}`}>
              Видят только администраторы. Сравнение с выбором бота на тех же сборках, до замен.
            </p>
          </div>
          <div className={`${CARD} ${CARD_DIVIDE}`}>
            {p.variants.map((v) => (
              <div key={v.id} className="px-4 py-3 space-y-1">
                <div className={`text-[16px] font-semibold ${INK}`}>{v.label}</div>
                <div className={`flex justify-between gap-3 text-[15px] tabular-nums ${INK}`}>
                  <span>
                    Вариант: {v.variant.won} из {v.variant.decided}
                  </span>
                  <span>{money(v.variant.profit)}</span>
                </div>
                <div className={`flex justify-between gap-3 text-[15px] tabular-nums ${MUTED}`}>
                  <span>
                    Бот: {v.bot.won} из {v.bot.decided}
                  </span>
                  <span>{money(v.bot.profit)}</span>
                </div>
                <div className={`text-[14px] ${MUTED}`}>
                  {v.different === 0 ? 'Выбор ни разу не отличался' : `Выбор отличался: ${v.different}`}
                  {v.skipped > 0 && ` · из них без экспресса: ${v.skipped}`}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

export function TrackRecord({ reloadKey }: { reloadKey: unknown }) {
  const [data, setData] = useState<TrackRecordData | null>(null);
  const [failed, setFailed] = useState(false);
  const [period, setPeriod] = useState<TrackPeriod['id']>('current');

  const load = useCallback(async () => {
    try {
      setData(await sportiqApi.fetchTrackRecord());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load, reloadKey]);

  if (failed && !data) {
    return (
      <div className="py-10 text-center space-y-2">
        <p className={`text-[16px] ${MUTED}`}>Не удалось загрузить учёт.</p>
        <button type="button" onClick={() => void load()} className="min-h-[44px] px-3 text-[16px] text-[#007AFF] dark:text-[#0A84FF]">
          Повторить
        </button>
      </div>
    );
  }
  if (!data) return <p className={`py-10 text-center text-[16px] ${MUTED}`}>Загрузка…</p>;

  const current = data.periods.find((p) => p.id === period) ?? data.periods[0];
  const since = formatDisplayDate(data.rulesSince).slice(0, 5);
  return (
    <div className="space-y-5">
      <Segmented
        label="Период учёта"
        value={period}
        onChange={setPeriod}
        options={[
          { id: 'current', label: `С ${since}` },
          { id: 'before', label: `До ${since}` },
          { id: 'all', label: 'Всё время' },
        ]}
      />
      <Period p={current} />
      <p className={`text-[13px] ${MUTED}`}>
        {since} изменились правила отбора. Считаются экспрессы бота, свои экспрессы не входят. «Ожидалось» — сколько
        должно было пройти по оценке контор без их маржи.
      </p>
    </div>
  );
}
