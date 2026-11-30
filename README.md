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
npm run tunnel     # backend (ENV=prod) + туннель + worker + бот + сборка frontend на адрес туннеля
```

Работает, пока открыто окно и включён компьютер; адрес меняется при каждом запуске. После остановки вернуть демо-сборку: `npm run deploy`.

### Экспрессы (market-v1) и worker

```bash
.venv/Scripts/python -m app.worker          # постоянно: синхронизация, сборка, проверка за 30 мин, расчёт
.venv/Scripts/python -m app.cli build --date 2026-11-30   # вручную: коэффициенты кандидатов + сборка
.venv/Scripts/python -m app.cli recheck     # вручную: повторная проверка, если наступило окно
.venv/Scripts/python -m app.cli settle      # вручную: результаты → история
```

Методика **market-v1** (`app/services/express.py`) — не прогнозная модель: она выбирает исходы, которые букмекеры в совокупности (вероятность без маржи по нескольким букмекерам) считают наиболее вероятными, в рамках правил заказчика: 1–2 экспресса в день, 2–3 события, общий коэффициент ≥ 3.00, один исход на матч, без повторов, линии только x.5, событие начинается не раньше чем через 8 часов. Коэффициент события — у 1xBet (`ODDS_BOOKMAKERS`); Olimpbet и Winline у API-Sports отсутствуют. Если подходящих событий нет — экспресса нет.

Повторная проверка за 30 минут обновляет коэффициент (снятая котировка → событие отменено, изменение > 15% → «изменён») и проверяет официальный состав (у API-Sports — только футбол). Без подтверждённого состава событие остаётся предварительным. Каждая проверка — новая версия отчёта. Параметры отбора и бюджета квоты — в `backend/.env.example`.

Важно о форах API-Sports: линия в подписи всегда с позиции хозяев — «Away -1.25» означает фору гостей +1.25 (`app/providers/api_sports_odds.py`).

### ИИ-объяснения (OpenAI)

`OPENAI_API_KEY` и `OPENAI_MODEL` в `backend/.env`. Модель **не выбирает исходы и не считает вероятности** — она объясняет уже собранный экспресс по пронумерованным фактам отчёта (`app/ai/explainer.py`). Ответ проверяется по схеме: все события на месте, ссылки на факты существуют, нет чисел, которых не было во входных данных, нет обещаний результата. Не прошёл проверку — не показывается (сохраняется для аудита в `ai_explanations`). Одинаковые факты повторно не отправляются; суточный лимит — `AI_DAILY_CALL_LIMIT`.

```bash
.venv/Scripts/python -m app.cli ai-check   # ключ и доступность модели (без генерации)
.venv/Scripts/python -m app.cli explain    # объяснить последние версии экспрессов
```
Worker делает это автоматически после сборки и каждой повторной проверки.

### Погода и новости

- **Погода** — Open-Meteo (без ключа): город из данных стадиона API-Sports, страна из каталога турнира; прогноз на час начала, только футбол и теннис. Город не найден или прогноза нет — «Данные недоступны» с причиной. Таблицы `geo_cache`, `weather_snapshots`.
- **Новости** — RSS-ленты (`app/providers/rss.py`): BBC Sport, ESPN, The Guardian, Sports.ru, Чемпионат, Спорт-Экспресс, РИА Спорт. Хранятся только заголовок, ссылка и описание из ленты, 14 дней. Для событий экспрессов ИИ отбирает относящиеся к матчу публикации и выписывает сведения (травмы, дисквалификации, тренер, составы) со ссылкой и степенью подтверждения; утверждение с числами, которых нет в публикации, отклоняется.
- Новости и погода попадают в карточку матча и в факты ИИ-объяснения, **но на выбор исхода не влияют** (market-v1).
- Worker: RSS раз в час, погода раз в 10 минут (с учётом свежести), новости для экспрессов раз в час. Суточный лимит вызовов ИИ (`AI_DAILY_CALL_LIMIT`) учитывает все вызовы.

### Статистика матча (бесплатный тариф API-Sports)

Проверено на ключе 29.11.2026: матчи отдаются **только за вчера, сегодня и завтра**; таблица текущего сезона и параметр `last` закрыты; **травмы по матчу** (`/injuries`, футбол) и **очные встречи** (h2h, все сезоны) доступны. Поэтому (`app/services/match_context.py`):

- **Травмы** — для футбольных событий экспрессов, раз в 6 часов.
- **Очные встречи** — кеш на 7 дней (футбол `/fixtures/headtohead`, хоккей и волейбол `/games/h2h`, баскетбол `/games?h2h=`).
- **Последние матчи, календарь, отдых** — из своих синхронизированных матчей турниров каталога; копятся с 28.11.2026 (worker раз в сутки забирает вчерашний день с итоговыми счетами). Календарь — максимум до завтра.
- **Движение коэффициентов** — из своих снимков `odds_snapshots`, без запросов.
- **Полнота входных данных** — фактический процент полученных блоков вместо заглушки.
- **Турнирная таблица** — «Недоступно»: нужен платный тариф или расчёт по накопленным результатам.

### Google Sports (SerpApi)

Дополняет данные, которых нет на бесплатном тарифе API-Sports: **турнирные таблицы**, матчи лиги (форма и календарь), **лидеры турнира** (голы, передачи, карточки). Поддержка `engine=google_sports` по документации — футбол, баскетбол, хоккей; волейбола и тенниса нет. Резервный поиск фактов (травмы, составы и т. п.) — `engine=google`, только для событий экспрессов без новостей и травм; сниппет не считается подтверждённым фактом.

- **Квота** (бесплатно 250/мес): дневной лимит `SERPAPI_DAILY_LIMIT`, месячный с резервом `SERPAPI_MONTHLY_RESERVE`, остаток по бесплатному Account API; расход хранится в `serpapi_requests` (переживает перезапуск), одинаковые запросы не выполняются одновременно. `no_cache` не используется.
- **Кеш** в SQLite со сроками `SERPAPI_TTL_*`. Нет квоты — показываются сохранённые данные с пометкой «устарели» и временем обновления.
- **kgmid турниров** — из Wikidata (свойство «Freebase ID», бесплатно) с проверкой страны и вида спорта. Команды сопоставляются только внутри турнира; неоднозначные — `serp-review` → ручное подтверждение `serp-link`. Матчи связываются по турниру, командам и времени (±3 ч); счёт API-Sports не заменяется, расхождение фиксируется.
- **Снимки** таблиц и статистики только добавляются (`standings_snapshots`, `competition_stats`) — для исследований без информации из будущего.
- Worker: цикл раз в `SERPAPI_SYNC_INTERVAL_MIN`, не больше 2 запросов за цикл; приоритет — выбранные пользователем турниры с ближайшими матчами → турниры экспрессов → популярные → прочие.

```bash
.venv/Scripts/python -m app.cli serp-check                       # ключ и остаток (бесплатно)
.venv/Scripts/python -m app.cli serp-discover --competition fb-eng-premier-league
.venv/Scripts/python -m app.cli serp-standings --competition fb-esp-la-liga [--games] [--stats] [--dry-run]
.venv/Scripts/python -m app.cli serp-sync --max-requests 2 [--sport hockey] [--stats] [--no-search] [--dry-run]
.venv/Scripts/python -m app.cli serp-review                      # что требует ручной проверки
.venv/Scripts/python -m app.cli serp-link --type team --ref hockey:373 --kgmid /m/0c17df
.venv/Scripts/python -m app.cli serp-coverage                    # → docs/coverage-google.md
```

### Flashscore — футбольный архив (импорт HAR)

Подробные футбольные данные (таблица с зонами и формой, матчи сезона, статистика по таймам, составы и
расстановка, индивидуальная статистика игроков, события, H2H, начальные/последние коэффициенты) берутся
из **сохранённых пользователем HAR-файлов** страниц Flashscore. Сетевых запросов к Flashscore SPORTIQ не
делает: публичного API и разрешения на автоматическое получение данных нет (см.
`backend/app/providers/flashscore/client.py`). HAR-файлы не коммитятся (`*.har`, `research/flashscore/` в `.gitignore`).

```bash
cd backend
.venv/Scripts/python -m app.cli flashscore-inspect --file ../research/flashscore/Football/матч.har
.venv/Scripts/python -m app.cli flashscore-import --file ../research/flashscore/Football/лига.har --file ../research/flashscore/Football/матч.har [--dry-run]
.venv/Scripts/python -m app.cli flashscore-coverage      # → docs/coverage-flashscore.md
.venv/Scripts/python -m app.cli flashscore-review        # неоднозначные соответствия
.venv/Scripts/python -m app.cli flashscore-link --type match --ref <ID матча SPORTIQ> --external <ID Flashscore>
.venv/Scripts/python -m app.cli flashscore-export --out ../exports [--format parquet] [--as-of 2026-11-29T16:30]
```

- Повторный импорт того же ответа пропускается (SHA-256 тела); история таблиц и составов только дополняется.
- Матч Flashscore связывается с матчем SPORTIQ, если совпали время (±15 мин), турнир и обе команды; иначе —
  ручная проверка. Команды подтверждаются только через такой совпавший матч, не по одному названию.
- Предматчевая история (форма, H2H, показатели) берётся строго до начала матча.
- Worker раз в `FLASHSCORE_IMPORT_INTERVAL_MIN` импортирует новые HAR из `FLASHSCORE_HAR_DIR`; массовая загрузка не запускается.
- Экран матча: `GET /api/v1/matches/{id}/football` (во frontend — вкладки «Статистика» и «Коэффициенты»).
- market-v1 эти данные не использует; OpenAI получает их как факты с источником и датой.

### Футбол: Flashscore — единственный источник (сетевой режим)

- `FOOTBALL_PROVIDER=flashscore`; API-Sports и SerpApi для футбола выключены (`FOOTBALL_API_SPORTS_ENABLED=false`,
  `FOOTBALL_SERPAPI_ENABLED=false`), их код сохранён для отката. Остальные виды спорта не изменены.
- Сетевой сбор (`services/flashscore_network.py`, шаг worker `flashscore_network`) запускается **только** при
  `FLASHSCORE_NETWORK_ENABLED=true` и заполненном `FLASHSCORE_USAGE_PERMISSION` (право на автоматизированное
  использование данных). Без этого источник показывается как недоступный, футбол другими поставщиками не подменяется.
- Получается из открытых разделов: соревнования (страницы стран), сезоны, расписание и результаты, составы и схемы,
  отсутствующие (травмы/дисквалификации), сводная статистика матча, статистика игроков, страницы прошлых сезонов
  (последние ~109 матчей сезона). Закрыто (401 без заголовка доступа, не обходится): таблица поставщика,
  статистика по таймам, события, H2H поставщика; коэффициенты — 400. Ответ 401/403/429/CAPTCHA останавливает
  обращения к ресурсу (`flashscore-unblock` — после ручной проверки).
- Таблица, форма 3/5/10, дом/выезд, очные встречи, отдых, плотность календаря, нагрузка и стабильность состава —
  расчёт SPORTIQ по результатам; расчётная таблица показывается только при полном наборе результатов туров
  и с пометкой «не официальная».

```bash
python -m app.cli flashscore-status
python -m app.cli flashscore-sync --competition fb-esp-la-liga [--max-requests 40] [--no-history]   # при наличии права
```
