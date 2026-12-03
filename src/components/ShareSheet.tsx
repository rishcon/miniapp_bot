import { useState } from 'react';
import { sportiqApi } from '../services/api';
import { getTelegramWebApp, triggerHaptic } from '../services/telegram';
import { BottomSheet } from './ui/BottomSheet';
import { CARD, CARD_DIVIDE } from './ui/ExpressCard';

type Option = 'telegram' | 'apps' | 'bot';

/**
 * «Поделиться» экспрессом:
 * — Telegram: штатное окно «выберите чат» (shareMessage, Bot API 8.0), на старых клиентах — t.me/share;
 * — другие приложения: системное меню телефона с картинкой (navigator.share), иначе сохранение файла (downloadFile);
 * — чат с ботом: бот присылает картинку, оттуда обычное «Переслать» — работает всегда.
 */
export function ShareSheet({
  open,
  onClose,
  expressId,
  title,
}: {
  open: boolean;
  onClose: () => void;
  expressId: string;
  title: string;
}) {
  const [busy, setBusy] = useState<Option | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [fallback, setFallback] = useState<{ url: string; text: string } | null>(null);
  const tg = getTelegramWebApp();

  /** Обычная ссылка «Поделиться» Telegram — открывает выбор чата в любом клиенте. */
  const shareByLink = (url: string, text: string) => {
    const link = `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`;
    if (tg?.openTelegramLink) tg.openTelegramLink(link);
    else window.open(link, '_blank');
  };

  const run = async (opt: Option, action: () => Promise<string | null>) => {
    if (busy) return;
    triggerHaptic('light');
    setBusy(opt);
    setNote(null);
    try {
      setNote(await action());
    } catch (e) {
      setNote(e instanceof Error ? e.message : 'Не удалось поделиться.');
    } finally {
      setBusy(null);
    }
  };

  const toTelegram = async (): Promise<string | null> => {
    const info = await sportiqApi.shareExpress(expressId, 'telegram');
    setFallback({ url: info.photoUrl, text: info.text });
    // Окно «выберите чат» (shareMessage) есть в официальных клиентах с Bot API 8.0; в Unigram и старых версиях —
    // обычная ссылка «Поделиться».
    const native = info.preparedMessageId && tg?.shareMessage && (tg.isVersionAtLeast?.('8.0') ?? false)
      && tg.platform !== 'unigram' && tg.platform !== 'unknown';
    if (native && tg?.shareMessage) {
      const onFailed = () => {
        tg.offEvent?.('shareMessageFailed', onFailed);
        shareByLink(info.photoUrl, info.text);
      };
      tg.onEvent?.('shareMessageFailed', onFailed);
      tg.shareMessage(info.preparedMessageId!, (sent) => {
        tg.offEvent?.('shareMessageFailed', onFailed);
        if (sent) {
          triggerHaptic('success');
          onClose();
        }
      });
      return null;
    }
    shareByLink(info.photoUrl, info.text);
    return null;
  };

  const toApps = async (): Promise<string | null> => {
    const blob = await sportiqApi.fetchExpressCard(expressId);
    const file = new File([blob], `${title}.png`, { type: 'image/png' });
    const nav = navigator as Navigator & { canShare?: (d: ShareData) => boolean };
    if (nav.share && nav.canShare?.({ files: [file] })) {
      try {
        await nav.share({ files: [file], title });
        return null;
      } catch (e) {
        if (e instanceof DOMException && e.name === 'AbortError') return null; // закрыли меню
      }
    }
    if (tg?.downloadFile && (tg.isVersionAtLeast?.('8.0') ?? false)) {
      const info = await sportiqApi.shareExpress(expressId, 'link');
      tg.downloadFile({ url: info.pngUrl, file_name: `${title}.png` });
      return 'Сохраните картинку — дальше её можно отправить в любое приложение.';
    }
    await sportiqApi.shareExpress(expressId, 'bot');
    return 'Этот телефон не открывает меню «Поделиться» из Telegram — картинка отправлена в чат с ботом: откройте её и нажмите «Переслать» или «Поделиться».';
  };

  const toBot = async (): Promise<string | null> => {
    await sportiqApi.shareExpress(expressId, 'bot');
    triggerHaptic('success');
    return 'Картинка в чате с ботом. Откройте её и нажмите «Переслать» или «Поделиться» — выйдут все приложения.';
  };

  const items: Array<{ id: Option; title: string; hint: string; action: () => Promise<string | null> }> = [
    { id: 'telegram', title: 'Отправить в Telegram', hint: 'Выбрать чат, группу или канал', action: toTelegram },
    { id: 'apps', title: 'Другие приложения', hint: 'WhatsApp, Instagram, сохранить картинку', action: toApps },
    { id: 'bot', title: 'Прислать в чат с ботом', hint: 'Оттуда — «Переслать» куда угодно', action: toBot },
  ];

  return (
    <BottomSheet open={open} title="Поделиться" onClose={onClose} applyLabel="Закрыть" onApply={onClose}>
      <div className={`${CARD} ${CARD_DIVIDE}`}>
        {items.map((it) => (
          <button
            key={it.id}
            type="button"
            disabled={Boolean(busy)}
            onClick={() => void run(it.id, it.action)}
            className="w-full text-left px-4 py-3.5 pressable disabled:opacity-60"
          >
            <span className="block text-[17px] text-[#007AFF] dark:text-[#0A84FF]">
              {busy === it.id ? 'Готовлю…' : it.title}
            </span>
            <span className="block text-[13px] text-[#8E8E93]">{it.hint}</span>
          </button>
        ))}
      </div>
      {fallback && (
        <button
          type="button"
          onClick={() => shareByLink(fallback.url, fallback.text)}
          className="w-full px-1 text-left text-[15px] text-[#007AFF] dark:text-[#0A84FF] pressable"
        >
          Окно не открылось? Отправить ссылкой
        </button>
      )}
      {note && (
        <p role="status" className="px-1 text-[15px] leading-snug text-[#111111] dark:text-[#F5F5F7]">
          {note}
        </p>
      )}
      <p className="px-1 text-[13px] text-[#8E8E93]">
        Отправляется картинка экспресса: события, коэффициенты и общий кэф. Внутренних данных приложения в ней нет.
      </p>
    </BottomSheet>
  );
}
