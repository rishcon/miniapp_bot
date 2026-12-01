import { MutableRefObject, ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { triggerHaptic } from '../../services/telegram';

/**
 * Экран «вглубь» в стиле iOS: въезжает справа поверх списка (список сохраняет прокрутку),
 * закрывается обратным движением — кнопкой «Назад», кнопкой Telegram или свайпом от левого края.
 */
const EDGE_PX = 28; // свайп назад начинается только от левого края
const CLOSE_RATIO = 0.33; // доля ширины или быстрый жест — закрыть
const DURATION_MS = 320;

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

export function PushPage({
  children,
  onClosed,
  closeRef,
  depth = 0,
  label,
}: {
  children: (close: () => void) => ReactNode;
  /** Вызывается после анимации закрытия — снять выбранный матч/экспресс. */
  onClosed: () => void;
  /** Сюда кладётся функция закрытия (для кнопки «Назад» Telegram). */
  closeRef?: MutableRefObject<(() => void) | null>;
  depth?: number;
  label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [phase, setPhase] = useState<'enter' | 'shown' | 'closing'>('enter');
  const drag = useRef<{ x0: number; t0: number; dx: number; active: boolean } | null>(null);
  const closing = useRef(false);

  const setX = (x: number, animate: boolean) => {
    const el = ref.current;
    if (!el) return;
    el.style.transition = animate ? `transform ${DURATION_MS}ms var(--ios-ease)` : 'none';
    el.style.transform = `translate3d(${x}px,0,0)`;
  };

  const close = useCallback(() => {
    if (closing.current) return;
    closing.current = true;
    setPhase('closing');
    if (prefersReducedMotion()) {
      onClosed();
      return;
    }
    setX(ref.current?.offsetWidth ?? window.innerWidth, true);
    window.setTimeout(onClosed, DURATION_MS - 20);
  }, [onClosed]);

  useEffect(() => {
    if (closeRef) closeRef.current = close;
    return () => {
      if (closeRef && closeRef.current === close) closeRef.current = null;
    };
  }, [close, closeRef]);

  useEffect(() => {
    const t = window.setTimeout(() => setPhase((p) => (p === 'enter' ? 'shown' : p)), DURATION_MS);
    return () => window.clearTimeout(t);
  }, []);

  const onTouchStart = (e: React.TouchEvent) => {
    const t = e.touches[0];
    if (t.clientX > EDGE_PX || closing.current) return;
    drag.current = { x0: t.clientX, t0: performance.now(), dx: 0, active: true };
  };
  const onTouchMove = (e: React.TouchEvent) => {
    const d = drag.current;
    if (!d?.active) return;
    d.dx = Math.max(0, e.touches[0].clientX - d.x0);
    setX(d.dx, false);
  };
  const onTouchEnd = () => {
    const d = drag.current;
    drag.current = null;
    if (!d?.active) return;
    const width = ref.current?.offsetWidth ?? window.innerWidth;
    const velocity = d.dx / Math.max(1, performance.now() - d.t0); // px/ms
    if (d.dx > width * CLOSE_RATIO || velocity > 0.6) {
      triggerHaptic('light');
      close();
    } else {
      setX(0, true);
    }
  };

  return (
    <div
      ref={ref}
      role="dialog"
      aria-label={label}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onTouchCancel={onTouchEnd}
      style={{ zIndex: 30 + depth }}
      className={`fixed inset-0 overflow-y-auto overscroll-contain bg-white dark:bg-black safe-top pb-24 md:pb-8 ${
        phase === 'enter' ? 'push-enter' : ''
      }`}
    >
      <div className="max-w-3xl mx-auto">{children(close)}</div>
    </div>
  );
}
