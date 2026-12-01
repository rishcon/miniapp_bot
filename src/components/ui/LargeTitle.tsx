import { ReactNode, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';

/**
 * Крупный заголовок iOS: при прокрутке вниз сверху появляется компактная полоса с размытием
 * и коротким названием; крупный заголовок уходит вместе со страницей.
 */
export function LargeTitle({
  title,
  compactTitle,
  subtitle,
  actions,
}: {
  title: ReactNode;
  /** Название в компактной полосе (по умолчанию — title, если это строка). */
  compactTitle?: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const onScroll = () => setCompact(window.scrollY > 44);
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  return (
    <>
      {createPortal(
      <div
        aria-hidden={!compact}
        className={`md:hidden fixed top-0 left-0 right-0 z-20 safe-top bg-white/80 dark:bg-black/75 backdrop-blur-xl transition-opacity duration-200 ${
          compact ? 'opacity-100' : 'opacity-0 pointer-events-none'
        }`}
      >
        <div className="h-11 px-4 flex items-center justify-center relative border-b border-black/[0.08] dark:border-white/[0.1]">
          <span className="text-[17px] font-semibold tracking-tight text-[#111111] dark:text-[#F5F5F7] truncate max-w-[70%]">
            {compactTitle ?? (typeof title === 'string' ? title : '')}
          </span>
          {actions && <div className="absolute right-2 top-0 h-11 flex items-center">{actions}</div>}
        </div>
      </div>,
        document.body,
      )}

      <header className="flex items-end justify-between gap-3 pt-2">
        <div className="min-w-0">
          <h1 className="text-[34px] leading-[1.1] font-bold tracking-[-0.02em] text-[#111111] dark:text-[#F5F5F7]">
            {title}
          </h1>
          {subtitle && <div className="mt-1 text-[13px] text-[#6E6E73] dark:text-[#8E8E93]">{subtitle}</div>}
        </div>
        {actions && <div className="shrink-0 flex items-center pb-1">{actions}</div>}
      </header>
    </>
  );
}
