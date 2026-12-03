import { ThemeMode } from '../types/analytics';

export interface TelegramSafeAreaInset {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export interface TelegramWebApp {
  initData: string;
  initDataUnsafe?: {
    user?: {
      id: number;
      first_name: string;
      last_name?: string;
      username?: string;
    };
  };
  version: string;
  platform: string;
  colorScheme: 'light' | 'dark';
  themeParams: {
    bg_color?: string;
    secondary_bg_color?: string;
    text_color?: string;
    hint_color?: string;
    link_color?: string;
    button_color?: string;
    button_text_color?: string;
    header_bg_color?: string;
  };
  isExpanded: boolean;
  viewportHeight: number;
  viewportStableHeight: number;
  safeAreaInset?: TelegramSafeAreaInset;
  contentSafeAreaInset?: TelegramSafeAreaInset;
  BackButton: {
    isVisible: boolean;
    show: () => void;
    hide: () => void;
    onClick: (cb: () => void) => void;
    offClick: (cb: () => void) => void;
  };
  HapticFeedback?: {
    impactOccurred: (style: 'light' | 'medium' | 'heavy' | 'rigid' | 'soft') => void;
    notificationOccurred?: (type: 'error' | 'success' | 'warning') => void;
    selectionChanged: () => void;
  };
  ready: () => void;
  expand: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  /** Bot API 8.0: окно «выберите чат» для сообщения, подготовленного ботом (savePreparedInlineMessage). */
  shareMessage?: (msgId: string, callback?: (sent: boolean) => void) => void;
  /** Bot API 8.0: системное окно загрузки/сохранения файла. */
  downloadFile?: (params: { url: string; file_name: string }, callback?: (accepted: boolean) => void) => void;
  openTelegramLink?: (url: string) => void;
  setHeaderColor?: (color: string) => void;
  setBackgroundColor?: (color: string) => void;
  onEvent?: (eventType: string, callback: () => void) => void;
  offEvent?: (eventType: string, callback: () => void) => void;
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: TelegramWebApp;
    };
  }
}

export function getTelegramWebApp(): TelegramWebApp | null {
  if (typeof window === 'undefined') return null;
  const tg = window.Telegram?.WebApp;
  if (!tg) return null;
  return tg;
}

export function isRunningInsideTelegram(): boolean {
  const tg = getTelegramWebApp();
  if (!tg) return false;
  return Boolean(tg.initData && tg.initData.length > 0) || (tg.platform !== undefined && tg.platform !== 'unknown');
}

export function syncTelegramSafeArea(): void {
  const tg = getTelegramWebApp();
  if (!tg || typeof document === 'undefined') return;
  const root = document.documentElement;
  if (tg.safeAreaInset) {
    root.style.setProperty('--tg-safe-top', `${tg.safeAreaInset.top}px`);
    // Telegram в не-полноэкранном режиме сообщает 0, хотя полоска «домой» iPhone перекрывает низ —
    // поэтому берётся наибольшее из системного отступа и значения Telegram (см. .safe-bottom)
    root.style.setProperty('--tg-safe-bottom', `${tg.safeAreaInset.bottom}px`);
  }
  // iPhone без кнопки «домой» (высота экрана ≥ 812 pt): минимум под индикатор, если все отступы пришли нулевыми
  if (tg.platform === 'ios' && Math.max(window.screen.height, window.screen.width) >= 812) {
    root.style.setProperty('--ios-home-min', '20px');
  }
  if (tg.contentSafeAreaInset) {
    root.style.setProperty('--tg-content-safe-top', `${tg.contentSafeAreaInset.top}px`);
    root.style.setProperty('--tg-content-safe-bottom', `${tg.contentSafeAreaInset.bottom}px`);
  }
}

export function syncTelegramChromeColors(resolvedTheme: 'light' | 'dark'): void {
  const tg = getTelegramWebApp();
  if (!tg) return;
  try {
    const bgColor = resolvedTheme === 'dark' ? '#000000' : '#FFFFFF';
    tg.setHeaderColor?.(bgColor);
    tg.setBackgroundColor?.(bgColor);
  } catch {
    // Ignore unsupported Telegram client versions
  }
}

export function resolveEffectiveTheme(
  theme: ThemeMode,
  useTelegramTheme: boolean,
): 'light' | 'dark' {
  if (useTelegramTheme) {
    const tgTheme = getTelegramPreferredTheme();
    if (tgTheme) return tgTheme;
  }
  if (theme === 'system') {
    const tgTheme = getTelegramPreferredTheme();
    if (tgTheme) return tgTheme;
    if (typeof window !== 'undefined' && window.matchMedia) {
      return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    return 'light';
  }
  return theme;
}

export function getTelegramPreferredTheme(): 'light' | 'dark' | null {
  const tg = getTelegramWebApp();
  if (!tg || !isRunningInsideTelegram()) return null;
  return tg.colorScheme === 'light' ? 'light' : 'dark';
}

export function initTelegramWebApp(resolvedTheme: 'light' | 'dark'): void {
  const tg = getTelegramWebApp();
  if (!tg) return;
  try {
    tg.ready();
    tg.expand();
    syncTelegramSafeArea();
    syncTelegramChromeColors(resolvedTheme);
  } catch {
    // Browser fallback continues normally
  }
}

export function triggerHaptic(
  kind: 'light' | 'medium' | 'selection' | 'success' = 'selection',
): void {
  const tg = getTelegramWebApp();
  if (!tg?.HapticFeedback || !isRunningInsideTelegram()) return;
  try {
    if (kind === 'light') {
      tg.HapticFeedback.impactOccurred('light');
    } else if (kind === 'medium') {
      tg.HapticFeedback.impactOccurred('medium');
    } else if (kind === 'success') {
      tg.HapticFeedback.notificationOccurred?.('success');
    } else {
      tg.HapticFeedback.selectionChanged();
    }
  } catch {
    // Ignore on unsupported clients
  }
}
