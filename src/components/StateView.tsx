import { IoAlertCircleOutline, IoCloudOfflineOutline } from 'react-icons/io5';
import { ApiErrorCode } from '../services/api';

export function LoadingList() {
  return (
    <div
      className="px-4 py-4 space-y-4 animate-pulse"
      aria-busy="true"
      aria-label="Загрузка"
    >
      <div className="space-y-2">
        <div className="h-6 w-40 rounded-lg bg-[#E5E5EA] dark:bg-[#2C2C2E]" />
        <div className="h-9 w-full rounded-[10px] bg-[#E5E5EA] dark:bg-[#2C2C2E]" />
      </div>

      {[0, 1].map((cardIdx) => (
        <div
          key={cardIdx}
          className="rounded-[12px] bg-white dark:bg-[#1C1C1E] border border-[#E5E5EA] dark:border-[#2C2C2E] overflow-hidden divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]"
        >
          <div className="p-4 flex items-center justify-between">
            <div className="space-y-1.5">
              <div className="h-4 w-28 rounded bg-[#E5E5EA] dark:bg-[#2C2C2E]" />
              <div className="h-3 w-44 rounded bg-[#F5F5F7] dark:bg-[#2C2C2E]" />
            </div>
            <div className="h-5 w-16 rounded bg-[#E5E5EA] dark:bg-[#2C2C2E]" />
          </div>
          {[0, 1].map((rowIdx) => (
            <div key={rowIdx} className="p-4 space-y-2">
              <div className="h-3 w-36 rounded bg-[#F5F5F7] dark:bg-[#2C2C2E]" />
              <div className="h-4 w-56 rounded bg-[#E5E5EA] dark:bg-[#2C2C2E]" />
              <div className="h-3.5 w-40 rounded bg-[#F5F5F7] dark:bg-[#2C2C2E]" />
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

interface ErrorStateProps {
  code?: ApiErrorCode;
  message: string;
  onRetry: () => void;
  onResetToDemo?: () => void;
}

export function ErrorState({
  code,
  message,
  onRetry,
  onResetToDemo,
}: ErrorStateProps) {
  const isOffline = code === 'offline' || code === 'timeout';
  const Icon = isOffline ? IoCloudOfflineOutline : IoAlertCircleOutline;

  return (
    <div role="alert" className="px-4 py-12">
      <div className="max-w-sm mx-auto rounded-[12px] bg-white dark:bg-[#1C1C1E] border border-[#E5E5EA] dark:border-[#2C2C2E] p-6 text-center space-y-3">
        <Icon
          className="w-8 h-8 mx-auto text-[#8E8E93]"
          aria-hidden="true"
        />
        <p className="text-[16px] font-semibold text-[#111111] dark:text-[#F5F5F7]">
          {isOffline ? 'Нет подключения к серверу' : 'Ошибка загрузки'}
        </p>
        <p className="text-[14px] text-[#6E6E73] dark:text-[#8E8E93]">
          {message}
        </p>
        <div className="pt-2 flex flex-col gap-2">
          <button
            type="button"
            onClick={onRetry}
            className="w-full min-h-[44px] px-5 rounded-[10px] bg-[#007AFF] dark:bg-[#0A84FF] text-white text-[15px] font-medium ios-pressable"
          >
            Повторить
          </button>
          {onResetToDemo && (
            <button
              type="button"
              onClick={onResetToDemo}
              className="w-full min-h-[44px] px-4 rounded-[10px] bg-[#F5F5F7] dark:bg-[#2C2C2E] text-[#007AFF] dark:text-[#0A84FF] text-[15px] font-medium ios-pressable"
            >
              Переключить в демо-режим
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
