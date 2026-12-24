import {
  DEMO_COMPETITIONS,
  DEMO_DATA_SOURCES,
  DEMO_EVENT_HISTORY,
  DEMO_EXPRESS_HISTORY,
  DEMO_EXPRESSES,
  DEMO_MATCHES,
} from '../data/mockData';
import {
  ApiSimulationMode,
  Competition,
  DataMode,
  DataSourceHealth,
  EventHistoryItem,
  TrackRecordData,
  ExpressHistoryItem,
  CustomExpressParams,
  ExpressPrediction,
  LegAlternatives,
  FootballDetails,
  MatchItem,
  MatchOddsResponse,
  MatchRefreshResponse,
  UserSettings,
} from '../types/analytics';

export type ApiErrorCode =
  | 'offline'
  | 'timeout'
  | 'unauthorized' // 401: нет сессии или она истекла
  | 'forbidden' // 403: Telegram ID не в списке доступа
  | 'not_found' // 404
  | 'validation' // 400 / 422: некорректный запрос
  | 'rate_limited' // 429
  | 'server_error'; // 5xx и неожиданные ответы

export interface ShareInfo {
  /** Публичная картинка (JPEG) по подписанной ссылке — для Telegram. */
  photoUrl: string;
  pngUrl: string;
  text: string;
  preparedMessageId?: string;
  sent?: boolean;
}

export interface AccessPerson {
  telegramId: number;
  name?: string | null;
  username?: string | null;
  addedAt?: string;
  requestedAt?: string;
  lastLoginAt?: string | null;
}

export interface AccessList {
  admins: AccessPerson[];
  members: AccessPerson[];
  requests: AccessPerson[];
  me: number;
}

export class ApiServiceError extends Error {
  public readonly code: ApiErrorCode;
  public readonly status?: number;
  /** Для 429: через сколько секунд можно повторить. */
  public readonly retryAfterSec?: number;

  constructor(
    code: ApiErrorCode,
    message: string,
    options: { status?: number; retryAfterSec?: number } = {},
  ) {
    super(message);
    this.name = 'ApiServiceError';
    this.code = code;
    this.status = options.status;
    this.retryAfterSec = options.retryAfterSec;
  }
}

export interface ApiHealthStatus {
  connected: boolean;
  mode: DataMode;
  baseUrl: string;
  checkedAt: string;
  message: string;
}

/** Страница списка с курсорной пагинацией. */
export interface Page<T> {
  items: T[];
  nextCursor: string | null;
}

export interface DateRangeQuery {
  dateFrom?: string; // YYYY-MM-DD
  dateTo?: string; // YYYY-MM-DD
  limit?: number;
  cursor?: string | null;
}

/** Настройки, которые хранит сервер: без клиентских полей dataMode и apiBaseUrl. */
export type ServerSettings = Omit<UserSettings, 'dataMode' | 'apiBaseUrl'>;

export interface TelegramSession {
  token: string;
  expiresAt: string; // ISO 8601
}

const DEFAULT_PAGE_LIMIT = 100;
const REQUEST_TIMEOUT_MS = 8000;
/** Обновление матча — несколько запросов к источнику с паузами. */
const REFRESH_TIMEOUT_MS = 40000;
/** Обновление кэфов всех матчей экспрессов дня: до ~1 с на запрос, несколько запросов на матч. */
const ODDS_REFRESH_TIMEOUT_MS = 120000;

/** Адрес API в production берётся только из сборки, а не из настроек пользователя.
 *  Пустой VITE_API_BASE_URL в production-сборке — тот же сервер, что отдал страницу (Docker: фронтенд и API
 *  на одном адресе); localhost:8000 — только для локальной разработки. */
const BUILD_API_BASE_URL: string =
  (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_BASE_URL) ||
  (import.meta.env?.DEV ? 'http://localhost:8000' : '');

/** Режим данных сборки: demo | fastapi. В production пользователь его не меняет. */
export const BUILD_DATA_MODE: DataMode =
  import.meta.env?.VITE_DATA_MODE === 'fastapi' ? 'fastapi' : 'demo';

