import {
  DEMO_DATA_SOURCES,
  DEMO_EVENT_HISTORY,
  DEMO_EXPRESS_HISTORY,
  DEMO_EXPRESSES,
  DEMO_MATCHES,
} from '../data/mockData';
import {
  ApiSimulationMode,
  DataMode,
  DataSourceHealth,
  EventHistoryItem,
  ExpressHistoryItem,
  ExpressPrediction,
  MatchItem,
  UserSettings,
} from '../types/analytics';

export type ApiErrorCode = 'offline' | 'server_error' | 'timeout' | 'not_found';

export class ApiServiceError extends Error {
  public readonly code: ApiErrorCode;

  constructor(code: ApiErrorCode, message: string) {
    super(message);
    this.name = 'ApiServiceError';
    this.code = code;
  }
}

export interface ApiHealthStatus {
  connected: boolean;
  mode: DataMode;
  baseUrl: string;
  checkedAt: string;
  message: string;
}

/**
 * Сервисный слой для переключения между демонстрационным режимом и Python FastAPI backend.
 * Без секретных ключей на клиенте и без прямых вызовов платных API.
 */
class SportiqApiService {
  private baseUrl: string =
    (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_BASE_URL) ||
    'http://localhost:8000';
  private useRemoteBackend = false;
  private simulationMode: ApiSimulationMode = 'normal';

  public configure(options: {
    baseUrl?: string;
    dataMode?: DataMode;
    useRemoteBackend?: boolean;
    simulationMode?: ApiSimulationMode;
  }): void {
    if (options.baseUrl !== undefined) {
      this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    }
    if (options.dataMode !== undefined) {
      this.useRemoteBackend = options.dataMode === 'fastapi';
    }
    if (options.useRemoteBackend !== undefined) {
      this.useRemoteBackend = options.useRemoteBackend;
    }
    if (options.simulationMode !== undefined) {
      this.simulationMode = options.simulationMode;
    }
  }

  private async simulateLatencyAndFailures(): Promise<void> {
    if (this.simulationMode === 'loading') {
      await new Promise((resolve) => setTimeout(resolve, 650));
    } else {
      await new Promise((resolve) => setTimeout(resolve, 120));
    }

    if (this.simulationMode === 'offline') {
      throw new ApiServiceError('offline', 'Нет подключения к серверу аналитики.');
    }

    if (this.simulationMode === 'error') {
      throw new ApiServiceError('server_error', 'Сервер временно недоступен.');
    }
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 8000);

    try {
      const response = await fetch(`${this.baseUrl}${path}`, {
        ...init,
        headers: {
          'Content-Type': 'application/json',
          ...(init?.headers ?? {}),
        },
        signal: controller.signal,
      });

      if (!response.ok) {
        throw new ApiServiceError('server_error', `Ошибка сервера (${response.status}).`);
      }
      return (await response.json()) as T;
    } catch (error) {
      if (error instanceof ApiServiceError) throw error;
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw new ApiServiceError('timeout', 'Превышено время ожидания ответа.');
      }
      throw new ApiServiceError('offline', 'Не удалось подключиться к серверу FastAPI.');
    } finally {
      clearTimeout(timeoutId);
    }
  }

  public async fetchExpresses(date?: string): Promise<ExpressPrediction[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      const query = date ? `?date=${encodeURIComponent(date)}` : '';
      return this.requestJson<ExpressPrediction[]>(`/api/v1/expresses${query}`);
    }
    return DEMO_EXPRESSES;
  }

  public async fetchMatches(): Promise<MatchItem[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<MatchItem[]>('/api/v1/matches');
    }
    return DEMO_MATCHES;
  }

  public async fetchExpressHistory(): Promise<ExpressHistoryItem[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<ExpressHistoryItem[]>('/api/v1/history/expresses');
    }
    return DEMO_EXPRESS_HISTORY;
  }

  public async fetchEventHistory(): Promise<EventHistoryItem[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<EventHistoryItem[]>('/api/v1/history/events');
    }
    return DEMO_EVENT_HISTORY;
  }

  public async fetchDataSources(): Promise<DataSourceHealth[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<DataSourceHealth[]>('/api/v1/sources');
    }
    return DEMO_DATA_SOURCES;
  }

  public async saveSettings(settings: UserSettings): Promise<UserSettings> {
    if (this.useRemoteBackend) {
      return this.requestJson<UserSettings>('/api/v1/settings', {
        method: 'PUT',
        body: JSON.stringify(settings),
      });
    }
    return settings;
  }

  public async checkHealth(): Promise<ApiHealthStatus> {
    const checkedAt = new Date().toISOString();
    if (!this.useRemoteBackend) {
      return {
        connected: true,
        mode: 'demo',
        baseUrl: this.baseUrl,
        checkedAt,
        message: 'Активен демонстрационный режим с подготовленными данными',
      };
    }

    try {
      await this.requestJson<{ status: string }>('/api/v1/health');
      return {
        connected: true,
        mode: 'fastapi',
        baseUrl: this.baseUrl,
        checkedAt,
        message: 'Подключение к серверу FastAPI установлено',
      };
    } catch (err) {
      return {
        connected: false,
        mode: 'fastapi',
        baseUrl: this.baseUrl,
        checkedAt,
        message: err instanceof Error ? err.message : 'Нет подключения к FastAPI',
      };
    }
  }
}

export const sportiqApi = new SportiqApiService();
