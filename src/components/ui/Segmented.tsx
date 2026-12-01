import { triggerHaptic } from '../../services/telegram';

/** Сегмент-контрол iOS: подложка выбранного пункта плавно переезжает. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  className = '',
}: {
  options: ReadonlyArray<{ id: T; label: string }>;
  value: T | null;
  onChange: (id: T) => void;
  label?: string;
  className?: string;
}) {
  const index = options.findIndex((o) => o.id === value);
  const width = 100 / options.length;
  return (
    <div
      role="tablist"
      aria-label={label}
      className={`relative grid p-[2px] rounded-[9px] bg-[#7676801F] dark:bg-[#7676803D] ${className}`}
      style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}
    >
      <span
        aria-hidden="true"
        className="absolute top-[2px] bottom-[2px] rounded-[7px] bg-white dark:bg-[#636366] transition-[transform,opacity] duration-300"
        style={{
          left: 2,
          width: `calc(${width}% - ${4 / options.length}px)`,
          transform: `translateX(calc(${Math.max(index, 0) * 100}% + ${Math.max(index, 0) * (4 / options.length)}px))`,
          opacity: index < 0 ? 0 : 1,
          transitionTimingFunction: 'var(--ios-ease)',
        }}
      />
      {options.map((o) => {
        const active = o.id === value;
        return (
          <button
            key={o.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => {
              if (active) return;
              triggerHaptic('selection');
              onChange(o.id);
            }}
            className={`relative z-[1] min-h-[30px] px-2 text-[13px] leading-none truncate transition-colors duration-200 ${
              active ? 'font-semibold text-[#111111] dark:text-white' : 'font-medium text-[#3C3C43] dark:text-[#EBEBF5]/80'
            }`}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
