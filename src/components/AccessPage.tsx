import { useState } from 'react';
import { AccessList, AccessPerson } from '../services/api';
import { triggerHaptic } from '../services/telegram';
import { CARD, CARD_DIVIDE } from './ui/ExpressCard';

const MUTED = 'text-[#8E8E93]';
const TEXT = 'text-[#111111] dark:text-[#F5F5F7]';

function title(p: AccessPerson): string {
  return p.name || (p.username ? `@${p.username}` : `ID ${p.telegramId}`);
}

function subtitle(p: AccessPerson): string {
  return [p.username && p.name ? `@${p.username}` : null, `ID ${p.telegramId}`].filter(Boolean).join(' · ');
}

function Section({ title: heading, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h2 className={`px-1 text-[13px] font-semibold ${MUTED}`}>{heading}</h2>
      <div className={`${CARD} ${CARD_DIVIDE}`}>{children}</div>
    </section>
  );
}

function Person({ p, children, below = false }: { p: AccessPerson; children?: React.ReactNode; below?: boolean }) {
  if (below)
    return (
      <div className="px-4 pt-3 pb-1.5">
        <span className={`block text-[16px] truncate ${TEXT}`}>{title(p)}</span>
        <span className={`block text-[13px] tabular-nums truncate ${MUTED}`}>{subtitle(p)}</span>
        <span className="mt-1 -ml-2 flex items-center gap-2">{children}</span>
      </div>
    );
  return (
    <div className="px-4 py-3 flex items-center justify-between gap-3 min-h-[56px]">
      <span className="min-w-0">
        <span className={`block text-[16px] truncate ${TEXT}`}>{title(p)}</span>
        <span className={`block text-[13px] tabular-nums truncate ${MUTED}`}>{subtitle(p)}</span>
      </span>
      {children && <span className="shrink-0 flex items-center gap-2">{children}</span>}
    </div>
  );
}

const LINK = 'min-h-[36px] px-2 text-[15px] font-medium pressable disabled:opacity-50';

/**
 * Доступ к приложению: администраторы (из настроек сервера, не убираются), выданные доступы и запросы,
 * пришедшие через бота (/start). Только для администратора.
 */
export function AccessPage({
  list,
  onGrant,
  onRevoke,
  onDeny,
}: {
  list: AccessList;
  onGrant: (telegramId: number, name?: string) => Promise<void>;
  onRevoke: (telegramId: number) => Promise<void>;
  onDeny: (telegramId: number) => Promise<void>;
}) {
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<number | null>(null);

  const run = async (key: string, action: () => Promise<void>) => {
    if (busy) return;
    setBusy(key);
    setError(null);
    try {
      await action();
      triggerHaptic('success');
    } catch (e) {
      triggerHaptic('medium');
      setError(e instanceof Error ? e.message : 'Не удалось выполнить действие.');
    } finally {
      setBusy(null);
    }
  };

  const add = () => {
    const tid = Number(id.trim());
    if (!Number.isInteger(tid) || tid <= 0) return setError('Telegram ID — это число, например 123456789.');
    void run('add', async () => {
      await onGrant(tid, name.trim() || undefined);
      setId('');
      setName('');
    });
  };

  const input = `w-full min-h-[44px] px-4 bg-transparent text-[16px] ${TEXT} placeholder:text-[#8E8E93] focus:outline-none`;

  return (
    <div className="px-4 space-y-6">
      {list.requests.length > 0 && (
        <Section title="Запросы из бота">
          {list.requests.map((p) => (
            <Person key={p.telegramId} p={p} below>
              <button type="button" disabled={Boolean(busy)} onClick={() => void run(`g${p.telegramId}`, () => onGrant(p.telegramId))}
                className={`${LINK} text-[#007AFF] dark:text-[#0A84FF]`}>
                Дать доступ
              </button>
              <button type="button" disabled={Boolean(busy)} onClick={() => void run(`d${p.telegramId}`, () => onDeny(p.telegramId))}
                className={`${LINK} ${MUTED}`}>
                Отклонить
              </button>
            </Person>
          ))}
        </Section>
      )}

      <Section title="Добавить по Telegram ID">
        <input
          inputMode="numeric"
          autoComplete="off"
          placeholder="Telegram ID"
          value={id}
          onChange={(e) => setId(e.target.value.replace(/[^\d]/g, ''))}
          className={input}
          aria-label="Telegram ID"
        />
        <input
          placeholder="Имя (необязательно)"
          value={name}
          maxLength={80}
          onChange={(e) => setName(e.target.value)}
          className={input}
          aria-label="Имя"
        />
        <button
          type="button"
          disabled={Boolean(busy) || !id}
          onClick={add}
          className="w-full min-h-[44px] px-4 text-left text-[16px] font-medium text-[#007AFF] dark:text-[#0A84FF] pressable disabled:opacity-40"
        >
          {busy === 'add' ? 'Добавляю…' : 'Дать доступ'}
        </button>
      </Section>
      <p className={`-mt-4 px-1 text-[13px] leading-snug ${MUTED}`}>
        Telegram ID человек увидит, если напишет боту /start — бот покажет ID и пришлёт вам запрос с кнопкой «Дать
        доступ». После выдачи доступа ему придёт сообщение с кнопкой «Открыть приложение».
      </p>

      {error && (
        <p role="alert" className={`px-1 text-[15px] ${TEXT}`}>
          {error}
        </p>
      )}

      <Section title={`Есть доступ · ${list.members.length}`}>
        {list.members.length === 0 ? (
          <p className={`px-4 py-3 text-[15px] ${MUTED}`}>Пока никого — только администраторы.</p>
        ) : (
          list.members.map((p) =>
            confirm === p.telegramId ? (
              <Person key={p.telegramId} p={p}>
                <button type="button" onClick={() => setConfirm(null)} className={`${LINK} ${MUTED}`}>
                  Отмена
                </button>
                <button type="button" disabled={Boolean(busy)}
                  onClick={() => void run(`r${p.telegramId}`, async () => {
                    await onRevoke(p.telegramId);
                    setConfirm(null);
                  })}
                  className={`${LINK} text-[#D70015] dark:text-[#FF453A]`}>
                  Убрать
                </button>
              </Person>
            ) : (
              <Person key={p.telegramId} p={p}>
                <button type="button" onClick={() => setConfirm(p.telegramId)} className={`${LINK} ${MUTED}`}>
                  Убрать
                </button>
              </Person>
            ),
          )
        )}
      </Section>

      <Section title="Администраторы">
        {list.admins.map((p) => (
          <Person key={p.telegramId} p={p}>
            {p.telegramId === list.me && <span className={`text-[13px] ${MUTED}`}>вы</span>}
          </Person>
        ))}
      </Section>
      <p className={`-mt-4 px-1 text-[13px] leading-snug ${MUTED}`}>
        Администраторы задаются в настройках сервера и управляют доступом. Убрать их из приложения нельзя.
      </p>
    </div>
  );
}
