import { useState } from 'react';
import { sportiqApi } from '../services/api';
import { getTelegramWebApp, triggerHaptic } from '../services/telegram';
import { BottomSheet } from './ui/BottomSheet';
import { CARD, CARD_DIVIDE } from './ui/ExpressCard';

type Option = 'share' | 'save' | 'bot';

/**
 * «Поделиться» экспрессом — только картинка, как обычное фото от самого человека (без «с помощью @бота»):
 * — системное меню телефона с файлом (navigator.share): Telegram, WhatsApp, Instagram и др.;
 * — сохранение картинки (WebApp.downloadFile, Bot API 8.0);
 * — запасной путь: бот присылает картинку в чат с ним, при пересылке — «Скрыть имя отправителя».
 * Окно Telegram «выберите чат» (shareMessage) не используется: Telegram всегда подписывает такие сообщения
 * «с помощью @бота» и показывал серую заглушку вместо части картинки (замечание заказчика 03.12.2026).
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
  const tg = getTelegramWebApp();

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

  const canSave = Boolean(tg?.downloadFile && (tg.isVersionAtLeast?.('8.0') ?? false));

  const save = async (): Promise<string | null> => {
    const info = await sportiqApi.shareExpress(expressId, 'link');
    tg!.downloadFile!({ url: info.pngUrl, file_name: `${title}.png` });
    return 'Картинка сохраняется — дальше её можно отправить как обычное фото.';
  };

  const toApps = async (): Promise<string | null> => {
    const blob = await sportiqApi.fetchExpressCard(expressId);
    const file = new File([blob], `${title}.png`, { type: 'image/png' });
    const nav = navigator as Navigator & { canShare?: (d: ShareData) => boolean };
    if (nav.share && nav.canShare?.({ files: [file] })) {
      try {
        await nav.share({ files: [file] });
        return null;
      } catch (e) {
        if (e instanceof DOMException && e.name === 'AbortError') return null; // закрыли меню
      }
    }
    if (canSave) return save();
    await sportiqApi.shareExpress(expressId, 'bot');
    return 'Этот телефон не открывает меню «Поделиться» из Telegram — картинка отправлена в чат с ботом. Перешлите её и нажмите «Скрыть имя отправителя».';
  };

  const toBot = async (): Promise<string | null> => {
    await sportiqApi.shareExpress(expressId, 'bot');
    triggerHaptic('success');
    return 'Картинка в чате с ботом. Перешлите её и в окне пересылки нажмите «Скрыть имя отправителя» — тогда бот не будет указан.';
  };

  const items: Array<{ id: Option; title: string; hint: string; action: () => Promise<string | null> }> = [
    { id: 'share', title: 'Поделиться', hint: 'Telegram, WhatsApp, Instagram — как обычное фото', action: toApps },
    ...(canSave ? [{ id: 'save' as const, title: 'Сохранить картинку', hint: 'В галерею телефона', action: save }] : []),
    { id: 'bot', title: 'Прислать в чат с ботом', hint: 'Если меню «Поделиться» не открылось', action: toBot },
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
      {note && (
        <p role="status" className="px-1 text-[15px] leading-snug text-[#111111] dark:text-[#F5F5F7]">
          {note}
        </p>
      )}
      <p className="px-1 text-[13px] text-[#8E8E93]">
        Отправляется только картинка экспресса — без текста и кнопок.
      </p>
    </BottomSheet>
  );
}
