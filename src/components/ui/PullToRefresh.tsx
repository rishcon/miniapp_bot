import { ReactNode, useRef, useState } from 'react';
import { IoArrowDown, IoRefresh } from 'react-icons/io5';
import { triggerHaptic } from '../../services/telegram';

interface PullToRefreshProps {
  onRefresh: () => Promise<void> | void;
  children: ReactNode;
}

const THRESHOLD_PX = 64;

export function PullToRefresh({ onRefresh, children }: PullToRefreshProps) {
  const startYRef = useRef<number | null>(null);
  const [pullDistance, setPullDistance] = useState(0);
  const [refreshing, setRefreshing] = useState(false);

  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    if (refreshing) return;
    if (window.scrollY <= 2) {
      startYRef.current = e.touches[0].clientY;
    } else {
      startYRef.current = null;
    }
  };

  const handleTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    if (startYRef.current === null || refreshing) return;
    const delta = e.touches[0].clientY - startYRef.current;
    if (delta > 0 && window.scrollY <= 2) {
      const damped = Math.min(88, Math.round(delta * 0.45));
      setPullDistance(damped);
    } else {
      setPullDistance(0);
    }
  };

  const handleTouchEnd = async () => {
    if (startYRef.current === null) return;
    startYRef.current = null;

    if (pullDistance >= THRESHOLD_PX && !refreshing) {
      triggerHaptic('light');
      setRefreshing(true);
      setPullDistance(44);
      try {
        await onRefresh();
      } finally {
        setRefreshing(false);
        setPullDistance(0);
      }
    } else {
      setPullDistance(0);
    }
  };

  const readyToTrigger = pullDistance >= THRESHOLD_PX;

  return (
    <div
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={() => void handleTouchEnd()}
      onTouchCancel={() => {
        startYRef.current = null;
        setPullDistance(0);
      }}
    >
      {(pullDistance > 6 || refreshing) && (
        <div
          className="overflow-hidden flex items-center justify-center gap-2 text-[12px] text-[#6E6E73] dark:text-[#8E8E93] transition-all duration-150"
          style={{ height: `${refreshing ? 44 : pullDistance}px` }}
          aria-live="polite"
        >
          {refreshing ? (
            <>
              <IoRefresh className="w-3.5 h-3.5 animate-spin text-[#007AFF] dark:text-[#0A84FF]" aria-hidden="true" />
              <span>Обновление данных…</span>
            </>
          ) : (
            <>
              <IoArrowDown
                className={`w-3.5 h-3.5 transition-transform duration-150 ${
                  readyToTrigger ? 'rotate-180 text-[#007AFF] dark:text-[#0A84FF]' : ''
                }`}
                aria-hidden="true"
              />
              <span>
                {readyToTrigger ? 'Отпустите для обновления' : 'Потяните для обновления'}
              </span>
            </>
          )}
        </div>
      )}
      {children}
    </div>
  );
}
