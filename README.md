# SPORTIQ

Telegram Mini App спортивной аналитики: frontend (React/Vite, корень репозитория) и backend (FastAPI + SQLite + aiogram, папка `backend/`). Поставщики спортивных данных пока не подключены — работает демо-набор. Техническое задание: [SPORTIQ_TZ_full.md](SPORTIQ_TZ_full.md).

## Локальный запуск

Требуется Node.js 22+.

```bash
npm install
npm run dev        # http://localhost:3000
```

## Проверки

```bash
npm run lint       # проверка типов TypeScript
npm test           # тесты src/utils/*.test.ts
npm run build      # production-сборка в dist/
```

## Публикация (GitHub Pages)

Pages публикуют ветку `gh-pages` (**Settings → Pages → Deploy from a branch → gh-pages**). Адрес: https://rishcon.github.io/miniapp_bot/

- Вручную: `npm run deploy` (проверка типов, тесты, сборка, push в `gh-pages`).
- Автоматически: workflow [.github/workflows/deploy-pages.yml](.github/workflows/deploy-pages.yml) делает то же самое при push в `main`, если на аккаунте доступны GitHub Actions.

## Подключение к Telegram-боту

1. В [@BotFather](https://t.me/BotFather): `/mybots` → бот → **Bot Settings → Menu Button** → **Configure menu button**.
2. Вставьте URL `https://rishcon.github.io/miniapp_bot/` и задайте название кнопки, например «Открыть».
3. Откройте бота и нажмите кнопку меню.

Опубликованная на Pages сборка работает в демо-режиме без сервера, доступ к ней не ограничен. Закрытый доступ по Telegram ID реализован в backend и заработает, когда backend будет развёрнут на сервере с HTTPS.

## Backend

Требуется Python 3.12+.

```bash
cd backend
py -3.12 -m venv .venv                 # Linux/macOS: python3.12 -m venv .venv
.venv/Scripts/pip install -r requirements.lock   # Linux/macOS: .venv/bin/pip
cp .env.example .env                   # заполнить BOT_TOKEN, ALLOWED_TELEGRAM_IDS, SESSION_SECRET
.venv/Scripts/alembic upgrade head     # схема БД (SQLite)
.venv/Scripts/python -m app.cli seed-demo   # каталог + демо-набор (не в prod)
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
.venv/Scripts/python -m app.bot.main   # бот, отдельный процесс
.venv/Scripts/python -m pytest         # тесты
```

Документация API (только ENV=dev): http://localhost:8000/api/docs

**Frontend против локального backend** (вход без Telegram, только dev): в `backend/.env` задать `ENV=dev` и `DEV_AUTH_USER_ID=1`, затем

```bash
VITE_DATA_MODE=fastapi VITE_API_BASE_URL=http://localhost:8000 npm run dev
```

Демо-набор для backend выгружается из `src/data/mockData.ts` командой `npm run export:demo`.

### Устройство

| Путь | Назначение |
| --- | --- |
| `app/api/v1.py` | HTTP-маршруты `/api/v1/*` (контракт `src/services/api.ts`) |
| `app/security.py` | проверка Telegram initData, подписанные сессии |
| `app/models/` | таблицы БД; миграции в `migrations/` |
| `app/services/catalog_data.py` | каталог соревнований из раздела 4 ТЗ |
| `app/services/seed.py` | загрузка каталога и демо-набора |
| `app/services/notifications.py` | очередь уведомлений с ключами идемпотентности |
| `app/bot/main.py` | бот: `/start`, `/help`, кнопка приложения, отправка уведомлений |

Доступ: `/api/v1/auth/telegram` проверяет подпись `initData` и срок `auth_date`, пускает только `ALLOWED_TELEGRAM_IDS` и выдаёт сессию на `SESSION_TTL_SEC`. Список ID проверяется на каждом запросе. При `ENV=prod` демо-записи в ответы не попадают, а запуск без `BOT_TOKEN`/`SESSION_SECRET`/`ALLOWED_TELEGRAM_IDS` невозможен.

Docker: `docker compose -f deploy/docker-compose.yml --env-file backend/.env up -d --build` (web + bot, БД в томе).

### Данные API-Sports

Ключ — `API_SPORTS_KEY` в `backend/.env` (dashboard.api-football.com → My Access). Бесплатный тариф: 100 запросов в сутки и 10 в минуту **на каждый вид спорта**; `/status` тоже расходует квоту. Тенниса у API-Sports нет.

```bash
.venv/Scripts/python -m app.cli sync                    # расписание и счёт за сегодня (UTC): 1 запрос на вид спорта
.venv/Scripts/python -m app.cli sync --date 2026-11-30 --sport football
.venv/Scripts/python -m app.cli coverage --refresh      # матрица покрытия → docs/coverage.md (1 запрос на вид спорта)
.venv/Scripts/python -m app.cli quota                   # остаток квоты по журналу, без запросов
```

Сохраняются только матчи включённых турниров каталога; привязка турниров к лигам поставщика — `app/services/provider_mapping.py`, результат — [docs/coverage.md](docs/coverage.md). Каждый запуск пишется в таблицу `sync_runs` (статус, ошибки, остаток квоты). Резерв квоты (`API_SPORTS_RESERVE`) синхронизация не расходует.

### Временный доступ из Telegram (туннель)

Пока нет VPS, backend с этого компьютера можно открыть для Mini App через Cloudflare Quick Tunnel (`cloudflared` в `%USERPROFILE%\tools`):

```bash
npm run tunnel     # backend (ENV=prod, без демо) + туннель + сборка frontend на адрес туннеля + публикация
```

Работает, пока открыто окно и включён компьютер; адрес меняется при каждом запуске. После остановки вернуть демо-сборку: `npm run deploy`.
