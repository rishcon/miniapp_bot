import { ReactNode, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { triggerHaptic } from '../../services/telegram';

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

const EXIT_MS = 260;
const DISMISS_PX = 110;

/** Нижняя панель iOS: выезжает снизу, закрывается анимацией, тянется вниз за полоску/заголовок. */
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
  const [mounted, setMounted] = useState(open);
  const [leaving, setLeaving] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y0: number; t0: number; dy: number } | null>(null);

  useEffect(() => {
    if (open) {
      setMounted(true);
      setLeaving(false);
      return;
    }
    if (!mounted) return;
    setLeaving(true);
    const t = window.setTimeout(() => {
      setMounted(false);
      setLeaving(false);
    }, EXIT_MS);
    return () => window.clearTimeout(t);
  }, [open, mounted]);

  useEffect(() => {
    if (!mounted) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [mounted, onClose]);

  if (!mounted) return null;

  const setY = (y: number, animate: boolean) => {
    const el = panel.current;
    if (!el) return;
    el.style.transition = animate ? `transform ${EXIT_MS}ms var(--ios-ease)` : 'none';
    el.style.transform = y ? `translate3d(0,${y}px,0)` : '';
  };
  const dragHandlers = {
    onTouchStart: (e: React.TouchEvent) => {
      drag.current = { y0: e.touches[0].clientY, t0: performance.now(), dy: 0 };
    },
    onTouchMove: (e: React.TouchEvent) => {
      const d = drag.current;
      if (!d) return;
      d.dy = Math.max(0, e.touches[0].clientY - d.y0);
      setY(d.dy, false);
    },
    onTouchEnd: () => {
      const d = drag.current;
      drag.current = null;
      if (!d) return;
      const v = d.dy / Math.max(1, performance.now() - d.t0);
      if (d.dy > DISMISS_PX || v > 0.6) {
        triggerHaptic('light');
        onClose();
      } else {
        setY(0, true);
      }
    },
  };

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-end justify-center md:items-center"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div
        className={`fixed inset-0 bg-black/40 transition-opacity duration-[260ms] ${leaving ? 'opacity-0' : 'backdrop-enter'}`}
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        ref={panel}
        className={`relative z-10 w-full max-w-lg rounded-t-[14px] md:rounded-[14px] bg-white dark:bg-[#1C1C1E] max-h-[86vh] flex flex-col safe-bottom ${
          leaving ? 'sheet-leave' : 'sheet-enter'
        }`}
      >
        <div {...dragHandlers} className="touch-none">
          <div className="pt-2 pb-1 flex justify-center md:hidden" aria-hidden="true">
            <span className="w-9 h-[5px] rounded-full bg-[#C7C7CC] dark:bg-[#48484A]" />
          </div>
          <div className="px-4 pb-2.5 pt-1 flex items-center justify-between gap-2 border-b border-[#E5E5EA] dark:border-[#38383A]">
            {onReset ? (
              <button type="button" onClick={onReset} className="min-h-[38px] px-1 text-[16px] text-[#007AFF] dark:text-[#0A84FF] shrink-0">
                {resetLabel}
              </button>
            ) : applyLabel === 'Закрыть' ? (
              <span className="w-14 shrink-0" aria-hidden="true" />
            ) : (
              <button type="button" onClick={onClose} className="min-h-[38px] px-1 text-[16px] text-[#007AFF] dark:text-[#0A84FF] shrink-0">
                Закрыть
              </button>
            )}
            <h2 className="text-[17px] font-semibold text-[#1C1C1E] dark:text-[#F2F2F7] truncate">{title}</h2>
            <button
              type="button"
              onClick={onApply ?? onClose}
              className="min-h-[38px] px-1 text-[16px] font-semibold text-[#007AFF] dark:text-[#0A84FF]"
            >
              {applyLabel}
            </button>
          </div>
        </div>

        <div className="overflow-y-auto overscroll-contain px-4 py-4 space-y-4">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
