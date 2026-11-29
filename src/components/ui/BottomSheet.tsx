import { ReactNode, useEffect } from 'react';

interface BottomSheetProps {
  open: boolean;
  title: string;
  onClose: () => void;
  onReset?: () => void;
  resetLabel?: string;
  applyLabel?: string;
  onApply?: () => void;
  children: ReactNode;
}

export function BottomSheet({
  open,
  title,
  onClose,
  onReset,
  resetLabel = 'Сбросить',
  applyLabel = 'Готово',
  onApply,
  children,
}: BottomSheetProps) {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center md:items-center"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      {/* Затемнение фона */}
      <div
        className="fixed inset-0 bg-black/40 backdrop-blur-[2px] backdrop-enter"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Выдвижная панель в стиле iOS */}
      <div className="relative z-10 w-full max-w-lg rounded-t-[18px] md:rounded-[18px] bg-white dark:bg-[#1C1C1E] border-t md:border border-[#E5E5EA] dark:border-[#2C2C2E] shadow-xl sheet-enter max-h-[84vh] flex flex-col safe-bottom">
        {/* Полоска захвата */}
        <div className="pt-2.5 pb-1 flex justify-center md:hidden" aria-hidden="true">
          <span className="w-9 h-1 rounded-full bg-[#C7C7CC] dark:bg-[#48484A]" />
        </div>

        {/* Заголовок панели */}
        <div className="px-4 py-2.5 flex items-center justify-between gap-2 border-b border-[#E5E5EA] dark:border-[#38383A]">
          {onReset ? (
            <button
              type="button"
              onClick={onReset}
              className="min-h-[38px] px-1 text-[15px] text-[#007AFF] dark:text-[#0A84FF] font-normal shrink-0"
            >
              {resetLabel}
            </button>
          ) : applyLabel === 'Закрыть' ? (
            <span className="w-14 shrink-0" aria-hidden="true" />
          ) : (
            <button
              type="button"
              onClick={onClose}
              className="min-h-[38px] px-1 text-[15px] text-[#007AFF] dark:text-[#0A84FF] font-normal shrink-0"
            >
              Закрыть
            </button>
          )}

          <h2 className="text-[16px] font-semibold text-[#1C1C1E] dark:text-[#F2F2F7] truncate">
            {title}
          </h2>

          <button
            type="button"
            onClick={onApply ?? onClose}
            className="min-h-[38px] px-1 text-[15px] font-semibold text-[#007AFF] dark:text-[#0A84FF]"
          >
            {applyLabel}
          </button>
        </div>

        {/* Содержимое */}
        <div className="overflow-y-auto px-4 py-4 space-y-4">{children}</div>
      </div>
    </div>
  );
}