const IS_DEV = Boolean(import.meta.env?.DEV);

const STATUS_MESSAGES: Record<ApiErrorCode, string> = {
  offline: 'Нет подключения к серверу аналитики.',
  timeout: 'Сервер не ответил вовремя.',
  unauthorized: 'Сессия истекла. Откройте приложение заново из Telegram.',
  forbidden: 'Доступ к приложению закрыт для этого аккаунта Telegram.',
  not_found: 'Данные не найдены.',
  validation: 'Некорректный запрос.',
  rate_limited: 'Слишком много запросов. Повторите позже.',
  server_error: 'Сервер временно недоступен.',
};

function codeFromStatus(status: number): ApiErrorCode {
  if (status === 401) return 'unauthorized';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'not_found';
  if (status === 400 || status === 422) return 'validation';
  if (status === 429) return 'rate_limited';
  return 'server_error';
}

function buildQuery(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  }
  const query = search.toString();
  return query ? `?${query}` : '';
}

function paginateLocally<T>(items: T[], query: DateRangeQuery): Page<T> {
  const offset = query.cursor ? Number(query.cursor) || 0 : 0;
  const limit = query.limit ?? DEFAULT_PAGE_LIMIT;
  const slice = items.slice(offset, offset + limit);
  const next = offset + limit < items.length ? String(offset + limit) : null;
  return { items: slice, nextCursor: next };
}

function inRange(date: string, query: DateRangeQuery): boolean {
  if (query.dateFrom && date < query.dateFrom) return false;
  if (query.dateTo && date > query.dateTo) return false;
  return true;
}

/**
 * Сервисный слой: демонстрационный режим или FastAPI backend.
 * Секретов на клиенте нет; авторизация — короткоживущая сессия,
 * выданная сервером после проверки Telegram initData.
 */
/**
 * Текущий адрес сервера публикуется рядом со страницей (api.json) при каждом запуске туннеля.
 * Клиенты Telegram (Unigram/WebView2) держат старую страницу в кеше со старым адресом в сборке —
 * поэтому адрес перечитывается при запуске в обход кеша. Файл лежит на том же сайте, что и страница;
 * принимается только https-адрес.
 */
const RUNTIME_CONFIG_TIMEOUT_MS = 4000;

