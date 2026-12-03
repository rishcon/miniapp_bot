import { useState } from 'react';
import { RationalePoint } from '../../types/analytics';

/**
 * «Почему этот исход»: доводы с числами. За — обычным текстом, против — с пометкой «Против», нейтральное — серым.
 * Без значков и цветных точек: смысл несёт текст.
 */
export function WhyList({ points }: { points?: RationalePoint[] | null }) {
  if (!points || points.length === 0) return null;
  return (
    <ul className="space-y-1.5">
      {points.map((p, i) => (
        <li
          key={`${p.kind}-${i}`}
          className={`text-[15px] leading-snug ${
            p.stance === 'for'
              ? 'text-[#111111] dark:text-[#F5F5F7]'
              : 'text-[#6E6E73] dark:text-[#98989F]'
          }`}
        >
          {p.stance === 'against' && <span className="font-semibold text-[#3C3C43] dark:text-[#D1D1D6]">Против · </span>}
          {p.text}
          {p.url && (
            <a href={p.url} target="_blank" rel="noreferrer" className="ml-1 text-[#007AFF] dark:text-[#0A84FF]">
              Читать
            </a>
          )}
        </li>
      ))}
    </ul>
  );
}

/** Факты под описанием прогноза — свёрнуты, по нажатию «На чём основано». */
export function WhyDetails({ points, defaultOpen = false }: { points?: RationalePoint[] | null; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  if (!points || points.length === 0) return null;
  return (
    <div className="space-y-2">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="text-[14px] font-medium text-[#007AFF] dark:text-[#0A84FF] pressable"
      >
        {open ? 'Скрыть факты' : `На чём основано · ${points.length}`}
      </button>
      {open && <WhyList points={points} />}
    </div>
  );
}
