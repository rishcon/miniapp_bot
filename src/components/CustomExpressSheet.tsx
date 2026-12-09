import { useEffect, useState } from 'react';
import { triggerHaptic } from '../services/telegram';
import { CustomExpressParams, CustomMarket, CustomRisk, SportId } from '../types/analytics';
import { shiftIsoDate, SPORT_LABELS } from '../utils/analyticsLogic';
import { BottomSheet } from './ui/BottomSheet';
import { Segmented } from './ui/Segmented';

const RISKS: ReadonlyArray<{ id: CustomRisk; label: string; hint: string }> = [
  { id: 'safe', label: 'Надёжнее', hint: 'Кэф события 1.25–1.70: фавориты, ниже общий кэф' },
  { id: 'balance', label: 'Баланс', hint: 'Кэф события 1.40–2.10' },
  { id: 'bold', label: 'Выше кэф', hint: 'Кэф события 1.80–2.60: выше выигрыш, ниже проходимость' },
];
const MARKETS: ReadonlyArray<{ id: CustomMarket; label: string }> = [
  { id: 'win', label: 'Победа' },
  { id: 'total', label: 'Тотал' },
  { id: 'handicap', label: 'Фора' },
  { id: 'individual_total', label: 'Инд. тотал' },
  { id: 'btts', label: 'Обе забьют' },
];
const TOTALS = [
  { id: '2', label: '2.0' },
  { id: '2.5', label: '2.5' },
  { id: '3', label: '3.0' },
  { id: '4', label: '4.0' },
  { id: '5', label: '5.0' },
] as const;
const LEGS = [
  { id: '2', label: '2' },
  { id: '3', label: '3' },
  { id: '4', label: '4' },
] as const;

function Chip({ active, label, onClick }: { active: boolean; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={() => {
        triggerHaptic('selection');
        onClick();
      }}
      className={`min-h-[36px] px-3.5 rounded-full text-[15px] transition-colors pressable ${
        active ? 'bg-[#007AFF] dark:bg-[#0A84FF] text-white' : 'bg-[#7676801F] dark:bg-[#7676803D] text-[#111111] dark:text-[#F5F5F7]'
      }`}
    >
      {label}
    </button>
  );
}

function Field({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      <p className="px-1 text-[13px] font-semibold text-[#8E8E93]">{title}</p>
      {children}
    </div>
  );
}

export function CustomExpressSheet({
  open,
  onClose,
  todayDate,
  initialDate,
  sports,
  onBuild,
}: {
  open: boolean;
  onClose: () => void;
  todayDate: string;
  initialDate: string;
  sports: SportId[];
  onBuild: (params: CustomExpressParams) => Promise<void>;
}) {
  const tomorrow = shiftIsoDate(todayDate, 1);
  const [date, setDate] = useState(initialDate === tomorrow ? tomorrow : todayDate);
  const [picked, setPicked] = useState<SportId[]>(sports);
  const [legs, setLegs] = useState<'2' | '3' | '4'>('3');
  const [total, setTotal] = useState<'2' | '2.5' | '3' | '4' | '5'>('3');
  const [markets, setMarkets] = useState<CustomMarket[]>(['win', 'total', 'handicap']);
  const [risk, setRisk] = useState<CustomRisk>('balance');
  const [building, setBuilding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setError(null);
      setDate(initialDate === tomorrow ? tomorrow : todayDate);
    }
  }, [open, initialDate, todayDate, tomorrow]);

  const toggle = <T,>(list: T[], value: T): T[] => (list.includes(value) ? list.filter((x) => x !== value) : [...list, value]);

  const submit = async () => {
    if (building) return;
    if (picked.length === 0) return setError('Выберите хотя бы один вид спорта.');
    if (markets.length === 0) return setError('Выберите хотя бы один тип исхода.');
    setBuilding(true);
    setError(null);
    try {
      await onBuild({ date, sports: picked, legs: Number(legs) as 2 | 3 | 4, minTotal: Number(total), markets, risk });
      triggerHaptic('success');
      onClose();
    } catch (e) {
      triggerHaptic('medium');
      setError(e instanceof Error ? e.message : 'Не удалось собрать экспресс.');
    } finally {
      setBuilding(false);
    }
  };

  return (
    <BottomSheet
      open={open}
      title="Свой экспресс"
      onClose={onClose}
      applyLabel={building ? 'Собираю…' : 'Собрать'}
      onApply={() => void submit()}
    >
      <Field title="День">
        <Segmented
          options={[
            { id: todayDate, label: 'Сегодня' },
            { id: tomorrow, label: 'Завтра' },
          ]}
          value={date}
          onChange={setDate}
          label="День"
        />
      </Field>

      <Field title="Виды спорта">
        <div className="flex flex-wrap gap-2">
          {sports.map((s) => (
            <Chip key={s} active={picked.includes(s)} label={SPORT_LABELS[s]} onClick={() => setPicked((p) => toggle(p, s))} />
          ))}
        </div>
      </Field>

      <Field title="Событий в экспрессе">
        <Segmented options={LEGS} value={legs} onChange={setLegs} label="Событий" />
      </Field>

      <Field title="Общий кэф не меньше">
        <Segmented options={TOTALS} value={total} onChange={setTotal} label="Общий кэф" />
      </Field>

      <Field title="Исходы">
        <div className="flex flex-wrap gap-2">
          {MARKETS.map((m) => (
            <Chip key={m.id} active={markets.includes(m.id)} label={m.label} onClick={() => setMarkets((x) => toggle(x, m.id))} />
          ))}
        </div>
      </Field>

      <Field title="Риск">
        <Segmented options={RISKS} value={risk} onChange={setRisk} label="Риск" />
        <p className="px-1 text-[13px] text-[#8E8E93]">{RISKS.find((r) => r.id === risk)?.hint}</p>
      </Field>

      <p className="px-1 text-[13px] text-[#8E8E93] leading-snug">
        Отбор тот же, что у бота: самые вероятные по рынку исходы. Общий кэф считается отдельно у 1xBet, Winline и
        Olimpbet — экспресс оформляется у конторы с наибольшим. Только матчи, которые ещё не начались. Проверка новостей ИИ для своего экспресса не выполняется.
      </p>

      {error && (
        <p role="alert" className="px-1 text-[15px] text-[#111111] dark:text-[#F5F5F7]">
          {error}
        </p>
      )}

      <button
        type="button"
        disabled={building}
        onClick={() => void submit()}
        className="w-full min-h-[50px] rounded-[14px] bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[17px] font-semibold pressable disabled:opacity-60"
      >
        {building ? 'Собираю…' : 'Собрать экспресс'}
      </button>
    </BottomSheet>
  );
}