async function loadRuntimeApiBase(): Promise<string | null> {
  if (typeof window === 'undefined' || typeof fetch === 'undefined') return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), RUNTIME_CONFIG_TIMEOUT_MS);
  try {
    const base = import.meta.env?.BASE_URL ?? '/';
    const res = await fetch(`${base}api.json?t=${Date.now()}`, { cache: 'no-store', signal: controller.signal });
    if (!res.ok) return null;
    const data = (await res.json()) as { apiBaseUrl?: unknown };
    const url = typeof data.apiBaseUrl === 'string' ? data.apiBaseUrl.trim().replace(/\/+$/, '') : '';
    return /^https:\/\/[^\s/]+$/.test(url) ? url : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

class SportiqApiService {
  private baseUrl: string = BUILD_API_BASE_URL;
  private useRemoteBackend = BUILD_DATA_MODE === 'fastapi';
  /** Адрес сервера уточняется один раз при запуске (см. loadRuntimeApiBase). */
  private runtimeReady: Promise<void> | null = null;

  private ensureRuntimeConfig(): Promise<void> {
    if (!this.useRemoteBackend || IS_DEV) return Promise.resolve();
    if (!this.runtimeReady) {
      this.runtimeReady = loadRuntimeApiBase().then((url) => {
        if (url) this.baseUrl = url;
      });
    }
    return this.runtimeReady;
  }
  private simulationMode: ApiSimulationMode = 'normal';
  private session: TelegramSession | null = null;

  /** Медиа backend (эмблемы клубов хранятся на сервере SPORTIQ): /media/... → полный адрес сервера. */
  public mediaUrl(url?: string | null): string | undefined {
    if (!url) return undefined;
    if (url.startsWith('/media/')) return this.useRemoteBackend ? `${this.baseUrl}${url}` : undefined;
    return url;
  }

  public get mode(): DataMode {
    return this.useRemoteBackend ? 'fastapi' : 'demo';
  }

  public configure(options: {
    baseUrl?: string;
    dataMode?: DataMode;
    simulationMode?: ApiSimulationMode;
  }): void {
    // Произвольный адрес и режим допустимы только в режиме разработки.
    if (IS_DEV) {
      if (options.baseUrl !== undefined) {
        this.baseUrl = options.baseUrl.replace(/\/+$/, '');
      }
      if (options.dataMode !== undefined) {
        this.useRemoteBackend = options.dataMode === 'fastapi';
      }
    }
    if (options.simulationMode !== undefined) {
      this.simulationMode = options.simulationMode;
    }
  }

  public hasSession(): boolean {
    return (
      this.session !== null && Date.parse(this.session.expiresAt) > Date.now()
    );
  }

  /** POST /api/v1/auth/telegram: сервер проверяет подпись initData и выдаёт сессию. */
  public async authenticateTelegram(initData: string): Promise<void> {
    if (!this.useRemoteBackend) return;
    if (!initData && IS_DEV) {
      // Локальная разработка вне Telegram: сервер разрешает это только при ENV=dev
      this.session = await this.requestJson<TelegramSession>(
        '/api/v1/auth/dev',
        { method: 'POST' },
        { auth: false },
      );
      return;
    }
    if (!initData) {
      // Вне Telegram: сервер пускает, только если владелец включил публичный доступ (PUBLIC_ACCESS)
      try {
        this.session = await this.requestJson<TelegramSession>(
          '/api/v1/auth/public',
          { method: 'POST' },
          { auth: false },
        );
        return;
      } catch (e) {
        if (!(e instanceof ApiServiceError) || e.code !== 'not_found') throw e;
      }
      throw new ApiServiceError(
        'unauthorized',
        'Откройте приложение через Telegram-бота.',
      );
    }
    this.session = await this.requestJson<TelegramSession>(
      '/api/v1/auth/telegram',
      { method: 'POST', body: JSON.stringify({ initData }) },
      { auth: false },
    );
  }

  private async simulateLatencyAndFailures(): Promise<void> {
    await new Promise((resolve) =>
      setTimeout(resolve, this.simulationMode === 'loading' ? 650 : 120),
    );
    if (this.simulationMode === 'offline') {
      throw new ApiServiceError('offline', STATUS_MESSAGES.offline);
    }
    if (this.simulationMode === 'error') {
      throw new ApiServiceError('server_error', STATUS_MESSAGES.server_error);
    }
  }

  private async requestJson<T>(
    path: string,
    init?: RequestInit,
    { auth = true, timeoutMs = REQUEST_TIMEOUT_MS }: { auth?: boolean; timeoutMs?: number } = {},
  ): Promise<T> {
    await this.ensureRuntimeConfig();
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...((init?.headers as Record<string, string>) ?? {}),
    };
    if (auth) {
      if (!this.hasSession()) {
        clearTimeout(timeoutId);
        throw new ApiServiceError('unauthorized', STATUS_MESSAGES.unauthorized);
      }
      headers.Authorization = `Bearer ${this.session!.token}`;
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        ...init,
        headers,
        signal: controller.signal,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw new ApiServiceError('timeout', STATUS_MESSAGES.timeout);
      }
      throw new ApiServiceError('offline', STATUS_MESSAGES.offline);
    } finally {
      clearTimeout(timeoutId);
    }

    if (!response.ok) {
      const code = codeFromStatus(response.status);
      if (code === 'unauthorized') this.session = null;
      const retryHeader = response.headers.get('Retry-After');
      const retryAfterSec = retryHeader ? Number(retryHeader) || undefined : undefined;
      // Текст ошибки сервера не показываем как есть: только известные сообщения
      // и пояснения сборки своего экспресса (коды no_express / cannot_delete).
      let message = STATUS_MESSAGES[code];
      if (response.status === 422 || response.status === 502) {
        try {
          const body = (await response.clone().json()) as { code?: string; message?: string };
          if (
            (body.code === 'no_express' || body.code === 'cannot_delete' || body.code === 'access_error' || body.code === 'share_error') &&
            body.message
          )
            message = body.message;
        } catch {
          /* тело без JSON — общее сообщение */
        }
      }
      throw new ApiServiceError(code, message, {
        status: response.status,
        retryAfterSec,
      });
    }

    if (response.status === 204) return undefined as T;
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiServiceError('server_error', 'Сервер вернул некорректный ответ.', {
        status: response.status,
      });
    }
  }

  /** Экспрессы за календарную дату пользователя (YYYY-MM-DD). */
  public async fetchExpresses(date: string): Promise<ExpressPrediction[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<ExpressPrediction[]>(
        `/api/v1/expresses${buildQuery({ date })}`,
      );
    }
    return DEMO_EXPRESSES.filter((e) => e.date === date);
  }

  /** «Собрать свой экспресс» по параметрам пользователя (только с сервером). */
  public async buildCustomExpress(params: CustomExpressParams): Promise<ExpressPrediction> {
    if (!this.useRemoteBackend) {
      throw new ApiServiceError('validation', 'В демо-режиме свой экспресс не собирается.');
    }
    return this.requestJson<ExpressPrediction>(
      '/api/v1/expresses/custom',
      { method: 'POST', body: JSON.stringify(params) },
      { timeoutMs: REFRESH_TIMEOUT_MS },
    );
  }

  /** Удалить свой экспресс (пока ни один матч не начался). */
  /** «⋯» → «Заменить»: заменить одно событие экспресса (бот подберёт другой матч дня). */
  public async replaceExpressLeg(expressId: string, matchId: string, option?: string): Promise<ExpressPrediction> {
    if (!this.useRemoteBackend) throw new ApiServiceError('validation', 'В демо-режиме замена недоступна.');
    const q = option ? `?option=${encodeURIComponent(option)}` : '';
    return this.requestJson<ExpressPrediction>(
      `/api/v1/expresses/${encodeURIComponent(expressId)}/legs/${encodeURIComponent(matchId)}/replace${q}`,
      { method: 'POST' },
      { timeoutMs: REFRESH_TIMEOUT_MS },
    );
  }

  /** Варианты замены события: кэф, шанс по рынку, общий кэф экспресса (по сохранённым кэфам). */
  public async fetchLegAlternatives(expressId: string, matchId: string): Promise<LegAlternatives> {
    if (!this.useRemoteBackend) return { minTotal: 0, options: [] };
    return this.requestJson<LegAlternatives>(
      `/api/v1/expresses/${encodeURIComponent(expressId)}/legs/${encodeURIComponent(matchId)}/alternatives`,
    );
  }

  /** Свежие кэфы трёх контор по матчам экспрессов дня и пересчёт общего кэфа у каждой конторы. */
  public async refreshExpressOdds(date: string): Promise<{ message: string; updated: string[]; notes: string[] }> {
    if (!this.useRemoteBackend) return { message: 'В демо-режиме коэффициенты не обновляются.', updated: [], notes: [] };
    return this.requestJson<{ message: string; updated: string[]; notes: string[] }>(
      `/api/v1/expresses/refresh-odds?date=${encodeURIComponent(date)}`,
      { method: 'POST' },
      { timeoutMs: ODDS_REFRESH_TIMEOUT_MS },
    );
  }

  /**
   * «Поделиться» экспрессом. telegram — подготовить сообщение для окна Telegram «выберите чат» (shareMessage);
   * bot — бот пришлёт картинку в чат с ним, оттуда «Переслать» в любые приложения.
   */
  public async shareExpress(expressId: string, target: 'telegram' | 'bot' | 'link'): Promise<ShareInfo> {
    if (!this.useRemoteBackend) throw new ApiServiceError('validation', 'В демо-режиме пересылка недоступна.');
    return this.requestJson<ShareInfo>(
      `/api/v1/expresses/${encodeURIComponent(expressId)}/share?target=${target}`,
      { method: 'POST' },
      { timeoutMs: REFRESH_TIMEOUT_MS },
    );
  }

  /** Картинка экспресса (PNG) — для системного меню «Поделиться». */
  public async fetchExpressCard(expressId: string): Promise<Blob> {
    if (!this.useRemoteBackend || !this.hasSession()) throw new ApiServiceError('unauthorized', STATUS_MESSAGES.unauthorized);
    await this.ensureRuntimeConfig();
    const res = await fetch(`${this.baseUrl}/api/v1/expresses/${encodeURIComponent(expressId)}/card.png`, {
      headers: { Authorization: `Bearer ${this.session!.token}` },
    });
    if (!res.ok) throw new ApiServiceError(codeFromStatus(res.status), STATUS_MESSAGES[codeFromStatus(res.status)]);
    return res.blob();
  }

  /** Кто имеет доступ (только для администратора). null — демо или не администратор. */
  public async fetchAccess(): Promise<AccessList | null> {
    if (!this.useRemoteBackend) return null;
    try {
      return await this.requestJson<AccessList>('/api/v1/access');
    } catch (e) {
      if (e instanceof ApiServiceError && e.code === 'forbidden') return null;
      throw e;
    }
  }

  public async grantAccess(telegramId: number, name?: string): Promise<AccessList> {
    return this.requestJson<AccessList>('/api/v1/access', {
      method: 'POST',
      body: JSON.stringify({ telegramId, name: name || null }),
    });
  }

  public async revokeAccess(telegramId: number): Promise<AccessList> {
    return this.requestJson<AccessList>(`/api/v1/access/${telegramId}`, { method: 'DELETE' });
  }

  public async denyAccess(telegramId: number): Promise<AccessList> {
    return this.requestJson<AccessList>(`/api/v1/access/${telegramId}/deny`, { method: 'POST' });
  }

  public async deleteExpress(expressId: string): Promise<void> {
    if (!this.useRemoteBackend) return;
    await this.requestJson<{ deleted: string }>(`/api/v1/expresses/${encodeURIComponent(expressId)}`, { method: 'DELETE' });
  }

  /** Подробности футбольного матча из архива; в демо-режиме — недоступны (не выдумываются). */
  public async fetchFootballDetails(matchId: string, allPlayerStats = false): Promise<FootballDetails> {
    if (this.useRemoteBackend) {
      return this.requestJson<FootballDetails>(
        `/api/v1/matches/${encodeURIComponent(matchId)}/football${allPlayerStats ? '?allPlayerStats=true' : ''}`,
      );
    }
    return { available: false, matchId, reason: 'В демо-режиме подробная статистика не показывается.' };
  }

  /** Все текущие коэффициенты матча (рынки × букмекеры); в демо-режиме таблицы нет. */
  public async fetchMatchOdds(matchId: string): Promise<MatchOddsResponse> {
    if (this.useRemoteBackend) {
      return this.requestJson<MatchOddsResponse>(`/api/v1/matches/${encodeURIComponent(matchId)}/odds`);
    }
    return {
      matchId,
      oddsHistory: null,
      bettingVolume: null,
      table: { available: false, bookmakers: [], markets: [], note: 'В демо-режиме таблица коэффициентов не показывается.' },
    };
  }

  /**
   * Обновить всё, что источник даёт по матчу (кнопка «Обновить» в карточке).
   * auto=true — при открытии карточки: сервер обновит, только если данным больше 10 минут.
   */
  public async refreshMatch(matchId: string, auto = false): Promise<MatchRefreshResponse> {
    if (this.useRemoteBackend) {
      return this.requestJson<MatchRefreshResponse>(
        `/api/v1/matches/${encodeURIComponent(matchId)}/refresh${auto ? '?auto=true' : ''}`,
        { method: 'POST' },
        { timeoutMs: REFRESH_TIMEOUT_MS },
      );
    }
    const match = DEMO_MATCHES.find((m) => m.id === matchId);
    if (!match) throw new ApiServiceError('not_found', STATUS_MESSAGES.not_found);
    return { match, refresh: { refreshed: false, reason: 'В демо-режиме данные не обновляются.' } };
  }

  public async fetchMatches(query: DateRangeQuery = {}): Promise<Page<MatchItem>> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<Page<MatchItem>>(
        `/api/v1/matches${buildQuery({
          date_from: query.dateFrom,
          date_to: query.dateTo,
          limit: query.limit ?? DEFAULT_PAGE_LIMIT,
          cursor: query.cursor,
        })}`,
      );
    }
    return paginateLocally(
      DEMO_MATCHES.filter((m) => inRange(m.date, query)),
      query,
    );
  }

  public async fetchExpressHistory(
    query: DateRangeQuery = {},
  ): Promise<Page<ExpressHistoryItem>> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<Page<ExpressHistoryItem>>(
        `/api/v1/history/expresses${buildQuery({
          date_from: query.dateFrom,
          date_to: query.dateTo,
          limit: query.limit ?? DEFAULT_PAGE_LIMIT,
          cursor: query.cursor,
        })}`,
      );
    }
    return paginateLocally(
      DEMO_EXPRESS_HISTORY.filter((e) => inRange(e.date, query)),
      query,
    );
  }

  /** «Учёт»: прошло и ожидалось по рынку, итог, замены (в демо-режиме недоступен). */
  public async fetchTrackRecord(): Promise<TrackRecordData> {
    return this.requestJson<TrackRecordData>('/api/v1/history/track-record');
  }

  public async fetchEventHistory(
    query: DateRangeQuery = {},
  ): Promise<Page<EventHistoryItem>> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<Page<EventHistoryItem>>(
        `/api/v1/history/events${buildQuery({
          date_from: query.dateFrom,
          date_to: query.dateTo,
          limit: query.limit ?? DEFAULT_PAGE_LIMIT,
          cursor: query.cursor,
        })}`,
      );
    }
    return paginateLocally(
      DEMO_EVENT_HISTORY.filter((e) => inRange(e.date, query)),
      query,
    );
  }

  public async fetchCatalog(): Promise<Competition[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<Competition[]>('/api/v1/catalog');
    }
    return DEMO_COMPETITIONS;
  }

  public async fetchDataSources(): Promise<DataSourceHealth[]> {
    await this.simulateLatencyAndFailures();
    if (this.useRemoteBackend) {
      return this.requestJson<DataSourceHealth[]>('/api/v1/sources');
    }
    return DEMO_DATA_SOURCES;
  }

  /** GET /api/v1/settings: настройки пользователя с сервера (null в демо). */
  public async fetchSettings(): Promise<ServerSettings | null> {
    if (!this.useRemoteBackend) return null;
    return this.requestJson<ServerSettings>('/api/v1/settings');
  }

  /**
   * PUT /api/v1/settings. Возвращает настройки, подтверждённые сервером.
   * Ошибка пробрасывается вызывающему коду — молча не теряется.
   */
  public async saveSettings(settings: UserSettings): Promise<ServerSettings> {
    if (!this.useRemoteBackend) return settings;
    return this.requestJson<ServerSettings>('/api/v1/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    });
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
      await this.requestJson<{ status: string }>('/api/v1/health', undefined, {
        auth: false,
      });
      return {
        connected: true,
        mode: 'fastapi',
        baseUrl: this.baseUrl,
        checkedAt,
        message: 'Подключение к серверу установлено',
      };
    } catch (err) {
      return {
        connected: false,
        mode: 'fastapi',
        baseUrl: this.baseUrl,
        checkedAt,
        message: err instanceof Error ? err.message : STATUS_MESSAGES.offline,
      };
    }
  }
}

export const sportiqApi = new SportiqApiService();
