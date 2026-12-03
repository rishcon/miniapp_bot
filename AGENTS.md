# SPORTIQ — общая память агентов

Единый документ для ИИ-агентов (и разработчиков), которые продолжают работу над проектом. Здесь — что сделано, как устроено, что проверено на практике, где грабли и что делать дальше.

## Правила ведения (обязательно для каждого агента)

1. **Прочитай файл целиком до начала работы.** Затем ТЗ: [SPORTIQ_TZ_full.md](SPORTIQ_TZ_full.md). Разделы 2–10 этого файла — актуальное состояние; раздел 11 — хронологический журнал.
2. **После работы допиши запись в конец раздела 11 «Журнал работ»** по шаблону ниже. Старые записи не удаляй и не переписывай — только добавляй.
3. **Если изменилось состояние, обнови разделы 2–10** (текущее состояние, карта файлов, команды, подводные камни, следующие шаги) — чтобы следующий агент не читал весь журнал.
4. **Факты о внешних API записывай только проверенные** (реальным запросом), с датой. Предположения помечай как предположения.
5. **Никаких секретов в этом файле**: ключи, токены, Telegram ID, содержимое `.env` — нельзя. Можно писать, *какие* переменные нужны.
6. Пиши кратко и по делу; ссылки на файлы — относительные пути.

Шаблон записи журнала:

```markdown
### ГГГГ-ММ-ДД — <агент/модель> — <тема>
**Запрос пользователя:** …
**Сделано:** …
**Файлы:** …
**Проверки:** тесты/сборка/ручная проверка — что запускал и результат
**Находки и решения:** …
**Не сделано / открыто:** …
**Коммиты:** <hash> …
```

---

## 1. Проект кратко

- **Что это.** Закрытое Telegram Mini App для личного использования заказчика: спортивная аналитика, экспрессы с обоснованиями, повторная проверка перед матчем, история результатов. Ставки, платежи, букмекерские аккаунты — вне проекта.
- **ТЗ:** [SPORTIQ_TZ_full.md](SPORTIQ_TZ_full.md) (версия 2.0, 29.11.2026). Ключевые разделы: 4 (каталог), 5 (данные и правила экспресса), 6 (жизненный цикл), 9 (архитектура, роль ИИ), 11 (API и Telegram), 15 (вопросы к заказчику).
- **Пользователь** общается по-русски, вносит секреты в `backend/.env` сам (ключи в чат не присылает). Предпочитает пошаговую работу с понятным отчётом.
- **Репозиторий:** `github.com/rishcon/miniapp_bot` (публичный), ветка `main`. Бот: `@miniappppp_bot`.
- **Главный принцип ТЗ:** не выдумывать данные. Нет источника — «Данные недоступны» с причиной. Демо не смешивать с реальными данными. Точность не обещать.

## 2. Текущее состояние (на 01.12.2026)

**Работает:**
- Frontend (React 19 + Vite + Tailwind) **с 01.12.2026 собирается в Docker-образе и отдаётся сервером с корня** того же адреса, что и API (`https://<IP-через-дефисы>.sslip.io/`); бот сам ставит кнопку меню на `WEBAPP_URL` (в `.env` — адрес сервера). API в сборке — тот же адрес (пустой `VITE_API_BASE_URL`). Старая страница GitHub Pages (`https://rishcon.github.io/miniapp_bot/`) с 01.12.2026 — **переадресация на сервер** (ветка `gh-pages`: `index.html`/`404.html`, сохраняют `?` и `#` с данными входа Telegram). `npm run deploy` её перезапишет демо-сборкой — не запускать без надобности.
- **Backend круглосуточно на сервере (с 01.12.2026; временно, до VPS заказчика) — в Docker (с 01.12.2026 16:01):** Ubuntu 24.04, постоянный HTTPS-адрес через sslip.io (`<IP-через-дефисы>.sslip.io`), сертификат Let's Encrypt выдаёт Caddy на хосте. Docker Compose `deploy/docker-compose.yml` (проект `sportiq`): контейнеры `api` (`127.0.0.1:8010` — порт 8000 на сервере занят другим проектом), `worker`, `bot`; данные — `~/sportiq-data` (`sportiq.db`, `media/`). systemd-сервисы `sportiq-api/worker/bot` остановлены и выключены (не включать — второй бот!). Подробности — раздел 4 «Сервер». `npm run tunnel` не используется.
- Telegram-авторизация: проверка подписи `initData` на сервере (проверено вживую — входы из Telegram проходят). **Доступ (с 02.12.2026):** `ALLOWED_TELEGRAM_IDS` — администраторы (убираются только в `.env`); остальным доступ выдаёт администратор в «Настройки → Доступ» (`GET/POST /api/v1/access`, `DELETE /api/v1/access/{id}`, `POST /api/v1/access/{id}/deny`; таблица `access_grants`, миграция `d4a1c9e7b2f3`, `services/access.py`) или кнопкой в боте: посторонний пишет `/start` → видит свой ID, администраторам приходит запрос «Дать доступ / Отклонить» (один раз; отклонённый повторно не просит). Проверка на каждом запросе API — снятие действует сразу; уведомления — всем, у кого есть доступ (`access.allowed_ids`), оповещения о сбоях — только администраторам.
- Реальные экспрессы по коэффициентам 1xBet (методика **market-v1**), повторная проверка за 30 минут, расчёт результата в историю, уведомления через бота.
- ИИ (OpenAI, `gpt-5-mini`): объяснение экспрессов строго по фактам; извлечение сведений из новостей.
- Погода (Open-Meteo), новости (11 RSS-лент), травмы (футбол), очные встречи, форма/отдых (накапливаются), движение коэффициентов, полнота данных.
- В незакоммиченном рабочем дереве подключён Tennis API: расписание и результаты ATP/WTA/Grand Slam, покрытия, рейтинги, профили, история, H2H, парная/микст-нагрузка, кеши и контроль квоты. Реальный sync и рейтинги проверены 29.11.2026.
- **Футбольные экспрессы из коэффициентов Flashscore (с 30.11.2026, вечер):** котировки 1xBet.kz/Fonbet.kz/Oinabet копируются в `odds_snapshots` (provider=flashscore, `services/flashscore_odds.py`); market-v1, повторная проверка (официальный состав Flashscore до начала → «подтверждён») и расчёт (счёт «Основное время» при стадии 3) работают для футбола. Перевод рынков сверен на 8718 рассчитанных котировках — 0 расхождений.
- **ИИ-проверка кандидатов перед сборкой (с 30.11.2026):** `ai/precheck.py` (OpenAI Responses + `web_search`, факт принимается только если ссылка есть среди открытых страниц), `services/pick_check.py` (правила: ветер/осадки для тоталов, отдых в футболе; решение: свежий ≤72 ч high «против» → снять, ≥2 medium → снять; «под вопросом» и «другое» ≤ medium; давние факты и уравновешенные потерями соперника не снимают), таблица `pick_checks` (миграция `b7e2c4d1f9a0`). ИИ только снимает события, исход выбирает рынок. Показ: «Новости, составы, отдых и погода» в деталях экспресса и на вкладке «Аналитика».
- **Игровой день 06:00–06:00 по Алматы** (`services/gameday.py`): `matches.date`, дата сборки, «Вчера/Сегодня/Завтра» на «Матчах». Решение пользователя: ночные матчи Европы (00:00–02:00) относятся к предыдущему вечеру.
- **Лестница обновлений Flashscore** по времени до начала + быстрый цикл worker раз в 5 минут (ближайшие 2,5 ч: состав каждые 10 мин до официального). Кнопка «Обновить» в карточке матча: `POST /api/v1/matches/{id}/refresh` (антиспам 60 с; auto при открытии — если данным >10 мин). Суточный обход коэффициентов API-Sports для всех матчей сегодня/завтра (запас 25 запросов на сборку).
- **Хоккей из Flashscore (код с 01.12.2026, коммит `5d80b9d`):** КХЛ, НХЛ, АХЛ, ЧМ, Олимпиада — страницы `/hockey/...`, счёт по периодам + овертайм + основное время, составы (звенья), отсутствующие, броски, форма, коэффициенты 1xBet.kz/Fonbet.kz/Oinabet на основное время → market-v1, повторная проверка, кнопка «Обновить». API-Sports для хоккея выключается автоматически, когда разрешён сетевой сбор Flashscore (откат — `HOCKEY_API_SPORTS_ENABLED=true` или `FLASHSCORE_SPORTS=football`). SerpApi (таблица КХЛ из Google Sports) для хоккея остаётся. Старые карточки `as-hockey-*` привязываются к матчам Flashscore без дублей (проверено на копии рабочей БД: 87 связей, 0 дублей, 13 матчей с коэффициентами за 70 запросов).
- **Баскетбол из Flashscore (код с 01.12.2026):** все включённые турниры каталога, **включая Единую лигу ВТБ**; четверти, овертайм, основное время; составы, отсутствующие, броски/подборы, форма; коэффициенты «матч с овертаймом» (период `match`, как было у API-Sports) и «основное время» (`regular_time`) → market-v1, повторная проверка, «Обновить». API-Sports для баскетбола выключается при разрешённом сетевом сборе (откат `BASKETBALL_API_SPORTS_ENABLED=true`). Проверено на копии рабочей БД (90 запросов): 24 из 28 турниров найдены автоматически, ВТБ — 6 матчей, 114 новых карточек, старые карточки API-Sports связаны, дублей 0; женский Евробаскет автоматически совпал с «Чемпионатом малых государств» — исправлено ручными привязками `MANUAL_PAGES` (AmeriCup в разделе «Мир», WNBL, TKBL).
- **Волейбол из Flashscore (код с 01.12.2026):** все 44 включённых турнира (32 найдены автоматически, 12 — ручные привязки `MANUAL_PAGES`: континентальные чемпионаты, женский ЧМ, TAURON Liga); партии и очки; форма; коэффициенты — победитель (`match`), тотал очков и фора по очкам с линиями больше ±2,5 (`match_points`); **малые линии форы (до ±2,5) не переносятся** — партии или очки не различимы. API-Sports для волейбола выключается при разрешённом сетевом сборе (откат `VOLLEYBALL_API_SPORTS_ENABLED=true`). Проверено на копии рабочей БД (120 запросов): 150 новых карточек, старые карточки связаны, дублей 0.
- **Теннис: Tennis API + Flashscore (код с 01.12.2026, `services/flashscore_tennis.py`):** расписание, категории (ATP 250/500/1000, WTA, Большой шлем), рейтинги, H2H — Tennis API; матч связывается с событием Flashscore по странице турнира (`/tennis/atp-singles|wta-singles/<slug>/`: адрес из списка на `/tennis/` или угаданный из названия/города; связь только если найдены оба игрока, ±36 ч; обратный порядок игроков → `extra.swapped`). Из Flashscore: коэффициенты (победитель — период `match`, тотал и фора по геймам — `match_games`) → market-v1 и повторная проверка, русские имена игроков и турнира (английские — `participantAEn/BEn/tournamentEn`, Tennis API их не затирает), итог и сеты при завершении, расчёт события — **как рассчитал Flashscore** (WON/LOST/RETURN; при отказе без расчёта — ждёт). Живая проверка — с конца декабря (сейчас межсезонье, матчей ATP/WTA в БД нет).
- **Уведомления и наблюдение (01.12.2026):** «вышел официальный состав» по событиям экспрессов за ≤3 ч до начала (`lifecycle.notify_lineups`, переключатель `lineupsConfirmed`, один раз на событие); оповещение о недоступности источника (`services/monitoring.py`: Flashscore >3 ч без успешного обращения или отказ доступа, Tennis API >26 ч, RSS >6 ч; одно сообщение на сбой + «снова работает»; получатели `ALERT_TELEGRAM_IDS`, по умолчанию первый из `ALLOWED_TELEGRAM_IDS`; при остановленном worker молчит). Часовой цикл Flashscore идёт в отдельном потоке worker (≈15 мин), порядок: страницы турниров с матчами рядом → коэффициенты предстоящих → остальные страницы → сыгранные. «Сегодня»: цветной итог у события и экспресса (`result` в `/expresses`; жёлтый — ждёт/идёт, зелёный — прошло, красный — нет). «Матчи»: фильтр по полу (`/matches?gender=`). «Назад» в деталях экспресса — день экспресса.
- **Интерфейс в стиле iOS (01.12.2026):** экраны матча/экспресса въезжают поверх списка (`ui/PushPage.tsx`: свайп от левого края, кнопка Telegram «Назад» закрывает с анимацией, список сохраняет прокрутку); крупные заголовки со сжатием в полосу с размытием (`ui/LargeTitle.tsx`); сегмент-контролы (`ui/Segmented.tsx`); нижние панели с пружиной и смахиванием вниз (портал в body); скелетоны; учёт «Уменьшения движения». «Сегодня» — сводка дня (прошло/не прошло/идёт/ждёт, ближайший матч с отсчётом, повторная проверка); «Матчи» — поиск по командам/игрокам/турнирам за 3 дня, «таблетки» видов спорта, компактные строки; «История» — `HistoryStats.tsx` (проходимость, столбцы по дням, по видам спорта и типам исходов; цвета статусов проверены валидатором палитры: светлая `#157A36/#FF7A6E`, тёмная `#127A36/#EE6A5F`). **Ловушка:** анимация с `transform` и `fill-mode: both` делает предка «контейнером» для `position: fixed` — fixed-элементы уезжают; анимации появления — `backwards`, fixed-слои — через `createPortal`. Снимки экрана: демо-сборка + Playwright из `~/.npm/_npx` и headless-shell из `~/.cache/ms-playwright` (Node 22), ширина 390.
- **Футбол — единственный источник Flashscore (с 30.11.2026):** API-Sports и SerpApi для футбола выключены (`FOOTBALL_API_SPORTS_ENABLED=false`, `FOOTBALL_SERPAPI_ENABLED=false`, код сохранён для отката). Сетевой сбор `services/flashscore_network.py` готов и проверен на 6 лигах, но **выключен**: нет права на автоматизированное использование данных (`FLASHSCORE_NETWORK_ENABLED`, `FLASHSCORE_USAGE_PERMISSION`). Пока права нет, карточки футбола не обновляются, источник показан как offline. Экспрессы по футболу не формируются (нет коэффициентов).
- **Flashscore (футбол, импорт HAR):** архив матчей, таблицы с зонами/формой, статистика по таймам, составы с расстановкой, 4160 записей статистики игроков на матч, события, H2H, начальные/последние коэффициенты; карточка матча и `GET /api/v1/matches/{id}/football`. Сетевой доступ к Flashscore не используется (нет разрешения поставщика).
- **Бэктест market-v1 (01.12.2026):** `services/backtest.py`, CLI `flashscore-backtest --since D [--until D] [--out F.json]` — те же функции отбора, что в сборке, на начальных и последних коэффициентах Flashscore (`odds_open_latest`), итог — расчёт ставки Flashscore; калибровка рынка, разбивки по видам спорта/рынкам. История коэффициентов догружается `flashscore-backfill-odds --since D [--max-requests 3000 --reserve 1500]` (form+odds = 2 запроса на матч, ≈8 с; от новых к старым; отметка `netFetched.oddsFinal`). Проверено: Flashscore отдаёт коэффициенты с расчётом и у матчей годовой давности (все 4 вида спорта).
- **Учёт ИИ-проверки (02.12.2026):** `services/precheck_audit.py`, CLI `precheck-audit [--out F.json]` — по каждой записи `pick_checks`: категория (снято / факты «против» / только «за» / без фактов), итог исхода (`lifecycle.leg_result`), вероятность рынка и кэф 1xBet на момент проверки (снимки до проверки + 15 мин — снимок той же сборки пишется позже), сдвиг кэфа до начала матча. Раздел «Проверка новостей ИИ» в отчёте бэктеста (`scripts/backtest-report.py <bt.json> <notes.json> <out.html> [audit.json]`).
- **Winline и лучший кэф (02.12.2026):** коэффициенты Winline.ru приходят из Flashscore при регионе RU — клиент запрашивает основной регион (KZ) и `FLASHSCORE_EXTRA_ODDS_GEOS` (по умолчанию `RU:RU-MOW`) и объединяет ответы (`client.merge_odds`; +1 запрос на матч). Сбой запроса RU → ответ с `_partialGeos`, котировки Winline не считаются снятыми. Отбор: вероятность — медиана всех контор без маржи; общий кэф — по каждой конторе отдельно (см. пункт «Общий кэф экспресса»); `oddsCompare` в событии. С Winline тоталы и форы набирают 3 конторы (1xBet, Winline, Oinabet). **Olimpbet — подключён 02.12.2026 отдельным поставщиком** (см. ниже).
- **Olimpbet (02.12.2026):** `providers/olimpbet.py` (клиент публичного JSON-API olimpbet.kz без cookie, перевод рынков), `services/olimpbet_sync.py`: привязка матчей раз в час (`/api/v2/events` по 4 видам спорта на 48 ч, 1 запрос на вид; проход 1 — обе команды и ±3 ч, проход 2 — ±15 мин, пол совпадает, одна команда точно или обе похоже с транслитерацией, только единственный кандидат) → `provider_match_links` (provider=olimpbet); коэффициенты матча (`/api/events/{id}`, ~1 МБ) — вместе с коэффициентами Flashscore в `fetch_match_parts`, только для матчей ближайших 48 ч (`OLIMPBET_ODDS_WINDOW_HOURS`). В блоке «начальный → последний» Olimpbet — первый увиденный и последний снимок. `odds.latest_quotes` объединяет котировки основного источника и дополнительных (`SUPPLEMENT_PROVIDERS`). `ODDS_BOOKMAKERS` по умолчанию 1xBet,Winline,Olimpbet — лучший кэф среди трёх. Первая живая привязка: 767 матчей Olimpbet на 48 ч → 119 наших (футбол 17/17, хоккей 19 — остальные НХЛ ещё не в линии, баскетбол 23/26, волейбол 60/72); кубков в каталоге нет — их матчи остаются без пары.
- **Общий кэф экспресса — отдельно у каждой конторы (02.12.2026, требование заказчика):** кэфы разных контор не перемножаются. `express.combo_book_totals` / `best_book` / `pin` — при отборе (бот, свой экспресс, бэктест) комбинация допустима, только если хотя бы у одной конторы есть все события (тот же рынок/период/сторона/линия), все её кэфы в диапазоне и её произведение ≥ минимума; экспресс оформляется у конторы с наибольшим общим кэфом (свежие котировки важнее устаревших, порог `ODDS_STALE_AFTER` 60 мин = frontend). В отчёте: `bookmaker`, `bookmakerTotals` [{bookmaker, available, total, missing, fetchedAt, stale}], `bestBookmaker`; `oddsCompare` события — с `fetchedAt`. Повторная проверка: `_check_quote` обновляет кэфы события у всех контор, `lifecycle.rebalance_bookmaker` переводит весь экспресс к конторе с наибольшим общим кэфом (только пока ни один матч не начался); если ни у одной нет всей комбинации — события, снятые у текущей конторы, отменяются. История хранит `bookmaker`/`bookmakerTotals`; «История» → «По конторам» (итог при ставке 1 на каждый, `computeBookmakerStats`). Интерфейс: `ui/BookTotals.tsx` — строка трёх значков с итогами под общим кэфом (наибольший — полужирным, «—» — нет всех событий, «устарели: …» в строке обновления). Тесты — `tests/test_book_totals.py`. Старые отчёты (до 02.12 вечера) могли смешивать конторы по событиям — у них нет `bookmakerTotals`.
- **«Обновить» на вкладке «Экспрессы» (02.12.2026):** `POST /api/v1/expresses/refresh-odds?date=` — по матчам экспрессов дня, которые ещё не начались: только коэффициенты (`match_refresh.refresh_odds`: Flashscore KZ+RU и Olimpbet, не чаще раза в минуту на матч; API-Sports — как кнопка матча), затем `lifecycle.refresh_express_odds` — кэфы события у всех контор, общий кэф у каждой, переход всего экспресса к конторе с наибольшим (`rebalance_bookmaker(cancel=False)`: события не отменяются, это делает только повторная проверка; `recheckedAt` не ставится). Новая версия отчёта при каждом фактическом обновлении (время кэфов), запись «Обновление коэффициентов» в истории изменений — только если кэфы изменились; прогноз в карточке матча синхронизируется. ~6,5 с на 4 матча. Pull-to-refresh по-прежнему только перезагружает данные.
- **Только 1xBet, Winline, Olimpbet (02.12.2026, решение пользователя):** `ODDS_ALLOWED_BOOKMAKERS` (по умолчанию эти три; `*` — все, так в тестах) — Fonbet.kz и Oinabet не участвуют ни в оценке вероятности, ни в показе (`latest_quotes`, таблица коэффициентов, «начальный → последний»). Сырые котировки в `odds_open_latest` сохраняются (бэктест). При `EXPRESS_MIN_BOOKMAKERS=3` исход должны котировать все три конторы; для волейбола и НХЛ — 2 (`EXPRESS_MIN_BOOKMAKERS_BY_SPORT=volleyball:2,hk-nhl:2` — вид спорта или ID турнира; у Winline во Flashscore нет волейбола и НХЛ, КХЛ и АХЛ — есть, проверено 02.12.2026). Значки контор — `public/bookmakers/` (1xbet.png — иконка с 1xbet.kz, winline.png — с winline.kz, winline.ru с сервера недоступен; olimpbet.svg — favicon из HAR), компонент `ui/BookmakerIcon.tsx`.
- **model-v1 (этап 3, 02.12.2026) — режим наблюдения (решение пользователя):** вероятности модели в карточках (`payload.modelV1`, шаг worker `model_v1_cycle` раз в час, 72 ч вперёд, ~10 с) и в событиях экспресса (`leg.modelCheck` — модель/рынок/согласна, `calculatedProbabilityPct` = вероятность модели); на отбор НЕ влияет. История коэффициентов догружается автоматически после каждого часового цикла Flashscore в том же потоке (`MODEL_HISTORY_SINCE`=2025-08-01, `MODEL_HISTORY_REQUESTS_PER_CYCLE`=400, резерв `MODEL_HISTORY_RESERVE`=1500 от суточного лимита). Пересчёт фильтра: `python -m app.cli model-filter-eval --since 2025-08-01` (согласна/против, с ошибкой среднего `roiSe`); решение о включении фильтра — когда разница устойчиво больше 2 ошибок. Модель: `services/model_v1.py` — рейтинги по архиву Flashscore по ходу времени (футбол/хоккей — Пуассон по голам, хоккей по основному времени; баскетбол — нормальная модель разницы/суммы; волейбол — Эло); вид спорта команды — по турнирам каталога (у `teams.sport` нефутбольных команд стоит football!). `services/model_eval.py` + CLI `model-eval --since D [--variant latest|opening]`: обучение смешивания с рынком на ранних днях, проверка на поздних. Итог на 01.11–01.12.2026 (4 927 исходов): модель сама хуже рынка (logloss футбол 0.664 против 0.642), смешивание не улучшает проверку, «ставки по перевесу» — в минусе. Как фильтр market-v1 (правило «модель ≥ рынок», без подгонки) на начальных коэффициентах: согласна — 248 ставок, +5,8%; против — 384, −4,8% (на последних −4,0% / −8,4%) — направление устойчивое, но выборка мала (разброс ±6%).
- **Описание «как настоящий прогноз» (03.12.2026, запрос заказчика):** к доводам добавлены турнирная ситуация (`rationale.motivation`: место, очки, отрыв до соседних зон по `note` таблицы и от лидера), потери (`card.injuries`, имена и причины, «за/против» при разнице ≥2) и график (`services/travel.py`: дни отдыха, матчи за 7 дней, прошлый матч дома/в гостях, перелёт в км). Домашний город команды — ИИ с поиском в интернете один раз на команду пачкой при сборке (`ai/team_places.py`, `travel.ensure_places_isolated` — своя сессия БД), город проверяется геокодингом Open-Meteo (нет на карте — не принят), хранится в `team_places` (миграция `e7b3d2f1a9c4`); расстояние — по координатам (гаверсинус), не со слов ИИ; вызовы учитываются в суточном лимите ИИ. ИИ (PROMPT_VERSION express-v6) пишет описание 4–6 предложений: ситуация → потери → график/перелёты → форма → рынок → «Предполагаем, что …». Экран экспресса — раздел «Прогноз»: описание крупно, факты — «На чём основано» (свёрнуто).
- **«Почему этот исход» (03.12.2026):** `services/rationale.py` — доводы по каждому событию из данных карточки: оценка рынка (вероятность, кэфы контор), форма (победы в 5 последних), места в таблице, результативность против линии тотала и средняя разница против форы (футбол/хоккей/баскетбол; счёт в `recentA/B` — с позиции команды), очные встречи, движение кэфа (≥3%), отдых, новости проверки ИИ со ссылкой; у каждого `stance` за/против/нейтрально; нет данных — нет пункта. `leg.rationale` пишется при сборке (бот и свой), повторной проверке и ручном обновлении кэфов; `prediction.rationale` — в карточке матча. ИИ (`explainer`, PROMPT_VERSION express-v5) получает пункты как факты `L{n}.why{k}` с пометкой [за]/[против] и пишет конкретное «почему», доводы против — в risks. Интерфейс: `ui/WhyList.tsx`; экран экспресса — раздел «Почему эти события» (текст ИИ + доводы) вместо свёрнутой «Аналитической оценки»; карточка матча — «Почему этот исход» в обзоре.
- **«Поделиться» экспрессом (03.12.2026):** кнопка на экране экспресса → панель `ShareSheet.tsx`: **только картинка, без подписи и кнопок (решение заказчика 03.12.2026)**; «Отправить в Telegram» (`POST /api/v1/expresses/{id}/share?target=telegram` → Bot API `savePreparedInlineMessage` с фото-результатом → `WebApp.shareMessage`, Bot API 8.0; на старых клиентах — `t.me/share/url`), «Другие приложения» (`GET …/card.png` → `navigator.share` с файлом; иначе `WebApp.downloadFile` по `target=link`; иначе — в чат с ботом), «Прислать в чат с ботом» (`target=bot` → `sendPhoto` пользователю, оттуда «Переслать»). Картинка — `services/share_card.py` (Pillow, шрифт Manrope OFL в `app/assets/fonts`, 1080 px, заливка по итогу; без надписей «SPORTIQ» и нижней строки; общий кэф у контор со значками; в событии — «вид спорта · страна · турнир», эмблемы команд из `MEDIA_DIR` (только локальные `/media/logos`), значок конторы у кэфа; значки контор — `app/assets/bookmakers/*.png`, olimpbet.png сделан из svg через headless Chromium). Публичная ссылка для Telegram — `/api/v1/share/{id}/{hmac}.jpg|png` (подпись от `SESSION_SECRET`, Telegram принимает фото только JPEG); без подписи — 404. Зависимость `pillow==13.0.0`.
- **Живой счёт (03.12.2026):** из Olimpbet — `GET /api/v2/events?live=true&sport-ids=…` (1 запрос на вид спорта, раз в 3 мин, только если есть идущие матчи, привязанные к Olimpbet; `olimpbet_sync.live_scores` → `payload.live` {score, clock, periods, updatedAt}). В `statistics`: `score`, `current_time` (футбол), `remaining_time` (хоккей/баскетбол), `scores_by_periods`, `match_phase`. **Счёт — с позиции хозяина `homeCompetitorIds`, не первого в `competitors`** (проверено 02.12.2026 по живым кэфам на 4 видах спорта: ведущая сторона — фаворит, и при обратном порядке списка); разворот под нашего хозяина — `orientation`/`loose_orientation`. Показ — `olimpbet_sync.live_overlay` в API (`_shown`, `_with_results`): свежий (≤10 мин) живой счёт поверх незавершённого матча, статус «идёт», `liveClock` («69′», «2-й период»), периоды; итог Flashscore всегда важнее. Матчи без привязки к Olimpbet — «идёт» и время с начала без счёта. `OLIMPBET_DAILY_REQUEST_LIMIT` по умолчанию 3000 (в `.env` у пользователя не задан).
- **Итоги матчей (03.12.2026):** у идущего матча счёт со страницы турнира не показывается (это снимок у начала, а не текущий счёт). Быстрый цикл (5 мин): `heal_cards` — карточка подтягивает итог/перенос из архива; `finishing_competitions`/`refresh_finishing` — пока матч должен был закончиться (футбол 110, хоккей 140, баскетбол 125, волейбол 95 мин) или итог неполный (`result_incomplete`: стадия не из `FINAL_STAGES`, например из формы команд без очков партий), страница турнира перечитывается раз в 10 мин (до 8 ч), карточки всех матчей турнира обновляются. Расчёт: нет своих данных → итог по расчёту конторы во Flashscore (`_provider_result_any`); коэффициенты с итогами после матча дозапрашиваются для всех событий экспрессов. Оповещение администратору `monitoring.check_results`: событие без итога через 3 ч после ожидаемого окончания (теннис — 4 ч), одно на матч.
- **Наблюдение (02.12.2026):** наблюдатель за worker — в контейнере бота (`monitoring.check_worker` раз в 5 мин: нет отметок `sportiq` в sync_runs > 20 мин → одно сообщение с командой перезапуска, затем «снова работает»); Olimpbet — в «Источниках данных» (`data_sources.id=olimpbet`, обновляется при привязке) и в оповещениях (>3 ч без успешного обращения). `FLASHSCORE_DAILY_REQUEST_LIMIT` у пользователя поднят до 10000 (02.12, на время догрузки истории; вернуть 5000 после).
- **Свой экспресс (02.12.2026):** «Сегодня» → «Собрать свой экспресс» (`CustomExpressSheet`): день (сегодня/завтра), виды спорта, 2–4 события, общий кэф от 2.5/3/4/5, исходы (победа/тотал/фора), риск (надёжнее 1.25–1.70 / баланс 1.40–2.10 / выше кэф 1.80–2.60). `services/custom_express.py` + `POST /api/v1/expresses/custom`, `DELETE /api/v1/expresses/{id}` (пока ни один матч не начался); отчёт `my-<дата>-N` «Мой экспресс №N» — повторная проверка, расчёт, «История» (пометка «мой»), уведомления как у бота; не занимает места бота, ИИ не объясняет и не проверяет новости; не больше 5 в день; «Собрать заново» — те же параметры без матчей текущего. Уведомления `notify_match_events` (переключатели matchStarted / matchFinished / expressFinished): матч начался (первые 30 мин, один раз на матч), событие рассчитано со счётом, экспресс решён; только последние 12 ч.
- Тесты: frontend 20 (`npm test`), backend 225 (`pytest`) на 02.12.2026 (сервер) — всё зелёное.

**Запущено на сервере (с 01.12.2026):** Docker-контейнеры `sportiq-api-1`, `sportiq-worker-1`, `sportiq-bot-1` (restart unless-stopped, Docker в автозапуске), на хосте — `caddy` и таймер `sportiq-backup.timer`. Бот в polling без конфликта. **Второй экземпляр бота запускать нельзя** (нигде: ни systemd `sportiq-bot`, ни `npm run tunnel` дома, ни второй сервер) — Telegram отдаёт `TelegramConflictError`.

**Не сделано / ограничено:**
- Сервер временный: переезд на VPS заказчика (с доменом) впереди. Вернуть демо-сборку без сервера: `npm run deploy`.
- Турнирные таблицы теперь берутся из **Google Sports (SerpApi)** для футбола/хоккея/баскетбола (проверено: Ла Лига, КХЛ); у API-Sports Free таблица текущего сезона закрыта. Остальные турниры подключаются постепенно в пределах квоты 250/мес. Полная форма за сезон и календарь дальше завтра на API-Sports Free недоступны — частично дополняются матчами Google Sports.
- Коэффициенты Olimpbet/Winline — нет источника (Единая лига ВТБ теперь есть — Flashscore). Теннис в market-v1 подключён через коэффициенты Flashscore (01.12.2026), вживую не проверен — межсезонье.
- Новости и погода **на выбор исхода не влияют** (только показываются и объясняются ИИ). Своя прогнозная модель — этап 3 ТЗ.
- YouTube, мнения сторонних аналитиков, денежные объёмы ставок — не подключены.

## 3. Архитектура и карта файлов

```
frontend (корень репо)          backend/ (Python 3.12)
  src/App.tsx  ──HTTP──▶  app/main.py + app/api/v1.py  ──▶ SQLite (sportiq.db)
  src/services/api.ts            app/worker.py (фон: синхронизация, сборка, проверки, ИИ)
                                 app/bot/main.py (aiogram: /start, кнопка, рассылка outbox)
```

**Frontend** (`src/`):
- [src/App.tsx](src/App.tsx) — загрузка данных: экспрессы за *выбранную* дату, матчи окном (постранично), история за период; Telegram-вход; настройки с подтверждением сервера.
- [src/services/api.ts](src/services/api.ts) — режимы `demo`/`fastapi` (из `VITE_DATA_MODE`, в prod пользователь не меняет), сессия Bearer, типизированные ошибки 401/403/404/422/429/5xx, `/auth/dev` только при `npm run dev`.
- [src/types/analytics.ts](src/types/analytics.ts) — типы. `ReadinessStatus` (готовность) отдельно от `isChanged` (факт изменения). `competitionId` вместо названий турниров.
- [src/utils/analyticsLogic.ts](src/utils/analyticsLogic.ts) — правила экспресса (`validateExpressRules`), фильтры, `deriveExpressReadiness`.
- [src/data/mockData.ts](src/data/mockData.ts) — демо-набор (используется в demo-сборке и выгружается в backend `npm run export:demo`).
- Экраны: `TodayPage`, `MatchesPage`, `MatchDetailPage` (вкладки Обзор/Статистика/Аналитика/Коэффициенты/Источники), `ExpressDetailPage` (блок ИИ), `HistoryPage`, `SettingsPage`.

**Backend** (`backend/app/`):
| Файл | Назначение |
| --- | --- |
| `config.py` | Все настройки из `.env` (pydantic-settings); `validate_for_runtime` не даёт запуститься вне dev без `BOT_TOKEN`/`SESSION_SECRET`/`ALLOWED_TELEGRAM_IDS`/HTTPS `WEBAPP_URL` |
| `security.py` | Проверка Telegram `initData` (HMAC, `auth_date`), подписанные сессии |
| `api/v1.py`, `api/deps.py` | Маршруты `/api/v1/*`, авторизация на каждом запросе, rate limit входа, демо скрыто при `ENV=prod` |
| `models/__init__.py` | Все таблицы (см. ниже) |
| `providers/api_sports.py` | Клиент API-Sports: лимиты, повторы, статусы, нормализация 4 видов спорта, odds/lineups/injuries/h2h |
| `providers/api_sports_odds.py` | Разбор рынков коэффициентов (ID рынков по видам спорта, **соглашение о форах**) |
| `providers/tennis.py` | Незавершённый клиент Tennis API: ATP/WTA, расписание, результаты, рейтинги, профили, история, H2H, покрытия и коэффициенты |
| `providers/open_meteo.py`, `providers/rss.py` | Погода и RSS (defusedxml) |
| `services/sync.py` | Синхронизация матчей по дате; `merge_payload` — обновляет только поля поставщика |
| `services/odds.py` | Снимки коэффициентов (только при изменении), рыночная вероятность без маржи |
| `services/express.py` | Сборка экспрессов market-v1, payload экспресса, версии отчётов |
| `services/lifecycle.py` | Повторная проверка, расчёт результата, история, уведомления |
| `services/match_context.py` | Травмы, h2h, форма, календарь, усталость, движение коэффициентов, полнота |
| `services/weather.py`, `services/news.py` | Погода и новости |
| `services/tennis_sync.py` | Незавершённая синхронизация тенниса, кеши профилей/рейтингов, парная нагрузка и обогащение карточек |
| `ai/explainer.py`, `ai/news.py` | ИИ: объяснение экспресса по фактам; извлечение сведений из новостей; проверки ответов |
| `services/catalog_data.py`, `services/provider_mapping.py` | Каталог из раздела 4 ТЗ и привязка к ID лиг API-Sports |
| `providers/serpapi.py` | Клиент SerpApi (google_sports, google, Account API); ключ не попадает в логи (`RedactApiKey`) |
| `providers/wikidata.py` | Поиск kgmid турниров по Wikidata (P646), бесплатно |
| `services/google_sports_sync.py` | Квота/кеш SerpApi, kgmid, таблицы, матчи, лидеры, сопоставление команд и матчей, приоритеты, отчёт покрытия |
| `services/google_search.py` | Резервный поиск фактов (engine=google) → публикации «google-search» → ИИ-извлечение |
| `providers/flashscore/` | Разбор Flashscore: `text_parser` (÷¬~), `graphql_parser`, `har_importer` (без заголовков/cookies), `matches`, `standings`, `statistics`, `lineups`, `players`, `h2h`, `odds`, `tournaments`, `models`; `client.py` — сеть намеренно не реализована |
| `services/flashscore_network.py` | Сетевой цикл Flashscore (только при наличии права): поиск турниров, страницы сезона, сезоны, подробности матчей, история, карточки; блокировка ресурсов после 401/403/429 |
| `services/flashscore_sync.py` | Импорт HAR → архив, сопоставление с каталогом/API-Sports, блоки карточки, `football_details`, факты для ИИ, отчёт покрытия |
| `services/entity_matching.py` | Единое сопоставление команд/игроков/матчей (external_entity_links, правила подтверждения) |
| `services/football_metrics.py` | Воспроизводимые показатели на момент времени (форма 3/5/10, xG/xGA, отдых, нагрузка, стабильность состава) |
| `services/football_export.py` | Экспорт архива и признаков в CSV/Parquet (`flashscore-export`) |
| `models/football.py` | Таблицы футбольного архива |
| `providers/olimpbet.py`, `services/olimpbet_sync.py` | Olimpbet: клиент, перевод рынков, привязка матчей, коэффициенты (дополнительный поставщик) |
| `services/coverage.py` | Матрица покрытия → [docs/coverage.md](docs/coverage.md) |
| `worker.py` | Фоновый цикл раз в минуту, состояние в БД (переживает перезапуск) |
| `cli.py` | Ручные команды (см. раздел 4) |

**Таблицы:** `users`, `user_settings`, `competitions`, `matches` (ключевые поля + `payload` JSON в формате `MatchItem` фронта), `provider_match_links`, `express_reports` + `express_report_versions` (неизменяемые версии) + `express_items`, `history_expresses`, `history_events`, `odds_snapshots`, `sync_runs` (журнал всех запусков и остатка квоты), `notification_outbox` (идемпотентные ключи), `ai_explanations`, `publications`, `team_aliases`, `news_extractions`, `geo_cache`, `weather_snapshots`, `head_to_head_cache`, `data_sources`, `tennis_player_cache`, `tennis_ranking_cache`, `serpapi_requests` (журнал и кеш SerpApi), `external_entity_links` (kgmid ↔ внутренние ID), `standings_snapshots`, `external_games`, `competition_stats`; у `data_sources` флаг `is_demo`. Футбольный архив (`models/football.py`): `source_documents` (тела ответов, хеш), `seasons`, `teams`, `players`, `football_matches`, `match_team_stats`, `match_lineups` (версии), `match_player_stats`, `match_incidents`, `odds_open_latest`. Миграции: `backend/migrations/versions/` (12 шт., последняя `b7e2c4d1f9a0` — pick_checks).

**Скрипты:** [scripts/deploy-pages.sh](scripts/deploy-pages.sh) (`npm run deploy`), [scripts/tunnel.sh](scripts/tunnel.sh) (`npm run tunnel`), [scripts/export-demo-data.ts](scripts/export-demo-data.ts). Docker: `backend/Dockerfile`, `deploy/docker-compose.yml` (не проверялись). Сервер: [scripts/server-update.sh](scripts/server-update.sh), [scripts/server-backup.sh](scripts/server-backup.sh), [deploy/systemd/](deploy/systemd/), [deploy/Caddyfile](deploy/Caddyfile).

## 4. Как запустить и проверить

```bash
# Frontend
npm install
npm run lint && npm test && npm run build
npm run dev                                   # демо на localhost:3000
VITE_DATA_MODE=fastapi VITE_API_BASE_URL=http://localhost:8000 npm run dev   # против локального backend (нужен ENV=dev и DEV_AUTH_USER_ID)

# Backend (Windows, Git Bash; venv уже создан в backend/.venv)
cd backend
.venv/Scripts/python -m pytest                # 147 тестов
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app --port 8000
.venv/Scripts/python -m app.worker
.venv/Scripts/python -m app.bot.main          # только один экземпляр!

# CLI (backend/)
python -m app.cli quota | sync [--date D] | coverage [--refresh] | build [--date D] | recheck | settle
python -m app.cli explain | ai-check | enrich | backfill --days 1 --ahead 1 | seed-catalog | seed-demo
python -m app.cli sync --sport tennis | tennis-rankings
python -m app.cli flashscore-inspect --file F.har | flashscore-import --file F.har [--dry-run] [--force] | flashscore-coverage
python -m app.cli flashscore-review | flashscore-link --type match --ref <matchId> --external <fsId> | flashscore-export --out ../exports

# Публикация
npm run deploy        # демо-сборка без сервера на GitHub Pages
npm run tunnel        # backend(ENV=prod)+туннель+worker+бот+сборка на адрес туннеля; окно держать открытым
```

### Сервер (Linux, Docker) — основной режим с 01.12.2026

- Код: `~/miniapp_bot` (образ `sportiq-backend:latest` собирается из `backend/`), секреты `backend/.env` (`ENV=prod`, права 600; передаётся контейнерам через env_file, пути DATABASE_URL/MEDIA_DIR/FLASHSCORE_HAR_DIR перекрывает compose), данные `~/sportiq-data/sportiq.db` и `~/sportiq-data/media/` (права 700, владелец uid 1000 = пользователь контейнера). `research/` смонтирован только для чтения. venv `backend/.venv` остаётся для тестов и разовых команд.
- Контейнеры: `api` (миграции `alembic upgrade head` при старте, healthcheck), `worker` и `bot` стартуют после healthy api; `bot` — `WEBAPP_VERSION=auto` (версия = время запуска → кнопка меню с `?v=`). Логи json-file 10 МБ × 5. systemd-юниты в `deploy/systemd/` — только для отката (сейчас disabled); `sportiq-backup.service` + `.timer` (04:30) работают на хосте.
- HTTPS: Caddy из apt (2.6), `/etc/caddy/Caddyfile` (шаблон `deploy/Caddyfile`, имя `<IP-через-дефисы>.sslip.io`, `cert_issuer acme` — только Let's Encrypt). Наружу открыты только 80/443; 8010 слушает только localhost.
- **Обновить код:** `bash scripts/server-update.sh` (git pull → build → копия БД при новых миграциях → `up -d` → health); `--no-pull` — пересобрать локальный код. **sudo не нужен** (пользователь в группе docker) — агент обновляет сам. Каталог на чистой установке: `docker compose -f deploy/docker-compose.yml run --rm api python -m app.cli seed-catalog`.
- **Логи:** `docker compose -f deploy/docker-compose.yml logs -f api|worker|bot`, `journalctl -u caddy`; статус — `docker compose -f deploy/docker-compose.yml ps`; CLI — `docker compose -f deploy/docker-compose.yml exec api python -m app.cli <команда>`; циклы worker — `sqlite3 ~/sportiq-data/sportiq.db "select kind,status,started_at from sync_runs order by id desc limit 20"`.
- **Резервные копии:** `~/sportiq-backups/sportiq-YYYYMMDD-HHMMSS.db` (права 700), последние 7, `scripts/server-backup.sh` (по умолчанию `~/sportiq-data/sportiq.db`; sqlite3 `.backup` + `quick_check`). Вручную: `bash scripts/server-backup.sh`. Копия перед Docker: `sportiq-20261201-160057.db`; перед переездом на сервер: `backend/sportiq-before-server.db`.
- **Node.js:** системный v18 (Vite 8 не поддерживает) → Node 22 установлен в `~/.local/node22` (официальный архив, SHA-256 сверен); для npm-команд на сервере: `export PATH=$HOME/.local/node22/bin:$PATH`. `~/.bashrc` не менялся.
- **Frontend** — в образе (этап `node:22-slim` в `backend/Dockerfile`: lint + тесты + build), FastAPI отдаёт `/app/frontend` с корня (`FRONTEND_DIR`; `index.html` с `Cache-Control: no-cache`). Обновляется вместе с backend через `scripts/server-update.sh`. Контекст сборки — корень репозитория (`.dockerignore` в корне). Прежний способ (GitHub Pages) — только для демо: публикация с компьютера с правами push (на сервере — после `gh auth login && gh auth setup-git`, плюс PATH с Node 22): Git Bash `VITE_DATA_MODE=fastapi VITE_API_BASE_URL=https://<имя>.sslip.io npm run deploy` (кладёт и `api.json` с адресом).
- Время: systemd-timesyncd, синхронизировано.

GitHub Actions на аккаунте **заблокированы по биллингу** → workflow `.github/workflows/deploy-pages.yml` падает при каждом push (ожидаемо). Pages публикуются из ветки `gh-pages` скриптом.

## 5. Конфигурация (без значений!)

`backend/.env` (в git не попадает; шаблон — [backend/.env.example](backend/.env.example)):
- Основное: `ENV` (dev|demo|prod), `DATABASE_URL`, `BOT_TOKEN`, `ALLOWED_TELEGRAM_IDS`, `ALERT_TELEGRAM_IDS` (оповещения о сбоях), `SESSION_SECRET`, `WEBAPP_URL`, `CORS_ORIGINS`, `DEV_AUTH_USER_ID` (только dev).
- Данные: `API_SPORTS_KEY`, `API_SPORTS_RESERVE`, `ODDS_BUDGET_PER_SPORT`, `GAMES_SYNC_INTERVAL_MIN`; теннис: `TENNIS_API_KEY`, `TENNIS_API_HOST`, `TENNIS_API_DAILY_LIMIT`, `TENNIS_API_RESERVE`, `TENNIS_SYNC_INTERVAL_MIN`.
- Экспрессы: `ODDS_BOOKMAKERS` (1xBet,Winline,Olimpbet — лучший кэф среди них), `ODDS_ALLOWED_BOOKMAKERS` (какие конторы используются вообще; Flashscore: `FLASHSCORE_EXTRA_ODDS_GEOS`); Olimpbet: `OLIMPBET_ENABLED`, `OLIMPBET_REQUEST_INTERVAL_SEC`, `OLIMPBET_DAILY_REQUEST_LIMIT`, `OLIMPBET_ODDS_WINDOW_HOURS`, `OLIMPBET_LINK_INTERVAL_MIN`, `EXPRESS_MIN_TOTAL_ODDS` (3.0), `EXPRESS_MAX_PER_DAY` (2), `EXPRESS_LEG_MIN_ODDS`/`MAX_ODDS` (1.40/2.10), `EXPRESS_MIN_BOOKMAKERS` (3), `EXPRESS_MIN_LEAD_HOURS` (8), `RECHECK_MINUTES` (30), `ODDS_CHANGE_THRESHOLD` (0.15), `BUILD_LOCAL_TIMES` (07:00,12:00 по Алматы).
- ИИ: `OPENAI_API_KEY`, `OPENAI_MODEL` (gpt-5-mini), `OPENAI_REASONING_EFFORT` (low), `AI_MAX_OUTPUT_TOKENS`, `AI_DAILY_CALL_LIMIT` (по умолчанию 80; **у пользователя в `.env` стоит 40** — предложено поднять).
- SerpApi: `SERPAPI_KEY`, `SERPAPI_ENABLED`, `SERPAPI_MONTHLY_LIMIT` (250), `SERPAPI_MONTHLY_RESERVE` (30), `SERPAPI_DAILY_LIMIT` (7), `SERPAPI_HL`/`SERPAPI_GL`, `SERPAPI_SYNC_INTERVAL_MIN`, `SERPAPI_TTL_*` (часы).
- Футбол: `FOOTBALL_PROVIDER` (flashscore), `FOOTBALL_API_SPORTS_ENABLED`, `FOOTBALL_SERPAPI_ENABLED` (false); виды спорта из Flashscore — `FLASHSCORE_SPORTS` (football,hockey), откат хоккея — `HOCKEY_API_SPORTS_ENABLED`; сеть Flashscore: `FLASHSCORE_NETWORK_ENABLED`, `FLASHSCORE_USAGE_PERMISSION`, `FLASHSCORE_REQUEST_INTERVAL_SEC`, `FLASHSCORE_DAILY_REQUEST_LIMIT`, `FLASHSCORE_CYCLE_REQUEST_LIMIT`, `FLASHSCORE_SYNC_INTERVAL_MIN`, `FLASHSCORE_HISTORY_SEASONS`, `FLASHSCORE_DETAILS_DAYS_BACK/AHEAD`.
- Flashscore: `FLASHSCORE_ENABLED`, `FLASHSCORE_HAR_DIR` (../research/flashscore), `FLASHSCORE_IMPORT_INTERVAL_MIN` (30).
- Frontend (Vite, без секретов): `VITE_DATA_MODE`, `VITE_API_BASE_URL`, `VITE_BASE`.

Все ключи у пользователя заданы (проверено по наличию, значения не читались вслух).

## 6. Проверенные факты о внешних источниках (с датой)

**API-Sports, бесплатный тариф** (проверено 29.11.2026 реальными запросами):
- 100 запросов/сутки и 10/минуту **на каждый вид спорта** (football, hockey, basketball, volleyball — отдельные API на одном ключе). Сброс суток — предположительно 00:00 UTC.
- **`/status` расходует квоту** (сначала считали, что нет — ошибка исправлена). Остаток берётся из заголовка `x-ratelimit-requests-remaining` и журнала `sync_runs`.
- Ответы с ошибкой тарифа (`errors.plan`) квоту не расходуют.
- Матчи по дате: **только вчера/сегодня/завтра** («try from 2026-11-28 to 2026-11-30»). Догрузить историю или календарь на неделю нельзя.
- Запросы по `league+season` для текущего сезона закрыты (таблицы, odds по лиге). Параметр `last` закрыт.
- Доступно: матчи по дате, `/odds?fixture=` (футбол) / `/odds?game=`, `/fixtures/lineups` (футбол), **`/injuries?fixture=` (футбол)**, очные встречи: футбол `/fixtures/headtohead`, хоккей и волейбол `/games/h2h`, баскетбол `/games?h2h=`.
- Сезоны в `/leagues` не отсортированы — брать `current: true` или максимальный.
- Документация API-Sports отвечает 403 автоматическим загрузчикам → форматы сверялись по реальным ответам (образцы: `backend/tests/fixtures/api_sports/`).
- **Форы:** линия в подписи всегда с позиции хозяев: «Away -1.25» = фора гостей **+1.25** (проверено по сумме 1/коэф. у всех букмекеров). Ошибка здесь однажды перевернула исходы — есть тест.
- **Букмекеры:** 1xBet есть во всех 4 видах спорта. **Olimpbet и Winline отсутствуют.** Есть Pinnacle, Marathonbet, Bet365, Betano, Fonbet и др.
- Покрытие каталога: 95 из 121 включённого турнира найдено. Нет: Единая лига ВТБ, теннис (весь), ЧЕ по баскетболу (жен.), чемпионаты Южной Америки и NORCECA по волейболу. Неоднозначные (намеренно не привязаны): женские баскетбольные лиги Турции и России. Подробно — [docs/coverage.md](docs/coverage.md).
- Названия команд у поставщика на английском; город стадиона иногда неверный (у «Валенсии» — Valdivia).

**SerpApi / Google Sports** (проверено 29.11.2026 ключом пользователя, бесплатный план 250/мес, обновление 29.12):
- `engine=google_sports`: `sp` ∈ ft/bs/bb/cr/af/ih/rg (волейбола и тенниса нет), `type` league/team/game, `tab` gm/sn/pl/br/st/rn/ov.
- Ла Лига `/m/09gqx`: таблица (sn) — 20 строк, MP/W/D/L/GF/GA/GD/Pts/Last 5; матчи (gm) — `league_results.game_groups`, первая команда — хозяева (сверено по стадионам и с API-Sports); лидеры (st) — Goals/Assists/Yellow cards/Red cards; **игроки (pl) для футбольной лиги — «нет результатов»**.
- КХЛ `/m/03ykpkx`: таблица — groups → divisions, **без `rank` и названий групп**; поля GP/W/L/OTL/Pts/GF/GA/Diff.
- Волейбол через `engine=google`: `sports_results` есть, но таблица пустая — структурированных данных нет.
- Account API бесплатный, но показывает списание с задержкой; кешированные SerpApi поиски бесплатны (кеш SerpApi 1 ч). Ответ Account API содержит api_key и e-mail — сохраняются только поля квоты.
- **httpx логирует URL запросов на INFO, а ключ SerpApi передаётся в URL** → установлен фильтр `RedactApiKey`, в CLI httpx понижен до WARNING. 29.11 ключ один раз попал в вывод сессии — пользователю рекомендована смена ключа.
- kgmid турниров — Wikidata P646 (Freebase ID): «La Liga» → /m/09gqx, «KHL» → /m/03ykpkx. Wikimedia требует User-Agent с контактом (указан URL репозитория), иначе 403.
- Команды: API-Sports часто называет хоккейные клубы городами (Magnitogorsk, Cherepovets), Google — клубами (Metallurg Mg, Severstal) → такие пары только вручную (`serp-review` / `serp-link`).

**Flashscore** (проверено 30.11.2026 по двум HAR пользователя: АПЛ — страница таблицы; Арсенал — Манчестер Сити 2:2):
- Текст: записи `~`, поля `¬`, ключ/значение `÷`, ключи в записи повторяются. GraphQL — persisted-запросы по `_hash` (lph, dlie2, dmpe2, epmsse/epmsd, mmts, oce, ope2, dsos2...).
- Списки матчей сезона встроены в HTML страницы турнира (`cjs.initialFeeds['results'|'fixtures']`): 105 результатов и 109 предстоящих. AD — начало, AB/AC — статус/стадия (таблица стадий — `eventStageTranslations` страницы матча), AG/AH — счёт, BC/BD — 1-й тайм.
- **В блоке формы таблицы (LMC) время — только дата (полночь)**: не затирать им точное время матча.
- Сводка `df_sui`: IE=6 — игрок **уходит**, IE=7 — **выходит** (подписи поставщика перепутаны; сверено с составом). ID — добавленное время.
- `df_hh`: 298 строк, дубли по KP; при серии пенальти KL = счёт + 1 победителю серии, реальный счёт — KX/KY, серия — RPA/RPB.
- Азиатская фора Flashscore — линия **с позиции участника ставки** (66/66 котировок согласуются с итогом; у API-Sports — с позиции хозяев).
- Двойной шанс: участник хозяев = 1X, гостей = X2, без участника = 12. Букмекеры: 1xBet.kz, Fonbet.kz, Oinabet; Olimpbet/Winline нет; объёмов ставок нет.
- Игроки: 40 × 104 показателя; 13 типов без описания в справочнике; 0 стоит и у неприменимых/не вышедших — используется флаг `played`.
- Архив сезонов АПЛ: 114 прошлых + текущий (только ID, годы, стадии, победитель).
- Публичного API/лицензии для автоматического доступа не найдено.
- Сеть (проверено 30.11.2026 httpx без cookies/токенов): страницы www.flashscorekz.com — 200 (страны: 175; турниры на странице страны; встроенные results/fixtures текущего сезона — ~100–110 последних результатов и все предстоящие; страница прошлого сезона `<турнир>-2024-2025/results/` — ~109 последних матчей). GraphQL 46.ds.lsapp.eu: lph, dsos2, dlie2, dmpe2, epmsse/epmsd — 200. Фиды *.flashscore.ninja — 401 без `x-fsign` (не обходится). Коэффициенты global.ds.lsapp.eu — 400.
- В списке победителей сезона (lph) встречаются `null` — парсер их пропускает.

**Olimpbet.kz** (проверено 02.12.2026: HAR пользователя `research/sports-har/olimpbet/` + ~12 запросов с сервера без cookie, все 200): `GET /api/v2/events?locale=ru&live=false&kinds=GENERAL&statuses=…&has-line-outcomes=true&sport-ids=<id>&page-size=<≤500>&scheduled-from/to=…` — матчи с основной линией (без `page-size` — 400; параметр постраничности не работает, 500 принимается: 306 футбольных за 36 ч, 1,3 МБ); `GET /api/events/{id}?locale=ru` — все рынки (~300, ~1 МБ). Справочник рынков `/api/markets` (1729). Виды спорта: 100 футбол, 101 теннис, 102 баскетбол, 103 хоккей, 104 волейбол. Рынки: 1000 1X2 (исходы 1000/1001/1002), 1003 тотал (1006 меньше, 1007 больше), 1004 фора (1008 Ф1, 1009 Ф2; линия с позиции участника — пары −1.5/+1.5 дают маржу ~5%); хоккей — без «сОТ» основное время (ничья 4.28 против 4.39 у 1xBet); баскетбол — 1060/1076/1104 «с ОТ» (исходы 1147/1148, 1189/1190, 1246/1247); волейбол — 1001 победитель (1003/1004), 1003/1004 тотал и фора **по очкам**, фора по партиям — отдельный 1053. **«1» в П1/Ф1 — хозяин из `homeCompetitorIds`, а не первый в списке `competitors`** (Торпедо — Сочи: список [Сочи, Торпедо НН], хозяин 812 = Торпедо, П1 1.44); страховка `olimpbet_sync.mirrored` — если 1X2 Olimpbet зеркален 1xBet/Winline, стороны переворачиваются. Названия по-русски, но написание отличается от Flashscore («Гранд-Рапидс Гриффинс»/«Гранд-Рэпидс», «Экзаджибаши (жен)»/«Экзачибаси (Ж)», латиница у Flashscore). Правила сайта о автоматическом сборе — не проверялись (решение пользователя подключить).

**Flashscore — конторы по регионам** (проверено 02.12.2026 запросами oce с разными geoIpCode): KZ, BY, UA, UZ, KG, GE, AM — 1xBet.kz, Fonbet.kz, Oinabet; **RU — только Winline.ru** (футбол/хоккей/баскетбол: исход, фора, тотал; у волейбольного матча — пусто). У Winline **все котировки `active: false`** во всех проектах (projectId 2, 46), значения при этом живые (сдвиг от открытия согласуется с 1xBet/Fonbet/Oinabet) — флаг для Winline игнорируется. Другие projectId дают другие наборы (1 — чешские, 3 — bet365/eFortuna.pl, 10 — bet365/1xBet, 16 — французские). **Olimpbet нет ни в одном проверенном регионе.** У Fonbet.kz во Flashscore только исход матча (нет тоталов и фор).

**Flashscore — хоккей** (проверено 01.12.2026: три HAR пользователя — главная `/hockey/`, завершённый матч НХЛ Коламбус — Питтсбург 3:5, предстоящий ЛЧ Фрёлунда — Кёльн; плюс 4 сетевых запроса — страницы КХЛ и НХЛ, коэффициенты двух матчей с овертаймом):
- Страницы `/hockey/<страна>/<турнир>/` устроены как футбольные: КХЛ 108 результатов / 106 предстоящих (шаблон v9k3aY5F), НХЛ 105/115 (G2Op923t). Текущие `parse_event_list`, `parse_lineups`, `parse_missing_players`, `parse_graphql_summary_stats`, `parse_form_positions` разбирают хоккей без изменений. sport_id = 4.
- Счёт в списке: AG/AH — итог, **AT/AU — основное время**, BA/BB, BC/BD, BE/BF — 1–3-й периоды, BG/BH — овертайм. Стадии: 14/15/16 — периоды, 6 — овертайм, 7 — буллиты, 10 — после овертайма, 11 — после буллитов.
- Коэффициенты (oce, 1xBet.kz/Fonbet.kz/Oinabet): HOME_DRAW_AWAY, HOME_AWAY, DOUBLE_CHANCE, ASIAN_HANDICAP, OVER_UNDER, BOTH_TEAMS_TO_SCORE, ODD_OR_EVEN; scope FULL_TIME и FIRST_PERIOD. **Всё FULL_TIME рассчитывается по основному времени (60 мин)**: в матчах с овертаймом (0:0→1:0, 2:2→3:2) ничья 1X2 WON, чёт/нечет совпал с основным временем 2/2 (с итогом 0/2), HOME_AWAY — RETURN. Фора — с позиции участника ставки, как в футболе (108 котировок согласуются с 3:5).
- Составы dlie2 — «4 звена», по 21 игроку; dmpe2 — отсутствующие; dsos2 — броски (в створ/мимо/заблокированные). Статистика по периодам, события, H2H — только в закрытых фидах (x-fsign).

**Flashscore — теннис** (проверено 01.12.2026: три HAR пользователя — `/tennis/`, завершённый «Челленджер» Гийен Меса — Хайта 6:1 3:6 6:7(6:8), предстоящий Ковато — Мена; плюс 2 сетевых запроса — страницы ATP Аделаида и Australian Open):
- sport_id = 2. Турниры — отдельные страницы `/tennis/<категория>/<турнир>/` (категории: atp-singles, wta-singles, challenger-*, itf-*, exhibition-*, парные); встроенные results/fixtures как у футбола (AO — 127 результатов прошлого розыгрыша, Аделаида — 39; fixtures пусты до появления сетки). Уровня турнира (250/500/1000) в заголовке нет: ZAF — «ATP - Одиночный разряд», ZA — «ATP - ОДИНОЧНЫЙ РАЗРЯД: Adelaide (Австралия), хард» (город, страна, покрытие).
- Счёт в списке: AG/AH — сеты, BA/BB, BC/BD, BE/BF (…) — геймы по сетам, DE/DF… — очки тай-брейка сета, AS — победитель (1/2). Стадии: 17–21 — сеты, 47–51 — тай-брейки, 3 — завершён, **8 — «Завершен / отказ»**, 9 — неявка.
- Коэффициенты (oce): HOME_AWAY (победитель), OVER_UNDER — **тотал геймов**, ASIAN_HANDICAP — **фора по геймам** (с позиции участника); только FULL_TIME. У «Челленджеров» котировки только Fonbet.kz и Oinabet, **у 1xBet.kz пусто** (2 матча из 2) — по правилам market-v1 такие матчи не проходят. Для ATP/WTA не проверено (межсезонье до конца декабря).
- dsos2 — брейк-пойнты, очки на 1-й/2-й подаче; dsof — последние матчи игроков со счётом по сетам. H2H, статистика по сетам — закрытые фиды.
- 01.12.2026 в списке дня 367 матчей — только «Челленджеры», ITF, выставочные (межсезонье ATP/WTA).

**Flashscore — баскетбол** (проверено 01.12.2026: три HAR пользователя — `/basketball/`, завершённый Хорватия — Нидерланды, предстоящий Остин — …; плюс сетевые запросы: страница России, коэффициенты матча с овертаймом Франция 130:126, основное время 102:102):
- Страницы `/basketball/<страна>/<турнир>/` как у футбола/хоккея. **Единая лига ВТБ есть**: `/basketball/russia/vtb-united-league/` (у API-Sports её нет).
- Счёт: BA/BB…BG/BH — 1–4-я четверть, BI/BJ — овертайм, AT/AU — основное время. Стадии 22–25 — четверти, 6 — овертайм, 10 — после овертайма.
- Коэффициенты (oce): scope **FULL_TIME — основное время** (в матче с ОТ ничья 1X2 WON), **FULL_TIME_OVER_TIME — с овертаймом** (HOME_AWAY: победитель WON); рынки HOME_AWAY, ASIAN_HANDICAP, OVER_UNDER, ODD_OR_EVEN (с ОТ), HOME_DRAW_AWAY и OVER_UNDER (основное время), плюс FIRST_HALF и FIRST_QUARTER. Тоталы/форы с ОТ в этом матче не различимы (линии ниже обоих счетов) — по названию scope.
- dsos2 — броски с игры, процент, подборы; dlie2 — составы (13 игроков, без схемы); dmpe2 — отсутствующие; dsof — место и форма.

**Flashscore — волейбол** (проверено 01.12.2026: три HAR пользователя — `/volleyball/`, завершённый Проект Варшава — Трефл 3:0, предстоящий Фридрихсхафен — Люнебург; плюс сетевые запросы: страницы континентов, коэффициенты 5 матчей по 5 партий):
- Страницы `/volleyball/<страна>/<турнир>/` как у футбола. Континентальные чемпионаты — в разделах `/volleyball/europe|asia|africa|south-america|north-central-america/`; PlusLiga называется **TAURON Liga** (`/volleyball/poland/tauron-liga/`).
- Счёт: AG/AH — партии, BA/BB…BI/BJ — очки 1–5-й партии. Стадии 17–21, 55, 56 — партии.
- Коэффициенты (oce): HOME_AWAY — победитель; OVER_UNDER FULL_TIME — **тотал очков** (линии 130–180); ASIAN_HANDICAP FULL_TIME **смешивает фору по партиям и по очкам**: линии больше ±2,5 — по очкам (на 3:0 «по партиям» дало бы обратный итог 10/10), линии до ±2,5 — то по партиям, то по очкам (5 матчей по 5 партий: «по партиям» 64/70, расхождения — ±1,5 по ~1,83, рассчитанные по очкам). FIRST_SET — по партии.
- Открыто без x-fsign: только коэффициенты (у завершённого) и dsof (форма, у предстоящего); статистики и составов в открытых запросах нет.

**Open-Meteo** (без ключа): геокодинг с `countryCode`, прогноз почасовой, `wind_speed_unit=ms`, `timezone=UTC`. Фильтр страны из каталога отсекает ошибки поставщика по городам.

**RSS** (проверены 29.11.2026, отвечают 200): BBC Sport (футбол/баскетбол/теннис), ESPN (футбол/НБА/НХЛ), The Guardian (футбол), Sports.ru `topnews`, Чемпионат `rss/news/`, Спорт-Экспресс, РИА Спорт. Не работают: Евроспорт.ру, КХЛ (403), Матч ТВ (404).

**OpenAI** (SDK `openai` 3.60): используется `client.responses.parse(model, instructions, input, text_format=Pydantic, max_output_tokens, store=False, reasoning={"effort": ...})` → `response.output_parsed`. На ключе пользователя доступна `gpt-5-mini` (и более новые, напр. `gpt-5.4-mini`). Модель иногда кладёт несколько значений в один элемент списка — нормализуется (`split_aliases`). При малом `max_output_tokens` ответ обрезается (reasoning тратит часть лимита).

**Теннисные источники** (аудит 29.11.2026):
- Tennis API (`docs.tennis-api.com`): реальные запросы ключом пользователя проверены 29.11.2026; обезличенные ответы сохранены в `backend/tests/fixtures/tennis/`. Новый sync получил 121 upcoming-запись ATP/WTA за 29.11–01.12 двумя запросами (0 сохранено: в окне не было включённых ATP/WTA/Grand Slam категорий), рейтинги вернули по 100 ATP и WTA; остаток после четырёх запросов — 39. По документации FREE — 50 запросов/сутки и 4/с; заголовок остатка в реальных ответах работает.
- Live Tennis API (`docs.livetennisapi.com`) проверен только по документации, **не реальным ключом**: FREE заявляет 100 запросов/сутки и 30/мин; поиск/профиль игрока и турниры доступны, но ранжированный список рейтингов и статистика игрока требуют PRO. Поэтому выбор Tennis API для текущего прототипа обоснован функционально, несмотря на меньший дневной лимит.

## 7. Ключевые решения и принципы (не ломать)

- **market-v1 — не прогноз.** Выбирает исходы, которые рынок (медиана вероятностей без маржи по ≥3 букмекерам) считает наиболее вероятными, в рамках правил заказчика: 1–2 экспресса/день, 2–3 события, общий кэф ≥3.00, один исход на матч, без повторов, линии только x.5, начало ≥8 ч после сборки, коэффициент 1xBet в диапазоне 1.40–2.10. Нет подходящих — экспресса нет. `calculatedProbabilityPct` всегда `null` до проверенной модели.
- **Повторная проверка (за 30 мин):** котировка снята → событие `cancelled`; изменение >15% → `isChanged`; «подтверждён» только при опубликованном составе (есть только для футбола), иначе остаётся «предварительный» с пояснением. Каждая проверка — **новая неизменяемая версия** отчёта.
- **Готовность и факт изменения раздельно** (`status` + `isChanged`); «изменён» не скрывает «ожидает проверки».
- **ИИ только объясняет и извлекает**, не выбирает исходы и не считает вероятности. Вход — пронумерованные факты; ответ по схеме; отклоняется при неизвестных ссылках, новых числах, обещаниях результата. Отклонённое хранится для аудита, не показывается. Одинаковые факты повторно не отправляются (хеш), суточный лимит считает все вызовы. Технические ID фактов вычищаются из текста.
- **Новости/погода/статистика на выбор исхода не влияют** — это прямо сказано в ограничениях экспресса.
- **Синхронизация обновляет только поля поставщика** (`PROVIDER_KEYS` в `services/sync.py`) — иначе затираются прогноз, отчёты, погода, новости.
- **Демо изолировано:** все демо-записи `is_demo`/`isDemo`; при `ENV=prod` не отдаются; при туннеле backend запускается в `prod`; в публичной сборке режим и адрес API задаются сборкой, `/auth/dev` закрыт.
- **Квота API-Sports бережётся:** коэффициенты только для кандидатов (бюджет на вид спорта), сборка не тратит квоту, если места на день заняты; резерв 10 запросов.
- **Теннис в market-v1 — только по котировкам Flashscore** (Tennis API-котировки не выбираются). Итог события тенниса — расчёт Flashscore (решение пользователя: «как у Flashscore»); счёт по сетам — запасной путь для обычного завершения. Подтверждения состава у тенниса нет — событие остаётся «предварительным». У «Челленджеров» нет 1xBet.kz (выключены в каталоге).

## 8. Подводные камни среды

**Сервер (Linux):**
- Порт 8000 занят другим проектом владельца сервера → API SPORTIQ на `127.0.0.1:8010`.
- На сервере действует политика «только через VPN» для ряда портов: кроме ufw, `/usr/local/sbin/riskmap-vpn-firewall.sh` (таймер `riskmap-vpn-firewall.timer`, раз в 5 мин) добавляет DROP в таблицу `raw` для внешнего интерфейса. 01.12.2026 с согласия пользователя из скрипта убраны только 80/443 (копия `*.bak-before-sportiq`); 3000/5000 по-прежнему только VPN. Если HTTPS снова перестанет открываться снаружи — проверить `sudo iptables -t raw -S PREROUTING` и этот скрипт.
- Caddy 2.6 из apt: резервный выпуск через ZeroSSL ломается (`caddy_legacy_user_removed`) → в Caddyfile `cert_issuer acme`.
- Push в GitHub с сервера не настроен (нет `gh`/учётных данных); `git pull` публичного репо работает.
- Догрузка истории коэффициентов запущена отдельным процессом на хосте (`nohup … flashscore-backfill-odds`) — после выкатки он продолжает работать на СТАРОМ коде; при изменениях импорта перезапустить (продолжит с того же места). Не останавливать через `pkill -f <шаблон>` в той же команде, где шаблон встречается, — убивает и свою оболочку (exit 144).
- `pytest.ini` уже содержит `-q`; с дополнительным `-q` итоговая строка не печатается → `pytest -o addopts="" -q`.

**Windows + Git Bash:**

- **`bash` в PowerShell/cmd на Windows — это WSL-лаунчер** (`C:\Windows\System32\bash.exe`), без настроенного WSL падает с «execvpe(/bin/bash) failed». Все npm-скрипты с `.sh` идут через `scripts/run-bash.mjs` (находит Git Bash). Не возвращать `bash scripts/...` в `package.json`.
- Git Bash переписывает `/путь/` в аргументах в Windows-пути → `MSYS_NO_PATHCONV=1` (уже в `deploy-pages.sh`).
- Heredoc с обратными слешами/обратными кавычками в Bash-инструменте ломается (терялись `\` в регулярках, попадали `\x08`). Надёжнее: записать Python/JS-скрипт в файл и запустить, или править через редактор.
- Консоль Windows в cp1251: для кириллицы в выводе Python — `PYTHONIOENCODING=utf-8`.
- Python на Windows без системной базы часовых поясов → нужен пакет `tzdata` (в зависимостях).
- Vite следит за файлами проекта: запись в `backend/sportiq.db` вызывала бесконечную перезагрузку страницы → `backend/`, `docs/`, `scripts/` исключены в `vite.config.ts`.
- После остановки фоновой задачи порт 3000 может оставаться занят дочерним `node` → найти PID через `netstat -ano` и завершить.
- Headless Chrome не рисует ширину <500px (обрезает) — для скриншотов использовать 600px или CDP-скрипт с эмуляцией устройства.
- `sync_runs.params["matchId"].as_string()` — JSON-запросы SQLite работают через SQLAlchemy.
- SQLite возвращает naive datetime — везде приводить к UTC (`_utc()` хелперы).
- `SessionLocal` создан с `autoflush=False`: новые записи не видны последующему `SELECT`, пока явно не вызвать `db.flush()`/`db.commit()`. Это сломало привязку предстоящих парных матчей к новым одиночным матчам в `sync_tennis_upcoming`.
- Vite 8 не даёт запустить второй dev-сервер в том же проекте (`vite:command-lock`) — для проверок собирать `vite build --mode development` в отдельную папку и раздавать статически.
- CORS различает `localhost` и `127.0.0.1` — открывать страницу по тому же имени, что в `CORS_ORIGINS`.
- `vite build --mode development` в Git Bash: нужны `MSYS_NO_PATHCONV=1` (иначе `VITE_BASE=/` превращается в путь Git) и `NODE_ENV=development` (иначе `import.meta.env.DEV` = false и `/auth/dev` вырезается).
- `Path.write_text` из heredoc в Bash-инструменте превращает `"\\n"` в настоящий перевод строки — строки с `\n` править через Edit.
- В `backend/.env` пользователь может переопределять значения по умолчанию (пример: `AI_DAILY_CALL_LIMIT=40`).
- **Тесты читали реальные ключи из `backend/.env`** (pydantic `env_file`): до 30.11.2026 вечера `OPENAI_API_KEY` не обнулялся, и тесты сборки сделали ~5–6 настоящих платных запросов. Теперь conftest обнуляет OPENAI/SERPAPI/TENNIS/API_SPORTS ключи — новые внешние ключи добавлять туда же.
- `vite build --outDir /c/...` при `MSYS_NO_PATHCONV=1` пишет в `C:\c\...` (путь не переводится) — передавать `C:/...`.
- Headless Chrome в среде агента (Windows, 30.11.2026) не открыл порт отладки — визуальную проверку делать на машине пользователя или через API.
- Часы Windows могут отставать (служба w32time выключена) — допуск `auth_date` 5 минут (`security.CLOCK_SKEW_SEC`).
- Unigram/WebView2 кеширует страницу Mini App: бот ставит кнопку меню с `?v=<запуск>` (`WEBAPP_VERSION` из `tunnel.sh`).

## 9. Открытые вопросы к заказчику

1. Платный тариф API-Sports (хотя бы футбол): таблицы, форма за сезон, календарь, статистика игроков. Смета ТЗ — ~37 000 тг/мес на спорт; актуальную цену проверить.
2. Olimpbet/Winline отсутствуют у поставщика — подходит ли 1xBet? Иначе — партнёрский фид или ручной ввод.
3. Единая лига ВТБ в первой версии? Для тенниса выбран и подключён Tennis API; бесплатный лимит 50 запросов/сутки всё ещё нужно оценить в дни насыщенного расписания. Для ВТБ нужен крупный поставщик по договору.
4. Методика: market-v1 = «фавориты рынка по правилам заказчика», проходимость не доказана (вопрос 4 раздела 15 ТЗ).
5. VPS + домен (≈3–5 тыс. тг/мес по ТЗ) для круглосуточной работы.
6. YouTube (нужен ключ Google Cloud), денежные объёмы (Betfair Exchange API — доступность в Казахстане не проверена).

## 10. Следующие шаги (приоритет)

000. Пользователю: проверить вход в браузере; сменить пароль sudo на сервере (он был передан в чат).

00a. Хоккей: после перезапуска api/worker на сервере проверить первые циклы (`sync_runs` sport=hockey), карточки `fs-hockey-*`, расчёт экспрессов с хоккеем после овертайма. Затем HAR баскетбола и волейбола — в `research/sports-har/<вид>/` (НЕ в `research/flashscore/`: оттуда импорт берёт файлы как футбол; подпапки других видов спорта теперь пропускаются).

00. Flashscore: сохранять HAR новых матчей/турниров в `research/flashscore/` — worker импортирует их сам. Покрытие — только АПЛ; другие турниры подтвердятся при импорте их страниц. Выяснить у Livesport условия лицензии для автоматического доступа.

0. Google Sports: пользователю — сменить ключ SerpApi (утёк в вывод 29.11) и перезапустить `npm run tunnel`, чтобы worker и backend загрузили новый код; проверить хоккейные матчи (gm) и НХЛ/НБА на реальном запросе; вручную подтвердить 14 команд КХЛ через `serp-review`/`serp-link`.

1. В день с ATP/WTA/Grand Slam проверить сохранение первого реального матча, обогащение профилей/H2H и последующий официальный результат. Следить за остатком `python -m app.cli quota`.
2. VPS заказчика: `git clone`, `backend/.env`, перенести `~/sportiq-data` (БД + media), Caddy с доменом (`deploy/Caddyfile`), `docker compose -f deploy/docker-compose.yml up -d --build`; перед этим остановить контейнеры на текущем сервере (`docker compose ... down`) — один бот!
3. Проверить вживую первую повторную проверку (за 30 мин до матча) и расчёт результатов → история; посмотреть логи worker и `sync_runs`.
4. Оценка market-v1 на прошлых сезонах (бесплатно доступны 2022–2024) — этап 3 ТЗ.
5. YouTube Data API (метаданные видео-прогнозов; субтитры чужих видео недоступны).
6. Расчётная турнирная таблица по накопленным результатам (с пометкой) или платный тариф.
7. Сообщение заказчику по разделу 9 этого файла.
8. Мелочи: заполнение «Престиж/призовые» и «Дерби» в каталоге вручную. (Фильтр по полу и кнопка «Назад» — сделаны 01.12.2026.)

---

## 11. Журнал работ

### 2026-11-29 — Claude Opus 5.5 (Claude Code) — от изучения ТЗ до реальных экспрессов с ИИ

Одна длинная сессия; ниже — по этапам в хронологическом порядке.

**1. Изучение проекта.** Был только frontend из Google AI Studio на демо-данных; backend, БД, бота и источников не было. Сверено с разделом 3 ТЗ — все перечисленные дефекты подтвердились в коде.

**2. Публикация демо в боте** (коммиты `358dd49`, `d46c0fa`, `7676817`). Удалены неиспользуемые зависимости (Gemini, express, motion, recharts, esbuild — ломали `npm install`), base path для Pages, демо-режим зафиксирован в публичной сборке. Actions заблокированы по биллингу → публикация через ветку `gh-pages` (`npm run deploy`). Удалены скриншоты `.aistudio`. Пользователь подключил URL в BotFather (`/setmenubutton`).

**3. Исправления frontend по разделу 3 ТЗ** (`7a91bb5`). Экспрессы за выбранную дату; история по периоду; готовность отдельно от изменения; все события должны входить в выбранные спорт/турниры (прошлые отчёты не скрываются); `validateExpressRules` — ≤2 в день, кэф = произведение, ссылки на матчи, время; ID турниров вместо названий + миграция настроек v4→v5; источник и время коэффициента, предупреждение об устаревании; API-слой (сессия, ошибки, пагинация); настройки с подтверждением сервера и откатом. Тесты 8 → 17.

**4. Каркас backend** (`0b27b52`). FastAPI + SQLite + Alembic, Telegram-авторизация, бот aiogram, полный каталог раздела 4 (157 турниров, неуточнённые выключены с причиной), демо-набор из `mockData.ts` с флагом `isDemo`, очередь уведомлений, Docker-файлы (не собирались). Сквозная проверка frontend↔backend.

**5. API-Sports** (`0f93c0b`). Пользователь создал ключ (бесплатный тариф). Адаптер 4 видов спорта, синхронизация по дате, матрица покрытия. Найдено: `/status` тратит квоту; ВТБ нет. Исправлена бесконечная перезагрузка Vite.

**6. Туннель** (`0fb59a8`, `9a4cacf`). Пользователь выбрал временный туннель вместо VPS. `cloudflared` скачан в `%USERPROFILE%\tools` (SHA-256 сверен). Backend в туннеле — `ENV=prod` (иначе `/auth/dev` был бы открыт и демо смешивалось с реальными). Подтверждено логами: входы из Telegram проходят.

**7. Экспрессы market-v1** (`33f2eed`). Коэффициенты по матчу (по лиге закрыто), снимки, рыночная вероятность, сборщик, повторная проверка, расчёт, worker. **Ошибка с форами** (знак гостевой линии) обнаружена по завышенной вероятности → исправлена, 2 ошибочных экспресса удалены до отправки уведомлений, данные в БД исправлены. Пользователь спросил, «как бот выбирает матчи» — объяснено, что это фавориты рынка, а не прогноз.

**8. ИИ** (`258ad8c`, `952d67a`). Пользователь выбрал OpenAI (не Claude). Объяснения экспрессов по фактам с проверками. 4 объяснения сгенерированы и прошли проверку.

**9. Погода и новости** (`95c5635`). Open-Meteo; 11 RSS-лент; ИИ-псевдонимы команд (RU/EN) и извлечение сведений с проверкой чисел. Найдено ценное: травма Патрика Кейна («Чикаго») для события экспресса. Суточный лимит ИИ теперь учитывает все вызовы.

**10. Статистика матча** (`c5bda81`). Травмы (футбол), очные встречи (4 вида спорта), форма/календарь/отдых из своих данных, движение коэффициентов, честная полнота. **Найдено ограничение:** даты только вчера/сегодня/завтра. **Исправлена серьёзная ошибка:** синхронизация затирала обогащённый payload матча (`merge_payload`).

**Проверки на конец сессии:** `npm run lint` чисто, `npm test` 17/17, `pytest` 82/82; ручные проверки — скриншоты через headless Chrome/CDP, запросы через туннель с подписанной сессией.

**Не сделано / открыто:** см. разделы 2, 9, 10.

**Коммиты:** `358dd49` … `c5bda81` (см. `git log`).

### 2026-11-29 — Codex — аудит незавершённой интеграции теннисного поставщика
**Запрос пользователя:** полностью изучить проект и проверить работу Antigravity по подключению Tennis API / Live Tennis API.
**Сделано:** прочитаны `AGENTS.md` и полное ТЗ; изучены незакоммиченные изменения теннисного провайдера, синхронизации, моделей, миграции, worker, CLI, погоды и тестов; сопоставлены возможности двух поставщиков по официальной документации; состояние и следующие шаги обновлены выше.
**Файлы:** изменён только `AGENTS.md`; код Antigravity не исправлялся. Проверены `backend/app/providers/tennis.py`, `backend/app/services/tennis_sync.py`, связанные изменения и `backend/tests/test_tennis.py`.
**Проверки:** `npm run lint` — успешно; `npm test -- --run` — 17/17; `npm run build` — успешно; Alembic на чистой временной SQLite — все 9 миграций до `c2b9e41d7f03`; рабочая БД также на head. Полный `pytest -q`: 87 passed, 1 failed (`test_sync_upcoming_results_and_doubles_activity`, нет `upcomingDoublesA`).
**Находки и решения:** причина падения — `autoflush=False` и SELECT до flush новых матчей. `TENNIS_API_DAILY_LIMIT` не используется; вызовы рейтингов/профилей/H2H не фиксируют остаток квоты устойчиво между tick/restart. Для наружного теннисного матча страна ошибочно записывается как город и может дать неверную погоду. Коэффициенты Tennis API сохраняются, но в market-v1 и повторную проверку не интегрированы. Выбор Tennis API функционально разумнее Live Tennis API FREE: у последнего список рейтингов и статистика требуют PRO.
**Не сделано / открыто:** исправление кода, повторный реальный sync/worker и проверка расхода квоты; интеграцию нельзя считать готовой или коммитить в текущем состоянии.
**Коммиты:** нет.

### 2026-11-29 — Codex — исправление и проверка Tennis API
**Запрос пользователя:** продолжить после аудита интеграции Antigravity.
**Сделано:** исправлена привязка парной/микст-нагрузки при `autoflush=False`; страна больше не подставляется вместо города для погоды; добавлен устойчивый дневной лимит и checkpoint остатка после каждого HTTP-вызова, включая профили/H2H/рейтинги; `429` учитывает резерв и `Retry-After`; worker и CLI используют новые настройки. Добавлены регрессионные тесты.
**Файлы:** `backend/app/providers/tennis.py`, `backend/app/services/tennis_sync.py`, `backend/app/worker.py`, `backend/app/cli.py`, `backend/tests/test_tennis.py`, `AGENTS.md`; сохранены остальные файлы интеграции Antigravity.
**Проверки:** `pytest -q` — 89/89; `npm run lint` — успешно; `npm test -- --run` — 17/17; `npm run build` — успешно; `compileall` и `git diff --check` — без ошибок. Реально: upcoming ATP/WTA — HTTP 200, 121 получено, 0 сохранено из-за отсутствия включённых категорий в окне, остаток 41; рейтинги ATP/WTA — HTTP 200, сохранено 200, итоговый остаток 39.
**Находки и решения:** параметр `group` по официальной документации при отсутствии значения возвращает singles+doubles; это подтверждает текущую схему учёта нагрузки без отдельных запросов. Отсутствующий город теперь приводит к честному «Данные недоступны», а не к погоде по стране. Остаток квоты переживает новый процесс через `sync_runs.kind=quota_checkpoint`.
**Не сделано / открыто:** текущий фоновый worker ещё работает со старым загруженным кодом — нужен перезапуск; в текущем календарном окне нет включённых ATP/WTA/Grand Slam матчей для сквозной живой карточки; теннис не включён в market-v1.
**Коммиты:** нет.

### 2026-11-29 — Codex — перезапуск рабочего контура и публикация
**Запрос пользователя:** перезагрузить необходимые сервисы, потому что бот не работает.
**Сделано:** остановлены только старые разрозненные процессы SPORTIQ (старый tunnel/backend/worker/bot и зависший pytest/PDB); через Git Bash запущен единый `scripts/tunnel.sh`. Получен новый Cloudflare Quick Tunnel, frontend пересобран с новым API URL и опубликован в `gh-pages`; backend, worker и бот работают из одного запуска.
**Файлы:** исходный код не менялся; обновлён `AGENTS.md`. Публикация изменила только ветку `gh-pages`.
**Проверки:** локальный `/api/v1/health` — 200 `env=prod`; тот же endpoint через новый туннель — 200; опубликованный JS на GitHub Pages содержит новый tunnel URL; worker log — старт и успешный tennis sync; bot log — polling для рабочего бота без `TelegramConflictError`; deploy повторно прогнал frontend lint, 17/17 тестов и build.
**Находки и решения:** `npm run tunnel` из текущего PowerShell пытался использовать отсутствующий WSL `/bin/bash`; запуск выполнен напрямую через `C:\Program Files\Git\bin\bash.exe scripts/tunnel.sh`. Старые сервисы имели разное время запуска и не составляли единый управляемый контур.
**Не сделано / открыто:** Quick Tunnel временный; после остановки текущей сессии адрес снова изменится и потребуется новый `npm run tunnel`/публикация. Для постоянной работы нужен VPS и домен.
**Коммиты:** `gh-pages` — `9248f38`; main — без нового коммита.

### 2026-11-29 — Codex — исправление ошибки подключения после теннисной интеграции
**Запрос пользователя:** по скриншоту Mini App показывает «Нет подключения к серверу» после перезапуска.
**Сделано:** по журналу HTTP найден фактический ответ 500 у `/api/v1/sources`: теннисная синхронизация записывала внутренний статус `ok`, тогда как публичная схема допускает только `online`, `degraded`, `offline`. Добавлено явное преобразование статусов sync → API, исправлена существующая запись в БД, добавлен регрессионный тест. Контур повторно чисто перезапущен, frontend собран с новым адресом Quick Tunnel и опубликован.
**Файлы:** `backend/app/services/tennis_sync.py`, `backend/tests/test_tennis.py`, `AGENTS.md`; публикация изменила только ветку `gh-pages`.
**Проверки:** целевые backend-тесты — 21/21, полный `pytest` — 89/89, `compileall` и `git diff --check` без ошибок; frontend при публикации — TypeScript без ошибок, 17/17 тестов, production build успешен; опубликованный JS содержит актуальный tunnel URL; локальный и внешний `/api/v1/health` — 200; локальный и внешний защищённый `/api/v1/sources` с реальной подписанной сессией — 200; bot log — polling без `TelegramConflictError`; worker log — успешный старт.
**Находки и решения:** общий health был зелёным, но frontend загружает несколько ресурсов совместно, поэтому один 500 на `/sources` выглядел как полное отсутствие сервера. Для `DataSource.status` нельзя сохранять статусы `SyncRun` напрямую.
**Не сделано / открыто:** Quick Tunnel остаётся временным и требует повторной публикации после каждого перезапуска; для постоянной работы нужен VPS/домен.
**Коммиты:** `gh-pages` — `56197ea`; main — без нового коммита.

### 2026-11-29 — Codex — проверка повторной ошибки входа
**Запрос пользователя:** после переоткрытия Mini App сообщает об истёкшей сессии; требуется ли отдельный запуск бота.
**Сделано:** проверены процессы, время Windows против HTTP Date Telegram, сроки initData/сессии, журнал API и кнопка меню бота. Через Bot API к URL кнопки меню добавлен параметр `?v=20261129-1719` для обновления кеша Telegram.
**Файлы:** `AGENTS.md`; исходный код не менялся.
**Проверки:** один комплект backend/worker/bot; время совпадает с Telegram; срок initData 24 часа, сессии 12 часов; `setChatMenuButton` вернул `ok=true`.
**Находки и решения:** в журнале текущего API нет новых пользовательских запросов авторизации; старая страница/адрес в кеше Telegram — гипотеза, ещё не подтверждённая повторным входом. Отдельный запуск бота не нужен.
**Не сделано / открыто:** требуется повторный вход через обновлённую кнопку меню. Перезапуск бота вернёт URL из `WEBAPP_URL` без параметра версии.
**Коммиты:** нет.

### 2026-11-29 — Codex — сверка реализации с полным ТЗ
**Запрос пользователя:** честно перечислить, что сделано и не сделано по всему ТЗ.
**Сделано:** сверены разделы 1–15 ТЗ с текущей картой проекта и ключевыми маршрутами, сервисами экспрессов, тенниса и интерфейсом; подготовлен отчёт без изменения кода.
**Файлы:** `AGENTS.md` (запись журнала); просмотрены `SPORTIQ_TZ_full.md`, `backend/app/api/v1.py`, `backend/app/services/express.py`, `backend/app/services/lifecycle.py`, `src/components/`.
**Проверки:** статический обзор; тесты и живой вход в Telegram в этом проходе не выполнялись.
**Находки и решения:** расчётная модель и влияние контекстных факторов на отбор отсутствуют; теннисный кеш рейтинга не равен экрану рейтинга; фильтр пола отсутствует в `/matches`; сквозная приёмка и работа пользователя после последней ошибки не подтверждены.
**Не сделано / открыто:** реализация пробелов ТЗ и повторная проверка входа пользователем.
**Коммиты:** нет.

### 2026-11-29 — Codex — аудит бесплатного API-Football
**Запрос пользователя:** проверить актуальные возможности Free и полноту подключения в SPORTIQ.
**Сделано:** сопоставлены официальные страницы тарифов и покрытия API-Football с клиентом `api_sports.py`, worker и сервисами; проверен журнал реальных ответов текущего ключа без расхода квоты.
**Файлы:** `AGENTS.md` (запись журнала); исходный код не изменён.
**Проверки:** официальный сайт указывает Free $0, 100 запросов/сутки, все endpoints с ограничением доступных сезонов; в `sync_runs` есть успешные football fixtures/odds и ответ `errors.plan` на дату вне окна 28–30.11.2026.
**Находки и решения:** подключены fixtures, leagues, odds по матчу, lineups, injuries, H2H и status; standings, подробная статистика, players/coaches, events, predictions и другие заявленные endpoints не интегрированы. Ограничения Free на ключе уже проявлялись для текущего сезона и дат; фактическое наличие данных зависит от лиги и матча.
**Не сделано / открыто:** для полной матрицы доступности каждого endpoint/лиги потребуются дополнительные реальные запросы; тариф не менялся.
**Коммиты:** нет.

### 2026-11-29 — Codex — оценка Google Sports API
**Запрос пользователя:** что даст подключение Google Sports API.
**Сделано:** изучены официальные страницы SerpApi Google Sports и SearchApi Google Sports, условия SerpApi; дано сравнение с потребностями SPORTIQ.
**Файлы:** `AGENTS.md` (запись журнала); код не менялся.
**Проверки:** документация и публичные примеры, без ключа и реального API-запроса.
**Находки и решения:** Google Sports API у найденных поставщиков — сторонний доступ к спортивным блокам поиска Google, а не официальный фид Google; возможны календарь, результаты и таблицы, но полнота составов и детальной статистики не доказана; идентификаторы отличаются от API-Sports.
**Не сделано / открыто:** нужен точный сервис/ссылка пользователя и тест покрытия нужных лиг перед интеграцией.
**Коммиты:** нет.

### 2026-11-29 — Claude Opus 5.5 (Claude Code) — интеграция SerpApi Google Sports
**Запрос пользователя:** подключить SerpApi Google Sports API (бесплатно 250/мес) для таблиц, матчей, статистики, резервного поиска фактов; строгий контроль квоты, кеш, сопоставление kgmid, CLI, тесты; первая проверка — Ла Лига, не больше 5 запросов.
**Сделано:** `providers/serpapi.py`, `providers/wikidata.py`, `services/google_sports_sync.py`, `services/google_search.py`; модели и миграция `2a07f8e42cf3` (+ `data_sources.is_demo`, демо-источники скрыты при `ENV=prod`); интеграция в `match_context.py` (таблица вместо жёсткого «недоступно», лидеры, форма/календарь из матчей Google без дубликатов, конкретная причина отсутствия); цикл в `worker.py` (≤2 запроса за цикл); CLI `serp-check/discover/standings/sync/coverage/review/link`; ограничение «подтверждено» для сниппетов поиска в `ai/news.py`; frontend — таблица с эмблемами/Н/мячами/группами, блок «Лидеры турнира», пометка «Google Sports» в последних матчах; README, `.env.example`, `docs/coverage-google.md`.
**Файлы:** новые — `backend/app/providers/serpapi.py`, `backend/app/providers/wikidata.py`, `backend/app/services/google_sports_sync.py`, `backend/app/services/google_search.py`, `backend/migrations/versions/2a07f8e42cf3_serpapi_google_sports.py`, `backend/tests/test_google_sports.py`, `backend/tests/fixtures/serpapi/*`, `docs/coverage-google.md`; изменены — `config.py`, `models/__init__.py`, `services/match_context.py`, `worker.py`, `cli.py`, `api/v1.py`, `services/seed.py`, `ai/news.py`, `.env.example`, `src/types/analytics.ts`, `src/components/MatchDetailPage.tsx`, `README.md`.
**Проверки:** pytest 105/105 (15 новых + тест маскировки ключа); `npm run lint`, `npm test` 17/17, `npm run build` — ок; скриншот вкладки «Статистика» (Валенсия — Осасуна) — таблица и лидеры отображаются.
**Расход SerpApi:** 6 платных запросов (Ла Лига sn/gm/st/pl, КХЛ sn, поиск по волейболу); остаток по Account API — 244 из 250.
**Находки и решения:** порядок команд в футболе «хозяева первыми» подтверждён; у КХЛ нет места/названий групп; вкладка игроков для футбольной лиги пуста; волейбол — пустая таблица. Найдены и исправлены ошибки сопоставления (общий город «Barcelona»; перезапись сильной связи слабой) — есть тесты. Ключ SerpApi однажды попал в вывод через INFO-лог httpx — добавлен фильтр и тест.
**Не сделано / открыто:** работающие у пользователя backend/worker со старым кодом — нужен перезапуск `npm run tunnel`; 14 команд КХЛ и 2 Ла Лиги ждут ручного подтверждения; хоккейные/баскетбольные матчи (gm), НХЛ/НБА, теннис через поиск — не проверены (дневной лимит).
**Коммиты:** `d878447`.

### 2026-11-29 — Claude Haiku 5.5 (Claude Code) — npm run tunnel из PowerShell
**Запрос пользователя:** `npm run tunnel` в PowerShell падает: «WSL ... execvpe(/bin/bash) failed».
**Сделано:** причина — `package.json` вызывал `bash` из PATH, а в Windows он часто указывает на WSL-лаунчер. Добавлен `scripts/run-bash.mjs`: находит Git Bash (через `where git`, стандартные пути или переменную `GIT_BASH`), пробрасывает сигналы и код выхода. `npm run tunnel` и `npm run deploy` переведены на него.
**Файлы:** `scripts/run-bash.mjs` (новый), `package.json` (scripts), `AGENTS.md`.
**Проверки:** из PowerShell `npm run tunnel` доходит до `scripts/tunnel.sh` через Git Bash (`MSYSTEM=MINGW64`) и останавливается на проверке cloudflared (путь подставлен несуществующим). Полный запуск туннеля, worker и бота не выполнялся: он публикует сборку на GitHub Pages и стартует бота, который конфликтует с ботом, уже запущенным у пользователя.
**Не сделано / открыто:** пользователю запустить `npm run tunnel` заново, закрыв другие экземпляры бота; проверить остановку по Ctrl+C (cleanup с PID процессов в Git Bash не проверен end-to-end).
**Коммиты:** см. `git log` (коммит с `run-bash.mjs`).


### 2026-11-29 — Claude Opus 5.5 (Claude Code) — «нет таблиц, будто не подключилось»
**Запрос пользователя:** в Mini App почти нет турнирных таблиц и статистики.
**Сделано:** диагностика без изменения кода и без расхода квоты. Через туннель: 200 матчей за 29.11–01.12, таблица есть у 8 (Ла Лига 4, КХЛ 3, АПЛ 1); форма у 11, H2H у 7, погода у 41; 2 экспресса на 29.11. Worker работает (в `sync_runs` есть serp/enrich/weather/tennis циклы; в worker.log пишется только старт — циклы логируются в БД).
**Находки и решения:** SerpApi подключён и работает, но дневной лимит `SERPAPI_DAILY_LIMIT=7` исчерпан 29.11 (6 запросов на проверку + 1 автоматический — таблица АПЛ `/m/02_tc`). Месяц: 7/250 (Account API: 243). При TTL таблиц 48 ч и 7 запросах/сутки одновременно поддерживается ~10–14 лиг; волейбол и теннис Google Sports не поддерживает; у API-Sports Free таблиц текущего сезона нет. Форма накапливается с 28.11 (API-Sports отдаёт только вчера/сегодня/завтра).
**Не сделано / открыто:** решение пользователя — поднять дневной лимит (месячный бюджет ~213 запросов до 29.12 ≈ 7/день), либо платный тариф API-Sports для полноты.
**Коммиты:** нет.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — дневной лимит SerpApi 20 и перезапуск
**Запрос пользователя:** поднять дневной лимит до 20 и перезапустить.
**Сделано:** в `backend/.env` `SERPAPI_DAILY_LIMIT=20` (у пользователя теперь переопределено, по умолчанию 7). Контур к этому моменту был полностью остановлен (нет backend/worker/бота/cloudflared) — запущен `npm run tunnel` заново, frontend пересобран на новый адрес туннеля и опубликован в `gh-pages`.
**Проверки:** внешний `/api/v1/health` — 200; бот — polling без конфликта; worker стартовал; `serp-check`: сегодня 7/20, месяц 14/250, Account API 236.
**Находки и решения:** worker тратит ≤2 запроса SerpApi за цикл раз в 60 мин, поэтому 20/сутки реально выбираются за ~6–7 ч. Месячный бюджет при 20/день кончается примерно за 10 дней — после наполнения основных лиг вернуть 7–10.
**Не сделано / открыто:** контур запущен из фоновой задачи сессии Claude Code — при закрытии сессии остановится; для постоянной работы пользователю запускать `npm run tunnel` в своём окне или VPS.
**Коммиты:** нет.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — расширенная интеграция футбольных данных Flashscore
**Запрос пользователя:** изучить HAR Flashscore (лига.har, матч.har), сделать нормализаторы всех категорий, импорт без сети, архив (сезоны, команды, игроки, матчи, статистика, составы, события, H2H, коэффициенты), сопоставление с API-Sports/Google/каталогом, CLI, worker, ИИ-факты, экспорт, frontend-карточку; проверить на матче Арсенал — Манчестер Сити.
**Сделано:** пакет `backend/app/providers/flashscore/`, сервисы `flashscore_sync`, `entity_matching`, `football_metrics`, `football_export`; модели `models/football.py` + миграция `69e94715fba5` (только новые таблицы); шаг worker `flashscore` (импорт новых HAR из папки, без сети); CLI `flashscore-inspect/import/coverage/review/link/export`; эндпоинт `GET /api/v1/matches/{id}/football`; карточка: таблица Flashscore, форма/H2H (строго до начала матча), состав, отсутствующие, источник; ИИ — факты `.table/.stats/.players/.lineup/.load/.fbLimits` с источником и датой (PROMPT_VERSION express-v4); frontend `FootballDetails.tsx` — сравнительные полосы с переключением «весь матч / 1-й / 2-й тайм», расстановка на поле, события, статистика игроков, показатели перед матчем, начальный→последний коэффициент. Google-таблицы теперь читаются только с source=google_sports.
**Файлы:** новые — `backend/app/providers/flashscore/*`, `backend/app/services/{flashscore_sync,entity_matching,football_metrics,football_export}.py`, `backend/app/models/football.py`, `backend/migrations/versions/69e94715fba5_football_archive_flashscore.py`, `backend/tests/test_flashscore.py`, `src/components/FootballDetails.tsx`, `docs/coverage-flashscore.md`; изменены — `models/__init__.py`, `config.py`, `worker.py`, `cli.py`, `api/v1.py`, `ai/explainer.py`, `services/match_context.py`, `services/google_sports_sync.py`, `tests/test_providers.py`, `src/types/analytics.ts`, `src/services/api.ts`, `src/components/MatchDetailPage.tsx`, `.gitignore`, `README.md`, `backend/.env.example`.
**Проверки:** pytest 120/120 (15 новых на синтетических фрагментах — оригинальные HAR в git не попадают); `npm run lint`, `npm test` 17/17, `npm run build` — ок; импорт на копии БД и в рабочую БД (резервная копия `backend/sportiq-before-flashscore.db`); повторный импорт — 0 обработано, 22 «без изменений»; скриншоты карточки (статистика по таймам, расстановка, события, игроки, коэффициенты) — корректны.
**Результат импорта:** 357 матчей (248 завершённых), 49 команд, 44 игрока, 115 сезонов, 104 строки командной статистики (122 исходных, 35 показателей × 3 периода, дубли «Главное» убраны), 4189 записей игроков (104 типа + рейтинг), 21 событие, 206 котировок, 1 снимок таблицы, 10 матчей связаны с API-Sports (АПЛ 28.11–01.12), турнир АПЛ подтверждён (`dYlOSQOD`).
**Находки и решения:** см. раздел 6 (Flashscore): перепутанные подписи замен, LMC только дата (была ошибка — исправлена), счёт с пенальти в H2H, знак форы с позиции участника. Тест API-Sports считал все футбольные ProviderMatchLink — уточнён фильтр по поставщику.
**Не сделано / открыто:** сетевой доступ (нет разрешения), турниры кроме АПЛ (нет HAR), домашняя/выездная таблица (нет в HAR), исторические сезоны с матчами (в HAR только список сезонов), координаты стадионов и расстояния, рост/нога/дата рождения игроков в профилях (нет в HAR), Parquet требует `pip install pyarrow`. 30.11 контур перезапущен (`npm run tunnel`, новый адрес туннеля, gh-pages `9e328e2`): health 200, бот в polling без конфликта, worker повторно прочитал оба HAR — 0 новых ответов.
**Коммиты:** `64503a2`, `8b29700` (журнал).


### 2026-11-30 — Claude Opus 5.5 (Claude Code) — запрос «Flashscore — единственный автоматический источник футбола»
**Запрос пользователя:** отключить API-Sports и SerpApi для футбола и сделать Flashscore единственным автоматически обновляемым источником (по условию самого запроса — только при наличии разрешённого доступа).
**Сделано:** проверка доступа. Публичного API, портала разработчика или опубликованных условий лицензии Flashscore/Livesport не найдено; условия Flashscore запрещают встраивание, агрегацию, скрапинг и воссоздание содержимого без явного согласия. Livesport связан с B2B-поставщиком Enetpulse (с 2015 г.; актуальность не проверена).
**Решение:** блокирующее ограничение. Автоматический сетевой клиент Flashscore не реализован, действующие источники не отключались (как и требует запрос). Код не менялся.
**Не сделано / открыто:** письменная лицензия Livesport/Enetpulse → после неё клиент в `providers/flashscore/client.py` (парсеры готовы); либо лицензированный поставщик с полной статистикой; либо подробная статистика API-Sports Free по матчу (проверено 30.11: статистика по таймам 17 показателей, события, 40 игроков, составы — 4 запроса на матч).
**Коммиты:** нет.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — техническая проверка сетевого доступа к Flashscore
**Запрос пользователя:** ограниченная проверка обычными HTTP-запросами (httpx, без cookies/токенов/обхода защиты), отдельно от юридических условий.
**Сделано:** зонд `fs_probe.py` (в scratchpad, не в репозитории), честный User-Agent, пауза 2 с; по ошибке запущен дважды (~30 запросов всего). Ответы — только в scratchpad, в БД ничего не записано, код проекта не менялся.
**Результат (30.11.2026):**
- Страницы турниров `www.flashscorekz.com/football/...` — HTTP 200, во встроенных фидах сезон целиком: АПЛ 105 результатов/109 предстоящих (шаблон dYlOSQOD), Ла Лига 107/111 (QVmLl54o), Бундеслига 99/117 (W6BOzpK2), Серия А 107/112 (COuk57Ci), Лига 1 107/116 (KIShoMk3; первый запрос — обрыв соединения, повтор — 200), ЛЧ 104/54 (xGrwqq16). Парсеры SPORTIQ разбирают без изменений.
- Текстовые фиды `46.flashscore.ninja/46/x/feed/*` без заголовка `x-fsign` — **HTTP 401**. Это таблицы, статистика матча по таймам, события (df_sui), H2H, комментарии. Заголовок не отправлялся (механизм контроля доступа).
- GraphQL `46.ds.lsapp.eu/pq_graphql` без специальных заголовков — HTTP 200: сезоны Ла Лиги (текущий 2026/2027 + 95 архивных), составы (Реал Сосьедад — Севилья 4-2-3-1/4-2-3-1; Боруссия Д — Байер 3-1-4-2/4-2-3-1), статистика игроков (4784 и 4160 записей, по 104 типа).
- Коэффициенты `global.ds.lsapp.eu/odds/pq_graphql` — HTTP 400 (вероятно, не хватает параметра geoIpSubdivisionCode; не перебиралось).
**Юридически:** техническая доступность ≠ разрешение; условия Flashscore запрещают агрегацию/скрапинг без согласия (см. запись выше).
**Коммиты:** нет.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — Flashscore как единственный источник футбола (сетевой режим)
**Запрос пользователя:** отключить API-Sports и SerpApi для футбола; сетевой адаптер для проверенных категорий; собственный расчёт таблиц и показателей; история 5 сезонов; включение постоянного сбора — только при наличии прав.
**Сделано:** настройки источников по видам спорта (`config.py`: `football_provider`, `api_sports_enabled_for`, `serpapi_enabled_for`, `flashscore_network_allowed`); API-Sports не создаёт клиента для футбола (worker, CLI), SerpApi пропускает футбол (синхронизация, поиск, карточки). Сетевой клиент `providers/flashscore/client.py` (без x-fsign/cookies, пауза, лимиты цикла/суток, стоп при 401/403/429/CAPTCHA) и сервис `flashscore_network.py` (поиск турниров по страницам стран: русское название + латинский адрес ↔ название API-Sports; страницы сезона; lph; подробности — dsos2/dlie2/dmpe2/epmsse/epmsd; история по страницам прошлых сезонов с прогрессом в seasons.availability; создание/обновление карточек без дублей). Расчётная таблица (`football_metrics.compute_table`) с проверкой полноты туров — неполная не показывается. Сводная статистика dsos2 сохраняется как статистика матча («Сводка поставщика»). Состав, полученный раньше чем за 75 мин до начала, помечается «unconfirmed». Frontend: блок «Ограничения данных». CLI: `flashscore-sync`, `flashscore-status`, `flashscore-unblock`. Worker: шаг `flashscore_network`.
**Проверки:** pytest 127/127 (7 новых сетевых на MockTransport; тесты Google Sports переведены в режим отката); `npm run lint`, `npm test` 17/17, `npm run build` — ок. Разовая проверка сети на **копии** БД (scratchpad `fs_net.db`), 117 запросов за два цикла, отказов 0: найдены и подтверждены АПЛ, Ла Лига, Бундеслига, Серия А, Лига 1, ЛЧ; матчей в копии 2001 (по 6 лигам 1899, в т. ч. по ~105–115 из сезона 2025/26), команд 149, игроков 874, записей статистики игроков 88 345, составов 46; карточек создано 65 без дублей; расчётная таблица полной вышла только у Бундеслиги (у остальных на странице нет ранних туров).
**Находки и решения:** у прошлых и текущего сезона страница отдаёт только последние ~110 результатов → история и таблицы неполные, пока сбор не накопит сезон; ЛЧ сначала совпала с Молодёжной ЛЧ — правило уточнено (точное название + окончание названия API-Sports). Рабочая БД сетевыми данными не заполнялась.
**Не сделано / открыто:** право на автоматизированное использование (без него футбол не обновляется); таблица поставщика, статистика по таймам, события, H2H поставщика, коэффициенты — закрыты; футбольные экспрессы не формируются; контур пользователя работает со старым кодом — нужен перезапуск `npm run tunnel`.
**Коммиты:** `33782c2`.


### 2026-11-30 — Claude Opus 5.5 (Claude Code) — доступ из обычного браузера без Telegram
**Запрос пользователя:** открыть https://rishcon.github.io/miniapp_bot/ в браузере без Telegram; на выбор «вход по паролю» или «совсем без входа» пользователь выбрал **без входа** (осознанно, вопреки «закрытому» приложению из ТЗ).
**Сделано:** настройка `PUBLIC_ACCESS` (по умолчанию false); `POST /api/v1/auth/public` выдаёт сессию от имени первого `ALLOWED_TELEGRAM_IDS` только при `PUBLIC_ACCESS=true` (иначе 404), с ограничением частоты; frontend вне Telegram пробует этот вход, при 404 — прежнее «Откройте приложение через Telegram-бота». В `backend/.env` пользователя выставлено `PUBLIC_ACCESS=true`.
**Последствия:** любой, у кого есть ссылка, видит все данные и может менять настройки владельца. Выключить — `PUBLIC_ACCESS=false` и перезапуск `npm run tunnel`.
**Проверки:** pytest 128/128 (новый тест: по умолчанию 404, при включении — 200 и доступ к API), `npm run lint`, `npm test` 17/17.
**Коммиты:** см. `git log` (коммит «Add opt-in public browser access»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — диагностика «данные Flashscore не видны»
**Запрос пользователя:** проверить всю цепочку от БД до frontend.
**Результат:** FastAPI и worker используют одну базу `D:\sportiq\backend\sportiq.db` (DATABASE_URL=sqlite:///./sportiq.db, оба запускаются из backend/). 2001 матч / 149 команд / 874 игрока / 88 345 записей — **только в тестовой копии** (scratchpad `fs_net.db`), куда шла разовая сетевая проверка. В рабочей БД — данные двух HAR: 357 матчей, 44 игрока, 4189 записей, 10 матчей АПЛ связаны с карточками. Worker работает без ошибок; API-Sports синхронизирует только хоккей/баскетбол/волейбол (футбол выключен); сетевой цикл Flashscore не запускается — нет права (`flashscore_network_allowed=False`), источник offline. Это основная причина. Туннель, CORS, опубликованная сборка — в порядке. На тестовой базе цепочка БД → FastAPI → frontend проверена скриншотами (Фрайбург — РБ Лейпциг: сводка xG, расстановка, игроки, показатели, ограничения; Ла Лига, Серия А, Лига 1, АПЛ — составы, форма).
**Исправлено:** `footballDetails.available` выставлялся для любого связанного матча, даже без подробных данных (9 карточек АПЛ) — теперь только при наличии статистики, состава, игроков или событий.
**Проверки:** pytest 128/128.
**Коммиты:** нет.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — Flashscore: коэффициенты, вероятные составы, места, бомбардиры, эмблемы; полная загрузка
**Запрос пользователя:** включил сетевой сбор (FLASHSCORE_NETWORK_ENABLED + FLASHSCORE_USAGE_PERMISSION в своём .env); загрузить все футбольные данные; подключить 4 открытых запроса из HAR «предстоящий матч»; русские названия и эмблемы (скачивать и хранить локально).
**Сделано:** полная загрузка 900 запросов (рабочая БД): 4816 матчей, 584 команды, 7517 игроков, 432 состава, статистика игроков по 216 матчам, 172 новые карточки, 26 турниров каталога найдены (Португалия и ЧЕ — нет в меню страны, нужна ручная привязка `flashscore-link --type competition_page`). Новые запросы: `oce` (коэффициенты; нужен параметр geoIpSubdivisionCode — 400 был из-за его отсутствия), `dplie` (вероятные составы, статус predicted), `dsof` (официальное место команд + последние 5 матчей со счётом по таймам), `dtsce` (бомбардиры, средние голы). Карточки: русские названия команд из Flashscore, эмблемы — скачиваются в `backend/media/logos/` и раздаются backend по `/media/` (frontend добавляет адрес API). Хеш документа включает ref матча.
**Найдена и исправлена ошибка:** BC/BD в списках матчей — счёт **второго** тайма, а не первого (сверено с dsof на 10 матчах). Парсер исправлен; сохранённые данные — `flashscore-fix-halves` (2518 исправлено, 26 с доп. временем очищено; резервная копия `backend/sportiq-before-halves-fix.db`).
**Проверки:** pytest 130/130 (тесты изолированы от локального .env через conftest), `npm run lint`, `npm test` 17/17, build — ок.
**Не сделано / открыто:** новый код подхватится после перезапуска `npm run tunnel`; прошлые сезоны догружаются worker'ом (40 запросов/час); полная таблица лиги, статистика по таймам, события, H2H поставщика — закрыты (x-fsign).
**Коммиты:** см. `git log` («Flashscore: odds, predicted lineups, positions, top scorers, local logos»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — проверка после перезапуска
**Сделано:** ручные циклы (60 и 80 запросов) на новом коде; проверено через туннель: русские названия, эмблемы (`/media/logos/…` отдаются через туннель), вероятные составы, официальные места, бомбардиры, коэффициенты 1xBet/Fonbet/Oinabet у предстоящих матчей (Факел — Спартак, Лечче — Аталанта, Бешикташ — Галатасарай, Гёзтепе — Трабзонспор).
**Найдено и исправлено:** (1) эмблемы скачивались после закрытия HTTP-клиента в `run_cycle` (RuntimeError) — перенесено внутрь; (2) очередь подробностей начиналась с завершённых матчей за 60 дней — предстоящие не успевали; теперь сначала ближайшие предстоящие; (3) пустой ответ dlie2 до объявления заявки сохранялся как состав «unknown» и перекрывал вероятный — теперь не сохраняется; 24 пустые записи удалены.
**Проверки:** pytest 130/130.
**Не сделано / открыто:** worker и backend пользователя работают с кодом до этих исправлений — нужен ещё один перезапуск `npm run tunnel`.
**Коммиты:** см. `git log` («Fix logo download, detail priority and empty lineups»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — «у половины нет эмблем и данных»
**Причины:** (1) эмблемы — лимит 60 за цикл; (2) предматчевые данные брались только на 2 дня вперёд — у матчей позже было пусто; (3) 16 старых карточек API-Sports не связались с Flashscore из-за написания (Bayern München / bayern-munich, PSG, Sheffield Wed) — часть матчей дублировалась; (4) Португалия и Евро не найдены автоматически (в каталоге «Примейра» / «Чемпионат Европы», на сайте «Чемпионат Португалии» / «Евро»).
**Исправлено:** правила названий — сокращения слов и аббревиатуры (`entity_matching.names_compatible`); `merge_api_cards` — связь старой карточки по турниру, времени ±15 мин и хотя бы одной команде при единственном кандидате, удаление дубля Flashscore (если нет ссылок экспрессов; 8 связано, 8 дублей удалено); коэффициенты/места/бомбардиры — на 7 дней вперёд (обновление раз в 12 ч), составы — на 2 дня; ручная привязка `/football/portugal/liga-portugal/` и `/football/europe/euro/` (status manual; `set_link` теперь всегда принимает manual). Ловушка: `flashscore-link --external /football/...` в Git Bash — нужен `MSYS_NO_PATHCONV=1`.
**Коммиты:** см. `git log` («Link API cards by unique team match, week-ahead prematch data»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — итог дня, остановка контура, перенос на другой компьютер
**Сделано:** цикл 400 запросов (подробности 115 матчей, 9 новых карточек, 156 эмблем; всего эмблем 336). Контур (`npm run tunnel`: backend, cloudflared, worker, бот) **остановлен** в 18:36 по просьбе пользователя — продолжает дома из клона GitHub.
**Состояние рабочей БД (`backend/sportiq.db`):** ~4800 футбольных матчей Flashscore, ~590 команд, ~7500 игроков, составы/статистика игроков по сотням матчей, 26 турниров каталога найдены (+ Португалия и Евро вручную).
**Для продолжения на другом компьютере (в git НЕ входят):** `backend/.env` (секреты; включены FLASHSCORE_NETWORK_ENABLED, FLASHSCORE_USAGE_PERMISSION, PUBLIC_ACCESS=true), `backend/sportiq.db`, `backend/media/` (эмблемы), `research/flashscore/` (HAR). Без БД загрузка начнётся с нуля. Далее: `cd backend && py -3.12 -m venv .venv && .venv/Scripts/pip install -r requirements.lock` (см. README), `alembic upgrade head`, `npm install`, `cloudflared` в `%USERPROFILE%\tools`, затем `npm run tunnel`.
**Коммиты:** см. `git log` («AGENTS.md: end-of-day state»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — подготовка второго компьютера
**Запрос пользователя:** изучить проект, подготовить файлы, подключиться к GitHub, дать команду запуска.
**Сделано:** клон на втором компьютере (`Desktop\Projects\miniapp_bot`) приведён в рабочее состояние: заполненный `.env` лежал в корне — перенесён в `backend/.env` (все ключи заданы, значения не читались); HAR распакованы во вложенную `research/research/flashscore` — перенесены в `research/flashscore` (путь `FLASHSCORE_HAR_DIR`); создан `backend/.venv` (Python 3.12, `requirements.lock` + dev); `npm install`; `cloudflared` 2026.11.2 скачан в `%USERPROFILE%\tools` (SHA-256 сверен с релизом); перенесённая БД (~530 МБ) уже на head `69e94715fba5`, резервная копия `backend/sportiq-before-home-setup.db`.
**Находка:** в коммите `91f5897` в публичный репозиторий попал `research.rar` — архив HAR с заголовками `Cookie` браузера и `x-fsign`. Файл убран из индекса (локально остаётся), `*.rar/*.zip/*.7z` добавлены в `.gitignore`. В истории git архив остаётся — удаление из истории требует force-push (решение пользователя). Переносить HAR между компьютерами — не через git.
**Проверки:** pytest 130/130; `npm run lint`, `npm test` 17/17, `npm run build` — ок; доступ к GitHub (Git Credential Manager, `rishcon`) — `ls-remote` ок. `npm run tunnel` не запускался (публикует gh-pages и стартует бота — конфликт, если на первом компьютере бот ещё работает).
**Не сделано / открыто:** каталог `.aistudio/` исчез из рабочего дерева во время сессии (не по командам агента) — удаление не закоммичено.
**Коммиты:** см. `git log` («Stop tracking HAR archive; second-machine setup notes»).

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — вход в Unigram и полный аудит по ТЗ
**Запрос пользователя:** Mini App не открывался («Нет подключения», затем «Сессия истекла»); затем полный аудит по ТЗ.
**Сделано:** (1) часы второго компьютера отставали от Telegram на ~76 с (служба w32time остановлена), а сервер допускал 60 с → `auth_date в будущем`, 401; допуск поднят до 300 с (`security.CLOCK_SKEW_SEC`), тест; `b060ac5`. (2) Unigram (WebView2) держал закешированную страницу со старым адресом туннеля (Pages: `max-age=600`, но клиент держал дольше) → бот ставит кнопку меню с `?v=<время запуска>` (`WEBAPP_VERSION` из `tunnel.sh`), `342f01b`. Телефон и Unigram — вход подтверждён по журналу. (3) Аудит ТЗ разделы 1–15 по коду и рабочей БД.
**Находки аудита (живые, 30.11):** футбольные экспрессы невозможны — market-v1 берёт котировки только из `odds_snapshots` (API-Sports), а футбол API-Sports выключен; котировки Flashscore лежат в `odds_open_latest` и в сборку не идут. Повторная проверка подтверждает состав только через `client.lineups` API-Sports (`lifecycle.py`) → футбольные события теперь никогда не станут «подтверждён», хотя составы Flashscore собираются. Для хоккея/баскетбола/волейбола состава нет у источника — всегда «предварительный» (по замыслу). Сборка только на текущую дату Алматы в 07:00/12:00 и только при включённом компьютере; на 01.12 экспрессов ещё нет (норма). 4 записи `flashscore_net_cycle` зависли в `running` (процесс убит) — косметика. Реальная история: экспрессы 2 успешных / 2 неуспешных, события 7/3 (29–30.11). Уведомления: о сборке и повторной проверке есть, о появлении состава — нет. Фильтра по полу на «Матчах» нет. Резервного копирования БД нет. `PUBLIC_ACCESS=true` противоречит закрытому доступу из ТЗ.
**Проверки:** pytest 131/131; ручной вход через туннель подписанным initData — 200, `/sources` `/matches` `/settings` — 200.
**Коммиты:** `b060ac5`, `342f01b`.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — футбол в экспрессах, игровой день, обновления по расписанию, кнопка «Обновить»
**Запрос пользователя:** коэффициенты Flashscore для футбола и экспрессов; «Матчи» — только вчера/сегодня/завтра с ежедневным сдвигом; умные обновления (состав к началу); кнопка «Обновить» в карточке матча.
**Сделано (по шагам, отдельные коммиты):** (1) `services/flashscore_odds.py` — перевод 1X2/азиатской форы/тоталов в `odds_snapshots`, присутствие котировок по последнему ответу (`details.oddsLast`), защита от ответа без сторон; `latest_quotes`/`best_candidate`/`odds_history` учитывают источник и «1xBet.kz»; подготовка к сборке запрашивает коэффициенты Flashscore; повторная проверка футбола через Flashscore; «Основное время» в карточке. (2) Игровой день 06:00–06:00 (`gameday.py`, CLI `regroup-dates`, пересчёт при старте worker; 186 матчей пересчитано). (3) Лестница `LADDER` и `run_prematch_cycle` (worker, раз в 5 мин). (4) `match_refresh.py` + маршрут refresh; frontend: вкладки дня на «Матчах», кнопка «Обновить» и автоподгрузка в карточке, `getCurrentGameDay`. (5) `daily_odds_step` для хоккея/баскетбола/волейбола.
**Проверки:** pytest 142/142; frontend lint, 18/18, build. Перевод рынков — 8718 котировок с итогом Flashscore, 0 расхождений. Перенос в рабочую БД: 40 442 снимка, 246 матчей. Пробная сборка на копии БД (5.12): 2 футбольных экспресса по 3 события, 1xBet.kz, 3 букмекера. API-проверка временного dev-backend: окно матчей и refresh отвечают. Скриншоты не сделаны (headless Chrome не запустился).
**Находки и решения:** 62 из ~180 футбольных матчей начинаются 00:00–02:00 по Алматы и не попадали ни в одну сборку → игровой день. Половинные рынки сохраняются, но в экспресс не идут (расчёт таймов не согласован). После доп. времени/пенальти счёт основного времени неизвестен → расчёт события остаётся «ожидается».
**Не сделано / открыто:** живой счёт и события по ходу матча (фиды x-fsign закрыты); перезапуск `npm run tunnel`, чтобы worker/backend/frontend получили новый код; при сборке сборщик агента оставил пустую копию сборки в `C:\c\Temp\...` (удалить вручную).
**Коммиты:** `1369d39`, `7a98506`, `8c75798`, `1dcae3f`, `e1b7d3a`.

### 2026-11-30 — Claude Opus 5.5 (Claude Code) — ИИ-проверка кандидатов экспресса (поиск в интернете)
**Запрос пользователя:** учитывать не только коэффициенты: ИИ ищет в интернете травмы, дисквалификации и т. п., плюс погода; срок до готовности — 14 дней, VPS позже.
**Сделано:** рынок предлагает кандидатов; перед сборкой каждое событие лучших комбинаций проверяется (≤ 8 вызовов ИИ на сборку, кеш 6 ч). Снятое событие заменяется следующим кандидатом. В отчёте: этап «Проверка новостей, составов, отдыха и погоды», у каждого события — факты со ссылками, снятые события с причинами. `calls_today` учитывает проверки. Настройки `AI_PRECHECK_*`.
**Проверки:** pytest 147/147 (поддельный клиент OpenAI), frontend 18/18, lint, build. Реальная сборка на копии БД (01.12): 6 проверок, 6 вызовов, ~122 тыс. входных токенов; все ссылки фактов — среди открытых страниц. По её итогам правила уточнены: давно известные травмы (уже в коэффициентах) не снимают событие — свежесть по `first_reported`; «под вопросом» ≤ medium; потеря у соперника уравновешивает.
**Находки и решения:** тесты использовали настоящий ключ OpenAI из `.env` (~5–6 платных запросов) — исправлено в conftest. ИИ путает дату ежедневной сводки травм с датой травмы → поле `first_reported`.
**Не сделано / открыто:** правила проверки не проверены на истории (нет архива новостей) — пороги экспертные; суточный лимит ИИ пользователя (40) может не хватить: 2 сборки × до 8 проверок + объяснения + новости — рекомендуется 80; перезапуск `npm run tunnel` для нового кода; VPS.
**Коммиты:** см. `git log` («AI precheck of express candidates»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — постоянная работа на сервере (systemd + Caddy + sslip.io)
**Запрос пользователя:** развернуть SPORTIQ на сервере для круглосуточной работы (временно, до VPS заказчика): backend, worker, бот как сервисы, HTTPS без домена, бэкапы, синхронизация времени, скрипт обновления.
**Сделано:** Ubuntu 24.04, 12 ядер, 78 ГБ RAM; перенесены `.env`, `sportiq.db` (508 МБ), `media/` (336 эмблем). Копия `backend/sportiq-before-server.db`; venv Python 3.12 + `requirements.lock`; миграция `69e94715fba5 → b7e2c4d1f9a0`. В `.env` изменён только `ENV` (dev→prod); `CORS_ORIGINS` и `WEBAPP_URL` уже были верны. systemd-юниты `sportiq-api` (8010: порт 8000 занят другим проектом), `sportiq-worker`, `sportiq-bot`, `sportiq-backup.timer`; Caddy из apt с Let's Encrypt на имя `<IP>.sslip.io`. ufw: правила DENY 80/443 заменены на ALLOW (с согласия пользователя), из `riskmap-vpn-firewall.sh` убраны raw-DROP только для 80/443 (копия скрипта сохранена). Время — systemd-timesyncd, уже синхронизировано. Скрипты `server-update.sh`, `server-backup.sh`.
**Файлы:** `scripts/server-update.sh`, `scripts/server-backup.sh`, `deploy/systemd/*.service|*.timer`, `deploy/Caddyfile`, `AGENTS.md`.
**Проверки:** pytest 148/148; `/api/v1/health` по HTTPS — 200 `env=prod`, в том числе с внешнего адреса; `/sources`, `/matches`, `/settings` без сессии — 401; эмблема `/media/logos/…png` — 200 image/png; CORS для `https://rishcon.github.io` — есть; HTTP→HTTPS 308; порт 8010 снаружи недоступен; три сервиса active; бот — `Start polling` без `TelegramConflictError`; worker — 161 запись `sync_runs` ok за 30 мин, ошибок в журналах нет; бэкап создан, `integrity_check` ok, схема на head.
**Находки и решения:** первая выдача сертификата падала по таймауту — помимо ufw порты резал raw-DROP из VPN-скрипта на таймере (см. раздел 8). ZeroSSL в Caddy 2.6 не работает → `cert_issuer acme`.
**Дополнение (тот же день):** на сервер поставлен Node 22 (`~/.local/node22`); пользователь опубликовал frontend с сервера (`gh-pages` `c966c3b`, `api.json` указывает на адрес сервера) и запушил main. Push из встроенного терминала VS Code работает через его git-авторизацию (`gh auth login` не удался). Первый вход из Telegram через сервер — `POST /api/v1/auth/telegram` 200.
**Перезагрузка (12:17, с согласия):** все сервисы, Caddy, HTTPS, бот (polling без конфликта), worker, 27 контейнеров поднялись сами; `riskmap-db-1` перед этим переведён на `restart unless-stopped`; raw-DROP 80/443 не вернулся. Ядро 6.8.0-151.
**Не сделано / открыто:** проверка в обычном браузере.
**Коммиты:** см. `git log` («Server deployment: systemd units, Caddy, backup and update scripts»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — изучение хоккея Flashscore
**Запрос пользователя:** загрузил HAR хоккея — изучить, чтобы хоккей работал как футбол.
**Сделано:** HAR оказались в `research/flashscore/hockey/` (папка автоимпорта футбола, rglob) — перенесены в `research/sports-har/hockey/` до ближайшего цикла импорта (проверено: в source_documents ничего не попало). Разобраны форматы; сделаны 4 сетевых запроса (страницы КХЛ/НХЛ, коэффициенты двух матчей с овертаймом). Факты — раздел 6.
**Находки и решения:** рынки FULL_TIME — основное время; это совпадает с текущим расчётом хоккея (`regular_time`, сумма трёх периодов). Сетевой сбор и карточки привязаны к футболу (`/football/`, `sport == "football"`, `fs-football-*`) — нужна обобщённая версия по видам спорта.
**Не сделано / открыто:** реализация; защита импорта HAR от нефутбольных подпапок.
**Коммиты:** см. `git log`.

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — хоккей из Flashscore
**Запрос пользователя:** «начинай с хоккея» — хоккей как футбол.
**Сделано:** сетевой сбор Flashscore обобщён по видам спорта (`SPORT_PREFIX`, `network_sports`, `flashscore_for`); поиск турниров на `/hockey/`; разбор счёта хоккея (периоды, овертайм, основное время; таймы не заполняются); карточки `fs-hockey-*` и обновление привязанных `as-hockey-*`; набор запросов хоккея без dplie/dtsce/epms; сводка бросков; коэффициенты FULL_TIME → `regular_time`, FIRST_PERIOD только для показа; повторная проверка, «Обновить», коэффициенты перед сборкой — через Flashscore; экран подробностей для хоккея без поля и xG; защита импорта HAR от подпапок других видов спорта.
**Файлы:** `backend/app/{config,worker}.py`, `api/v1.py`, `providers/flashscore/{matches,models}.py`, `providers/api_sports_odds.py`, `services/{flashscore_network,flashscore_sync,flashscore_odds,lifecycle,match_context,match_refresh}.py`, `tests/test_flashscore_hockey.py`, `src/components/{FootballDetails,MatchDetailPage}.tsx`.
**Проверки:** pytest 153/153 (5 новых), frontend lint, 18/18, build. Копия рабочей БД (scratchpad): цикл 70 запросов — 5/5 турниров найдены, 97 новых карточек, 87 старых привязаны, дублей 0, у 13 матчей 1384 котировки; пробная сборка (без ИИ) — 2 экспресса с хоккеем.
**Находки и решения:** сводка dsos2 сохранялась по белому списку футбольных показателей — добавлены броски. В тестовом цикле котировки хоккея ещё от API-Sports (Flashscore не успел за лимит цикла) — в рабочем режиме заменятся.
**Не сделано / открыто:** перезапуск `sportiq-api` и `sportiq-worker` (нужен sudo — у пользователя), публикация frontend, push. Статистика по периодам, события, H2H поставщика — закрытые фиды. Расчётная таблица для хоккея не делается (очки за ОТ иные) — таблица КХЛ из Google Sports.
**Коммиты:** `5d80b9d`, AGENTS.md.

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — перевод сервера на Docker
**Запрос пользователя:** «сделай докер», чтобы не перезапускать вручную через sudo.
**Сделано:** Dockerfile (слой зависимостей отдельно, uid 1000, миграции при старте, без seed-catalog при каждом запуске), `deploy/docker-compose.yml` (api/worker/bot, данные `~/sportiq-data`, `research` только чтение, healthcheck, ротация логов, порт 127.0.0.1:8010), бот понимает `WEBAPP_VERSION=auto`, `.dockerignore` (без БД, .env, media, HAR), `scripts/server-update.sh` на Docker (без sudo), `server-backup.sh` — новый путь БД. Переключение: systemd `sportiq-api/worker/bot` остановлены и disabled (sudo, пароль дал пользователь), копия БД, БД и media перенесены в `~/sportiq-data`, `up -d`.
**Проверки:** образ проверен на копии БД (health 200, 401 без сессии, владелец файлов uid 1000); после переключения — 3 контейнера up (api healthy), HTTPS health 200, эмблема 200, бот «Start polling» без конфликта, worker пишет в `sync_runs`, ошибок в логах нет, restart unless-stopped, docker enabled; pytest 154/154.
**Находки и решения:** подстановка команды `date` прямо в compose блокируется проверкой безопасности оболочки агента — версия кнопки меню через `WEBAPP_VERSION=auto` в коде бота.
**Не сделано / открыто:** пользователю — сменить пароль sudo (передавался в чат повторно); push коммитов (с сервера нет прав на запись). Перезагрузка сервера в режиме Docker не проверялась.
**Коммиты:** см. `git log` («Run SPORTIQ in Docker on the server»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — Mini App с сервера (без GitHub Pages)
**Запрос пользователя:** публиковать frontend без ручных команд (вариант «отдавать с сервера»).
**Сделано:** двухэтапный `backend/Dockerfile` (Node 22: lint, тесты, build → Python: backend + `/app/frontend`), контекст сборки — корень репозитория, корневой `.dockerignore`; FastAPI монтирует фронтенд с `/` (после `/api` и `/media`), `index.html`/`api.json` — `no-cache`; frontend в production без `VITE_API_BASE_URL` обращается к своему же адресу; `WEBAPP_URL` в `backend/.env` → адрес сервера (копия `.env.bak-before-server-frontend`, права 600, в git не входит).
**Проверки:** образ: 18/18 тестов frontend при сборке; на копии БД — `/` 200 text/html no-cache, ассеты 200, `/api/v1/matches` 401; после переключения по HTTPS — то же, бот «Кнопка меню: https://<адрес сервера>/?v=…», polling без конфликта; pytest 154/154.
**Не сделано / открыто:** вход из Telegram через новый адрес — проверить пользователю; push.
**Коммиты:** см. `git log` («Serve Mini App from the server container»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — изучение тенниса Flashscore
**Запрос пользователя:** загрузил HAR тенниса — изучить.
**Сделано:** разобраны форматы (раздел 6), 2 сетевых запроса (страницы ATP-турниров). Код не менялся.
**Находки и решения:** каталог тенниса — категории (ATP 250/500/1000, WTA, Большой шлем), а у Flashscore — отдельные турниры без уровня; категорию уже даёт Tennis API. Рынки тенниса — победитель, тотал и фора по геймам; в market-v1 теннис не реализован (нужны период «геймы матча», расчёт по сетам, правило отказа). У «Челленджеров» нет 1xBet.kz.
**Не сделано / открыто:** решение пользователя по схеме (Tennis API + Flashscore для коэффициентов/статистики) и правилу отказа; живая проверка ATP/WTA — с конца декабря.
**Коммиты:** см. `git log`.

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — теннис: Tennis API + Flashscore
**Запрос пользователя:** схема «Tennis API + Flashscore», отказ — «как у Flashscore», названия — на русском.
**Сделано:** `services/flashscore_tennis.py` (поиск страницы турнира: список ATP на `/tennis/` — 104 ссылки, WTA — неполный → угадывание адреса из города/названия, проверено: `/tennis/wta-singles/adelaide/` 47, `/rome/` 131 матч; связь по обоим игрокам; повтор неудачи не чаще 12 ч; русские имена/турнир/фото; итог и сеты от Flashscore при завершении); теннисные рынки в `flashscore_odds` (HOME_AWAY→win/match, OVER_UNDER и ASIAN_HANDICAP→match_games, переворот сторон при swapped, `provider_result`); период `match_games` в расчёте и подписях; расчёт тенниса по итогу Flashscore; повторная проверка тенниса — коэффициент, без состава; после матча коэффициенты дозапрашиваются до появления итогов (до 2 суток, раз в час); `FLASHSCORE_SPORTS` по умолчанию football,hockey,tennis; Tennis API не затирает русские имена.
**Проверки:** pytest 158/158 (4 новых теннисных: связка с обратным порядком, русские имена, котировки по геймам, отказ → расчёт Flashscore, защита имён); реальные страницы ATP/WTA — 4 запроса.
**Не сделано / открыто:** живая связка с матчами Tennis API — с конца декабря (сейчас матчей нет); экран подробностей (статистика подачи) для тенниса не включён — порядок игроков может быть обратным; парный разряд не связывается.
**Коммиты:** см. `git log` («Tennis: link Tennis API matches to Flashscore»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — баскетбол из Flashscore
**Запрос пользователя:** загрузил HAR баскетбола — изучить и подключить как футбол.
**Сделано:** форматы (раздел 6); баскетбол добавлен в сетевой сбор по схеме хоккея (`LEAGUE_SPORTS`, `/basketball/`, четверти/овертайм/основное время, набор запросов без dplie/dtsce/epms); рынки `BASKETBALL_MARKETS` (FULL_TIME_OVER_TIME → `match`, FULL_TIME → `regular_time`, половины и четверти — только показ); расчёт `regular_time` баскетбола по четвертям; сводка — броски с игры, процент, подборы; экран подробностей для баскетбола без поля и xG; `FLASHSCORE_SPORTS` по умолчанию football,hockey,tennis,basketball; флаг отката `BASKETBALL_API_SPORTS_ENABLED`.
**Проверки:** pytest 160/160 (2 новых: ВТБ — страница, четверти, ОТ, рынки, расчёт); frontend lint + 18/18. Проверено на копии рабочей БД (90 запросов): 24 из 28 турниров найдены автоматически, ВТБ — 6 матчей, 114 новых карточек, старые карточки API-Sports связаны, дублей 0; женский Евробаскет автоматически совпал с «Чемпионатом малых государств» — исправлено ручными привязками `MANUAL_PAGES` (AmeriCup в разделе «Мир», WNBL, TKBL).
**Не сделано / открыто:** очки по четвертям в статистике, события, H2H поставщика — закрытые фиды; расчётная таблица для баскетбола не делается.
**Коммиты:** см. `git log` («Basketball from Flashscore»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — волейбол из Flashscore; устойчивость сбора
**Запрос пользователя:** загрузил HAR волейбола — изучить и подключить.
**Сделано:** волейбол в сетевом сборе (`/volleyball/`, партии, набор запросов odds+form), рынки `_volleyball` в `flashscore_odds` (малые линии форы отброшены после проверки на 5 матчах), ручные привязки 12 турниров, флаг отката. Попутно: сбой сети на одном турнире/матче больше не обрывает цикл (`_soft`, один повтор запроса в клиенте), SQLite ждёт блокировку 30 с (`database is locked` при одновременной работе CLI и worker). Баскетбол на рабочем сервере: 28 турниров, 136 карточек, дублей 0.
**Проверки:** pytest 164/164; пробный цикл волейбола на копии БД.
**Не сделано / открыто:** волейбольная статистика и составы — закрыты; малые линии форы по партиям — не используются.
**Коммиты:** см. `git log` («Volleyball from Flashscore»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — коэффициенты в карточке; переадресация со старой страницы
**Запрос пользователя:** в матчах не видно коэффициентов Flashscore (пример — Ньюкасл — Манчестер Юнайтед).
**Сделано:** вкладка «Коэффициенты» — таблица всех текущих котировок (`odds_table`, `GET /matches/{id}/odds` → `table`; рынки × периоды × букмекеры, основные линии + «Все линии»); даты в движении коэффициента; цикл Flashscore снова доходит до коэффициентов (подробности до и после страниц, страницы турниров раз в час только при матчах рядом, иначе раз в 12 ч; лимит цикла 40 → 150 — 103 страницы турниров исчерпывали лимит); переадресация GitHub Pages на сервер (коммит в `gh-pages`, push — пользователь).
**Находки:** пользователь открывал старую страницу GitHub Pages (кнопка из старого сообщения бота) — в журнале API были CORS-запросы OPTIONS.
**Проверки:** pytest 167/167, frontend 18/18; у ближайших матчей коэффициенты Flashscore: футбол 24/24, хоккей 27/29, баскетбол 10/13, волейбол 29/64 (растёт с каждым циклом).
**Коммиты:** см. `git log`; `gh-pages` — «Redirect old GitHub Pages Mini App to the server».

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — история, цветные итоги, этап 1 ТЗ (составы, сбои, пол, «Назад»)
**Запрос пользователя:** почему вчерашние экспрессы не в «Истории»; на «Сегодня» показывать итог цветом (жёлтый/зелёный/красный); затем пункт 1 плана по ТЗ.
**Сделано:** «История» — сервер отдаёт 29.11, 30.11, 01.12 (вероятно, был старый экран из кеша); «Сегодня» — `result` у событий и экспресса (`api/v1._with_results`: из истории расчёта; начавшийся матч без результата — «идёт»), `ResultBadge`; ожидание в «Истории» — жёлтым. Найдено и исправлено: цикл Flashscore тратил весь лимит на подробности и не обновлял страницы турниров (статусы/счета не менялись) → новый порядок; страница турнира не содержит живого счёта → «идёт» по времени начала. Этап 1: уведомление о составе, оповещение о сбоях источников, фильтр по полу (API + экран), подпись «Назад»; часовой цикл Flashscore вынесен в поток.
**Файлы:** `backend/app/api/v1.py`, `services/{lifecycle,monitoring,flashscore_network}.py`, `worker.py`, `config.py`, `.env.example`, `src/components/{ui/ExpressCard,ui/SportPrimitives,MatchesPage,ExpressDetailPage}.tsx`, `src/types/analytics.ts`, `src/utils/analyticsLogic.ts`, тесты `test_express_results.py`, `test_notifications_monitoring.py`, `test_flashscore_hockey.py`, `analyticsLogic.test.ts`.
**Проверки:** pytest 174/174, frontend 19/19, lint; на сервере — экспрессы 30.11 (красный/зелёный), 01.12 («идёт»/«ожидает»), проверка источников без тревог, worker без ошибок. Повторная проверка «Лада — Трактор» 19:30 прошла через API-Sports (1,55 → 1,52).
**Не сделано / открыто:** падение самого worker оповещением не ловится (нужен внешний наблюдатель); живой счёт по ходу матча недоступен (закрытые фиды).
**Коммиты:** см. `git log` («Today: colored result…», «Flashscore cycle priority…», «TZ stage 1: …»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — редизайн в стиле iOS
**Запрос пользователя:** интерфейс лучше, минимализм, плавность и анимации в стиле iPhone; из новых возможностей выбраны сводка дня, поиск, статистика в «Истории».
**Сделано:** навигация «вглубь» поверх списка со свайпом назад; крупные заголовки; сегмент-контролы; новые «Сегодня» (сводка дня, упрощённая карточка экспресса с цветным итогом), «Матчи» (поиск, таблетки, компактные строки, фильтры-чипы), «История» (статистика), «Настройки» (заголовок); нижние панели; скелетоны; нажатия; reduced motion. В рамках ТЗ (раздел 8): плоско, без рамок/теней/градиентов (кроме перелива скелетона), один синий акцент.
**Файлы:** `src/App.tsx`, `src/index.css`, `src/components/{TodayPage,MatchesPage,HistoryPage,HistoryStats,SettingsPage,MatchDetailPage,ExpressDetailPage}.tsx`, `src/components/ui/{PushPage,LargeTitle,Segmented,BottomSheet,ExpressCard,MatchRow,SportPrimitives}.tsx`, `src/utils/analyticsLogic.ts` (`searchMatches`).
**Проверки:** frontend lint, 19/19; снимки демо-сборки 390 px (светлая/тёмная): Сегодня, Матчи, поиск, фильтры, История (обе вкладки), прокрутка с компактной полосой, переход в матч и назад (прокрутка списка сохранена); сервер отдаёт новую сборку.
**Не сделано / открыто:** экраны деталей матча/экспресса внутри — прежний вид (только убрана двойная анимация); проверка жестов на реальном iPhone — у пользователя.
**Коммиты:** `dce950f`.

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — строгий минимализм
**Запрос пользователя:** ещё минималистичнее, карточки матчей структурнее, настройки тоже, без лишних цветов и «ИИ-слопа».
**Сделано:** цвет только у точек итога (жёлтая — ждёт/идёт, зелёная — прошло, красная — нет) и у интерактивного (синий); готовность, статусы, источники — серым текстом; коэффициенты — цветом текста. Карточка матча: навигация iOS, чистая шапка, серые вкладки, «Обзор» — исход, одна строка метаданных, обоснование в 3 строки с «Ещё», отчёты сегментом, вторичное (место, вероятность, ограничения, история) — в раскрывающихся строках; факторы без данных — одной строкой. Детали экспресса — крупный заголовок, та же строка события, что на «Сегодня» (`LegRow`), разделы свёрнуты. Настройки: статус источников точкой. Источник и время коэффициента на «Сегодня» оставлены серой строкой (ТЗ, раздел 8).
**Проверки:** frontend lint, 19/19; снимки 390 px светлая/тёмная (Сегодня, детали экспресса, карточка матча — Обзор/Аналитика, Источники данных).
**Коммиты:** см. `git log` («Strict minimal UI…»).

### 2026-12-01 — Claude Opus 5.5 (Claude Code) — бэктест market-v1 на истории
**Запрос пользователя:** «как работает экспресс, кажется мало данных» → согласился на проверку методики на истории.
**Сделано:** догрузка исторических коэффициентов (`flashscore_network.backfill_history_odds`, CLI `flashscore-backfill-odds`); бэктест (`services/backtest.py`, CLI `flashscore-backtest`); генератор HTML-отчёта для заказчика — пока в scratchpad сессии (`report/gen.py`), не в репозитории. Исправлена сортировка naive/aware дат в `football_metrics.compute_table`.
**Проверки:** pytest 176/176 (2 новых: сборка и расчёт экспрессов из сохранённых котировок, план догрузки). Пробные запросы — 8 матчей (по 2 на вид спорта, старый и свежий): у всех котировок есть итог.
**Находки и решения:** у недавних матчей коэффициенты запрашивались только до начала → итога ставок нет (для расчёта футбола не нужен — считается по счёту, но для бэктеста нужен); догрузка берёт и такие матчи. Пробный прогон на 142 матчах: 7 экспрессов, 1 из 4 рассчитанных прошёл — выборка мала, выводов нет.
**Не сделано / открыто:** 01.12 запущена догрузка с 01.10 (3000 запросов, фон, процесс на хосте с `DATABASE_URL` на `~/sportiq-data/sportiq.db`); остаток октября и ~130 матчей конца ноября — следующим запуском (после сброса суточного лимита в 00:00 UTC); затем `flashscore-backtest --since 2026-10-01 --out …`, отчёт заказчику.
**Коммиты:** `65300a7`.

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — отчёт по бэктесту market-v1
**Запрос пользователя:** «сделай отчёт по бэктесту».
**Сделано:** догрузка 01.12 завершена (2400 запросов, 1200 матчей, ошибок 0); 02.12 запущена вторая порция (3000 запросов, фон). Бэктест на 1344 матчах (18.11–01.12; футбол 407, волейбол 364, баскетбол 344, хоккей 229) и вариант с минимумом 2 букмекера; отчёт для заказчика опубликован как artifact (приватный). Генератор — `scripts/backtest-report.py` (JSON бэктеста + `docs/backtest/notes-*.json` с выводами → HTML).
**Результат (последние коэффициенты):** 28 экспрессов, рассчитано 24, прошло 6 (25%, 95% интервал 12–45%), рынок ожидал 30%; итог на ставку −23% (на начальных −39%); события в экспрессах 58,7% при ожидаемых 62%; лучшие исходы 303 матчей — 53% при 57%. Рынок откалиброван, отбор фаворитов преимущества не даёт.
**Находки и решения:** во Flashscore у Fonbet.kz только исход матча (нет тоталов и фор, и у предстоящих, и у сыгранных), Oinabet — частично → при `EXPRESS_MIN_BOOKMAKERS=3` market-v1 выбирает **только «победу»** (и в живой сборке). С 2 букмекерами добавляются тоталы, итог почти тот же (25%, −24%).
**Не сделано / открыто:** обновить отчёт после догрузки октября (`flashscore-backtest --since 2026-10-01 --out F.json`, затем `python3 scripts/backtest-report.py F.json docs/backtest/notes-….json out.html`, выводы переписать по новым цифрам); решение заказчика о минимуме букмекеров; этап 3 — своя модель.
**Коммиты:** см. `git log` («Backtest report generator»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «Сегодня» и «История»: меньше текста, крупнее
**Запрос пользователя:** много текста, мелкие буквы, «Историю» и «Сегодня» неудобно смотреть; минимализм без «ИИ-слопа».
**Сделано:** экспресс — отдельная карточка (`CARD` в `ui/ExpressCard.tsx`, серый блок со скруглением); событие — две строки (команды + кэф 16–17 px; исход + время/счёт 15 px), цветная точка итога слева; статус экспресса одной строкой без повторов; источник коэффициентов — одна строка внизу карточки (ТЗ); турнир/флаги/эмблемы убраны со «Сегодня» (турнир — на экране экспресса, `LegRow detailed`). Сводка дня — только ненулевые счётчики + карточка ближайшего матча. «История» — группы по дням («1 декабря, вторник»), экспресс — одна строка (точка, название, кэф; команды и итог серым), события — команды/счёт, исход/кэф; пояснительный текст статистики убран, шрифты 15–16 px.
**Проверки:** `npm run lint`, `npm test` 19/19; снимки демо-сборки 390 px (светлая/тёмная); выкачено `server-update.sh --no-pull`, health 200.
**Коммиты:** `5aa6f00`.

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — учёт пользы ИИ-проверки новостей
**Запрос пользователя:** учитываются ли новости ИИ рынком; сделать учёт, помогает ли проверка, и вывести в отчёт.
**Сделано:** `services/precheck_audit.py` + CLI `precheck-audit`; раздел в отчёте бэктеста (artifact обновлён, версия 2).
**Проверки:** pytest 179/179 (3 новых). Живые данные: 9 проверок с 01.12, снятий 0; «только за» — 4 рассчитано, 3 прошли (рынок 62%); сдвиг кэфа до начала около 0.
**Находки и решения:** время `pick_checks.created_at` на несколько секунд раньше снимков коэффициентов той же сборки → допуск 15 мин. Проверок ~5 в день — для выводов нужно 3–4 недели.
**Не сделано / открыто:** перестроить отчёт через 3–4 недели; при пользе — использовать факты «за» при отборе, а не только снятие.
**Коммиты:** см. `git log` («Precheck audit»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — Winline и выбор лучшего кэфа
**Запрос пользователя:** бот должен сравнивать кэфы трёх контор и брать самый высокий; заказчик настаивает на 1xBet, Winline, Olimpbet. Решение: сейчас 1xBet + Winline, Olimpbet — когда появится источник.
**Сделано:** поиск источников (раздел 6: конторы по регионам Flashscore); объединение ответов KZ+RU в клиенте; лучший кэф среди `ODDS_BOOKMAKERS` в `best_candidate`; повторная проверка на лучшую из предпочтительных контор; `oddsCompare` в событии, контора у каждого события на «Сегодня», сравнение на экране экспресса; текст обоснования «Лучший коэффициент — X (Y …)»; флаг active у Winline игнорируется.
**Проверки:** pytest 185/185 (6 новых в `tests/test_winline.py`); живой матч Ливерпуль — Сандерленд: в базе 4 конторы, кандидат — фора −1.5, 1xBet 1.92 / Winline 1.85, 3 конторы в оценке.
**Находки и решения:** Olimpbet — нет во Flashscore; агрегаторы (ODDSCORP, Surebet) дают «Olimp» (39olimp.com) — не факт, что это Olimpbet.kz; нужен ответ заказчика и, вероятно, HAR olimpbet.kz.
**Не сделано / открыто:** Olimpbet; бэктест с Winline (история Winline не догружалась).
**Коммиты:** `cd10bed`, «Winline: ignore always-false active flag».

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — Olimpbet
**Запрос пользователя:** HAR olimpbet.kz — подключить Olimpbet третьей конторой (лучший кэф среди 1xBet, Winline, Olimpbet).
**Сделано:** разбор API (раздел 6), клиент и перевод рынков 4 видов спорта, привязка матчей (два прохода), коэффициенты вместе с Flashscore для ближайших 36 ч, объединение котировок нескольких поставщиков в `latest_quotes`, шаг worker `olimpbet_link_cycle` (раз в час), настройки `OLIMPBET_*`, `ODDS_BOOKMAKERS` с Olimpbet.
**Проверки:** pytest 191/191 (6 новых в `tests/test_olimpbet.py`, MockTransport; в conftest `OLIMPBET_ENABLED=false`). Живьём: привязка 119 матчей; Ливерпуль — Сандерленд: 35 котировок Olimpbet, кандидат «меньше 3.5» — 1xBet 1.63 / Winline 1.54 / Olimpbet 1.53.
**Находки и решения:** у Olimpbet нет постраничности — page-size 500; ответ матча ~1 МБ → только ближайшие 36 ч; кубков нет в каталоге — их матчи без пары (норма).
**Не сделано / открыто:** теннис Olimpbet (101) не переводится; Olimpbet не показан в «Источниках данных» и мониторинге сбоев; бэктест с Olimpbet/Winline невозможен (нет истории их котировок).
**Коммиты:** см. `git log` («Olimpbet as a supplementary odds provider», «second matching pass», «transliteration»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — только три конторы и их значки
**Запрос пользователя:** убрать Fonbet и Oinabet совсем; рядом с 1xBet, Winline, Olimpbet показывать их собственные значки.
**Сделано:** настройка `ODDS_ALLOWED_BOOKMAKERS` и фильтр в `latest_quotes`/`latest_odds`; значки (квадратные иконки с сайтов контор) в `public/bookmakers/`, `BookmakerIcon` у коэффициента события, в сравнении на экране экспресса, в таблице коэффициентов, в строке источника и в блоке «начальный → последний».
**Проверки:** pytest 192/192 (новый — отсечение контор), frontend lint, 19/19; снимки 390 px светлая/тёмная (с временной подменой демо-названий контор, файл восстановлен).
**Находки и решения:** winline.ru с сервера не открывается (SSL обрыв) — иконка взята с winline.kz. Волейбол теперь не проходит правило «3 конторы» (у Winline нет волейбольной линии).
**Коммиты:** см. `git log` («Only 1xBet, Winline, Olimpbet; bookmaker icons»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — в карточке только 1xBet; волейбол с двумя конторами
**Запрос пользователя:** в карточке матча только 1xBet; для волейбола разрешить 1xBet и Olimpbet.
**Причина:** коэффициенты большинства матчей последний раз запрашивались до подключения Winline (а Fonbet/Oinabet теперь скрыты), Olimpbet запрашивался только по ходу обновлений и на 36 ч вперёд.
**Сделано:** окно Olimpbet 48 ч; разовое обновление коэффициентов 146 матчей на 48 ч (Flashscore KZ+RU и Olimpbet); `EXPRESS_MIN_BOOKMAKERS_BY_SPORT` (по умолчанию `volleyball:2`, `Settings.min_bookmakers_for`); Olimpbet в блоке «начальный → последний» (`flashscore_sync._supplement_odds`).
**Проверки:** pytest 193/193 (новый — волейбол с 2 конторами, футбол — нет).
**Не сделано / открыто:** матчи дальше 48 ч получат Winline при ближайшем плановом обновлении (раз в сутки), Olimpbet — когда войдут в окно 48 ч.
**Коммиты:** см. `git log` («Volleyball: 2 bookmakers enough…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — Olimpbet: перепутанные хозяева
**Запрос пользователя:** Торпедо — Сочи (КХЛ): на победу Торпедо 5.87 — реально или перепутано?
**Находка:** перепутано у Olimpbet — П1 в его ответе относится к хозяину из `homeCompetitorIds`, а порядок `competitors` бывает обратным ([Сочи, Торпедо НН]); код брал первый в списке. Экспрессов с котировками Olimpbet к моменту исправления не было.
**Сделано:** `competitor_names` — хозяин первым; страховка `mirrored` (сравнение с медианой 1xBet/Winline по логарифму); перезапрос Olimpbet по 78 привязанным матчам в окне 48 ч (страховка не сработала ни разу — исправление порядка достаточно).
**Проверки:** pytest 195/195 (2 новых); Торпедо — Сочи: Olimpbet П1 1.44 / П2 5.87 — согласуется с 1xBet 1.48/6.01 и Winline 1.50/5.50.
**Коммиты:** см. `git log` («Olimpbet: side one is the home competitor»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — своя модель (этап 3 ТЗ), первая проверка
**Запрос пользователя:** пункт 2 — своя модель.
**Сделано:** model-v1 и оценка против рынка (см. раздел 2); CLI `model-eval`; 4 теста.
**Проверки:** pytest 199/199; оценка на рабочей БД (только чтение): обучение 01–19.11, проверка 19.11–01.12.
**Находки и решения:** `teams.sport` у хоккейных/баскетбольных/волейбольных команд = football (ошибка импорта, не исправлялась) — модель определяет вид спорта по турнирам. Рейтинги без ограничений расходились (переполнение exp) — ограничены. Хоккей: истории коэффициентов только с конца ноября (20 исходов в обучении). Модель-фильтр даёт обнадёживающее, но статистически недоказанное улучшение.
**Не сделано / открыто:** решение пользователя — показывать вероятность модели и вести фильтр «в тени» с накоплением данных (и догрузкой истории коэффициентов за прошлые месяцы) или включить фильтр сразу.
**Коммиты:** см. `git log` («model-v1»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — model-v1 в режиме наблюдения
**Запрос пользователя:** вариант «наблюдение + история».
**Сделано:** вероятности модели в карточках и событиях экспресса (подпись «модель на проверке» — в ограничениях экспресса); теневая отметка «модель согласна/не согласна» у каждого события; автоматическая догрузка истории коэффициентов после часового цикла Flashscore; CLI `model-filter-eval`.
**Проверки:** pytest 200/200; на сервере заполнено 201 карточка за 9 с (Ливерпуль — Сандерленд: модель П1 67% при рынке ~72%; Торпедо — Сочи: 58% при ~64%).
**Не сделано / открыто:** через 1–2 недели — `model-filter-eval --since 2025-08-01`, решение о включении фильтра; хоккей — мало истории коэффициентов.
**Коммиты:** см. `git log` («model-v1 in observe mode»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — срок 14.12; лимит Flashscore; наблюдатель за worker
**Запрос пользователя:** сдать бота не позже 14 декабря; что за лимит; поднял лимит Flashscore до 10000.
**Сделано:** объяснено — `FLASHSCORE_DAILY_REQUEST_LIMIT` наш предохранитель, не лимит Flashscore; контейнеры пересозданы (лимит 10000 применился), догрузка истории с 2025-08-01 запущена в контейнере worker (`flashscore-backfill-odds --max-requests 7000 --reserve 1500`; после выкатки перезапущена, прерванная запись 9933 помечена error). Наблюдатель за worker в боте; Olimpbet в источниках и оповещениях; описание Flashscore — 1xBet.kz и Winline.ru.
**План до сдачи:** 3–4.12 — «Матчи» и карточка матча в новом стиле; 5.12 — проверка модели на полной истории, решение о фильтре, обновление отчёта; 6–8.12 — приёмка (бэкап, чистая установка, инструкция заказчику); 9–12.12 — переезд на VPS заказчика (нужны сервер и домен); 13–14.12 — запас. `PUBLIC_ACCESS=false` пользователь уже выставил.
**Проверки:** pytest 201/201; бот после выкатки — polling без конфликта.
**Коммиты:** см. `git log` («Worker watchdog in the bot container…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «Матчи» и карточка матча в стиле «Сегодня»
**Запрос пользователя:** можно ли работать, пока догружается история (да).
**Сделано:** «Матчи» — турнир заголовком, матчи в сером блоке; строка: время/Live/итог слева, команды с эмблемами (16 px), справа кэф прогноза со значком конторы; слово-статус убрано. Карточка матча («Обзор»): прогноз, новости/составы, отчёт (факторы и риски — под «Факторы и риски»), сведения — отдельными блоками; значок конторы у кэфа (`prediction.bookmaker` в payload матча); «Вероятность (модель)» — только при значении. Догрузка истории перенесена в процесс на хосте (`nohup … flashscore-backfill-odds` с `DATABASE_URL` на `~/sportiq-data/sportiq.db`) — выкатка (пересоздание контейнеров) её больше не прерывает; прерванные записи помечены error.
**Проверки:** frontend lint, 19/19; pytest 201/201; снимки 390 px светлая/тёмная.
**Коммиты:** см. `git log` («Matches list and match overview in grouped cards…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — НХЛ без Winline
**Запрос пользователя:** у матча НХЛ Оттава — Нью-Джерси нет Winline.
**Находка:** Winline во Flashscore (регион RU) не даёт линию на НХЛ: 0 матчей НХЛ с Winline за все даты, у КХЛ и АХЛ — 8/8; прямой запрос по матчу — контора в списке, котировок нет.
**Сделано (решение пользователя):** `min_bookmakers_for(sport, competition_id)` — правило для турнира важнее правила вида спорта; по умолчанию `volleyball:2,hk-nhl:2`.
**Проверки:** pytest 202/202; Оттава — Нью-Джерси: кандидат «меньше 6.5» — 1xBet 1.68 / Olimpbet 1.64, 2 конторы.
**Коммиты:** см. `git log` («Per-competition minimum bookmakers…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «Собрать свой экспресс» и уведомления о матчах
**Запрос пользователя:** на «Сегодня» — собрать экспресс самому (вид спорта и т. п.) на сегодня/завтра; уведомление о начале матча; что-то от себя.
**Сделано:** см. раздел 2 («Свой экспресс»). От себя: профиль риска, типы исходов, «Собрать заново», удаление до начала матчей, уведомления «завершён» и «итог экспресса», лимит 5 в день. Клиент API показывает текст сервера для кодов `no_express`/`cannot_delete`. `BookmakerIcon` без значка ничего не выводит (кроме `withName`).
**Проверки:** pytest 205/205 (3 новых), frontend lint, 19/19; снимки панели 390 px (светлая/тёмная, временная демо-сборка с кнопкой); на сервере 3 сборки на завтра (футбол 3 события 3.13; хоккей+баскетбол «надёжнее» 2.52; 4 вида «выше кэф» 4 события 11.58) — созданы и удалены.
**Не сделано / открыто:** свой экспресс виден всем разрешённым пользователям (владелец пишется в payload, но не фильтруется) — для закрытого приложения на одного заказчика достаточно.
**Коммиты:** см. `git log` («Build your own express…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — убрано лишнее
**Запрос пользователя:** «что в приложении лишнее» → убрать всё по списку.
**Сделано:** «Настройки» — строка «Источники данных · FastAPI» и «Режим данных» убраны; в «О приложении» — строка «Источники данных: Все работают / Сбои: N» (по нажатию — подробности) и текст «О методике» (одно место для ограничений). Карточка матча — 3 вкладки (Обзор · Статистика · Коэффициенты): «Аналитика» и «Источники» перенесены в конец «Статистики», пустой блок «Мнения сторонних аналитиков» удалён; один, последний отчёт (повторный, иначе предварительный) без переключателя; «Ограничения» убраны. Экран экспресса — без «Ограничения и риски» и «Источники». «История» — без вкладки «События». Вероятности model-v1 скрыты (`SHOW_MODEL = false` в `MatchDetailPage.tsx` и `ui/ExpressCard.tsx`; данные на сервере считаются). Виды спорта без матчей скрыты в «таблетках» «Матчей» (по выбранному дню) и в панели своего экспресса (только с предстоящими матчами).
**Находка и исправление:** `flashscore_sync._touch_source` при КАЖДОМ импорте (в т. ч. сетевом) ставил Flashscore статус degraded — в «Источниках» он всегда был «частично». Теперь degraded — только для импорта HAR без сетевого сбора; описание Flashscore — 1xBet.kz и Winline.ru.
**Проверки:** pytest 205/205, frontend lint, 19/19; снимки 390 px.
**Коммиты:** см. `git log` («Declutter…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «Сбои: 1» в источниках
**Запрос пользователя:** почему «Источники данных» показывают сбой (Flashscore «Задержка»).
**Причина:** процесс догрузки истории на хосте был запущен до исправления `_touch_source` и на старом коде ставил Flashscore degraded при каждом импорте. Перезапущен на новом коде — статус online.
**Коммиты:** AGENTS.md.

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — вкладка «Экспрессы», шрифт Inter
**Запрос пользователя:** переименовать «Сегодня» в «Экспрессы», улучшить дизайн и интерфейс, красивые удобные шрифты.
**Сделано:** вкладка и заголовок «Экспрессы» (подзаголовок — день и дата; переключатель дней прежний), иконка IoLayers; «+» (свой экспресс) в шапке рядом с «Обновить»; сводка дня и ближайший матч — одним блоком (отсчёт синим); карточка экспресса — «Экспресс №1 · 3 события», крупный общий кэф с подписью «общий кэф», у события значок вида спорта. Шрифт — Inter (переменный, с оптическими размерами) из пакета `@fontsource-variable/inter` (файлы в сборке, без внешних запросов; `src/main.tsx`), `font-feature-settings: cv05, calt`, у цифр `tnum`; сглаживание, лёгкое сужение трекинга у заголовков.
**Проверки:** frontend lint, 19/19; снимки 390 px светлая/тёмная (временная демо-сборка с кнопкой своего экспресса, файл App.tsx восстановлен).
**Коммиты:** см. `git log` («Expresses tab, Inter font…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — шрифт Manrope
**Запрос пользователя:** другой шрифт; выбран Manrope (из Manrope / Golos Text / Onest / Montserrat).
**Сделано:** `@fontsource-variable/manrope` (wght, 200–800) вместо Inter; базовый вес 460 (тонкий регуляр Manrope плохо читается мелким кеглем), `word-spacing: 0.04em` (узкий пробел), цифры — `tnum`.
**Проверки:** frontend lint, 19/19; снимки 390 px.
**Коммиты:** см. `git log` («Manrope font»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — вкладка «Коэффициенты»; без названий источников
**Запрос пользователя:** «Коэффициенты» удобнее, только нужное, таблицей; убрать везде названия источников и слово «источник».
**Сделано:** «Коэффициенты» — одна таблица (`OddsTableView`): столбцы — значки 1xBet / Olimpbet / Winline, строки — исход, тотал и фора основного периода (баскетбол/волейбол/теннис — «матч», иначе основное время) и только основной линии (ближайшие кэфы сторон, среди линий x,5, если есть), лучший кэф в строке выделен подложкой; «Обновлено HH:MM». Убраны «Движение коэффициентов», «Объёмы ставок», половины/периоды, «Все линии», блок «начальный → последний» на вкладке. Источники: подписи разделов (`*Source`, `details.source`, «Flashscore»), строки «Источник: …», «Первичные источники», пометка «Google Sports», названия сайтов в фактах ИИ («Читать»), строка источника у факторов; тексты сервера — заметки повторной проверки, сообщения «Обновить», ограничения экспресса, оповещения о сбоях («не обновляются данные — матчи, составы и коэффициенты»); «Источники данных» → «Обновление данных» с подписями по смыслу (`DATA_LABELS`).
**Проверки:** pytest 205/205, frontend lint, 19/19; снимок вкладки на реальной таблице Ливерпуль — Сандерленд (временная подмена демо-ответа, файлы восстановлены).
**Коммиты:** см. `git log` («Odds tab: one compact table…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — вкладка «Статистика» по разделам
**Запрос пользователя:** «Статистика» неудобна — всё подряд (составы, таблица, встречи…).
**Сделано:** переключатель разделов `StatsNav` (тёмная «таблетка» — выбранный): Матч (статистика, события, игроки — только для идущих/сыгранных с данными) · Форма (последние матчи, показатели перед матчем, календарь) · Составы (расстановка, составы, травмы) · Встречи · Таблица (таблица, лидеры) · Контекст (условия, погода, престиж, теннис, новости, полнота). По умолчанию — «Матч» у сыгранных, иначе «Форма». `SectionBlock` и `Section` (FootballDetails) — заголовок 15 px + серый скруглённый блок. Повтор «Подтверждены» у составов убран; «Ограничения данных» (FootballLimitations) не показываются.
**Проверки:** frontend lint, 19/19; снимки «Форма», «Составы», «Таблица» (светлая/тёмная).
**Коммиты:** см. `git log` («Stats tab sections…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «почему таблица недоступна»
**Причина:** полная таблица у Flashscore — только в закрытом фиде (x-fsign); полная есть у турниров с Google Sports (КХЛ, НХЛ, NBL) и где расчёт SPORTIQ по архиву полон (АПЛ). Для остальных известно только место команд (dsof → `fm.details.positions`), которое показывалось лишь в убранной подписи-источнике.
**Сделано:** `payload.standingsPositions` (место обеих команд, когда полной таблицы нет) и блок «Место в таблице» в разделе «Таблица». На 148 матчей ближайших 2 дней: полная таблица — 35, места — 85, ничего — 28 (кубки ЕКВ, MLS-плей-офф — таблиц нет по формату).
**Не сделано / открыто:** полные таблицы прочих лиг — либо SerpApi для футбола (квота 250/мес, сейчас отключён для футбола), либо платный поставщик.
**Коммиты:** см. `git log` («Show team positions…»).

### 2026-12-02 — Claude Sonnet 5.5 (Claude Code) — Olimpbet: матч Оренбург — Енисей без Olimpbet
**Запрос пользователя:** у матча Оренбург — Енисей нет Olimpbet.
**Причина:** привязка второго прохода («Оренбуржье» ~ «Оренбург») не принималась при загрузке коэффициентов — там строгое сравнение названий; за сутки отвергнуты 44 матча. Заодно: страховка «зеркальных сторон» переворачивала почти равные матчи (Железничар — Брага: П1/П2 1.86/1.92 у Olimpbet).
**Сделано:** `refresh_match_odds` использует и `loose_orientation`; `mirrored` переворачивает только при явном зеркале (`MIRROR_MARGIN` 0.6 по сумме |ln|). Перезапрошены 137 из 140 привязанных матчей (переворотов 0).
**Проверки:** pytest 209/209 (2 новых); матч Оренбург — Енисей: Olimpbet 34 котировки.
**Коммиты:** см. `git log` («Olimpbet: odds refresh accepts…», «mirror guard…»).

### 2026-12-02 — Claude Sonnet 5.5 (Claude Code) — полные таблицы лиг; отступ под полоску iPhone
**Запросы пользователя:** полная таблица для Ла Лиги и др. (раньше была только позиция); индикатор «домой» iPhone перекрывает нижние вкладки.
**Таблицы:** причина — страница турнира отдаёт ~105 последних результатов. `fill_from_team_pages` берёт страницы всех команд лиги (`/team/<slug>/<id>/results/`, ~20 запросов на лигу) и добавляет недостающие матчи; `season.availability.teamPagesFilledAt` → `compute_table` считает таблицу полной. `adopt_orphan_matches` привязывает уже лежащие в архиве матчи без турнира (из H2H/формы) — из-за них у Манчестер Сити выпадали туры. Шаг worker после часового цикла (по лиге за раз), CLI `flashscore-fill-tables`. Только лиги (еврокубки/сборные — групповые); MLS исключена из расчётной таблицы (`CONFERENCE_LEAGUES`). Догружено 14 лиг; все 18 полные.
**Сверка с официальными местами:** 15 из 16 лиг совпадают в пределах 2–3 мест, большинство точно; макс. расхождение 5 (Чемпионшип), вероятно штрафные очки или устаревшие официальные места — не проверено.
**Отступ iPhone:** Telegram вне полноэкранного режима сообщает нижний отступ 0 и перетирал системный; теперь `max(Telegram, env(), 20px на iPhone с полоской)` (`--ios-home-min`). Проверить на телефоне пользователя.
**Проверки:** pytest 210/210, frontend 19/19.
**Коммиты:** см. `git log` («Full season from team pages», «adopt archived league matches», «iOS home indicator»).

### 2026-12-02 — Claude Sonnet 5.5 (Claude Code) — звёздочки в названиях команд
**Сделано:** Flashscore помечает часть команд «*» («*Реал Мадрид») — метка убирается в разборе (`providers/flashscore/matches.py`), разово очищены 4 команды и 7 карточек. MLS исключена из расчётной таблицы (см. запись о таблицах).
**Проверки:** pytest 210/210; карточка Реал Сосьедад — Реал Мадрид: названия без «*», таблица на 20 команд.
**Коммиты:** см. `git log` («Strip Flashscore asterisk marker»).


### 2026-12-02 — Claude Opus 5.5 (Claude Code) — общий кэф экспресса по каждой конторе
**Запрос пользователя (требование заказчика):** сравнивать общий кэф всего экспресса у 1xBet, Winline и Olimpbet, а не лучшую контору по каждому событию; не перемножать кэфы разных контор; контора без хотя бы одного события — комбинация недоступна; показать все три значения с выделением максимального; учитывать время обновления; применить к экспрессам бота, своим, повторной проверке, истории, статистике; сохранить сравнение по событиям в карточке матча; тесты.
**Сделано:** см. раздел 2 («Общий кэф экспресса — отдельно у каждой конторы»). Обоснование события — «Коэффициент <контора>: …» вместо «Лучший коэффициент»; уведомление о сборке и запись изменений — с конторой.
**Файлы:** `backend/app/services/{express,lifecycle,custom_express,backtest}.py`, `backend/tests/{test_book_totals,test_winline}.py`, `src/components/ui/{BookTotals,ExpressCard}.tsx`, `src/components/{ExpressDetailPage,HistoryPage,HistoryStats,CustomExpressSheet}.tsx`, `src/types/analytics.ts`, `src/utils/analyticsLogic.ts` (+ тест).
**Проверки:** pytest 222/222 (12 новых: произведение по каждой конторе, без смешивания, отсутствующее событие, минимум по конторе, устаревание, payload, свой экспресс, повторная проверка — переход/без перехода после начала/отмена вместо смешивания); frontend lint, 20/20; снимок 390 px (демо с временными итогами, файл восстановлен).
**Не сделано / открыто:** отчёты, собранные до изменения, остаются со смешанными конторами (без `bookmakerTotals`); у Winline при сбое региона RU (`_partialGeos`) время обновления берётся по общему запросу — может выглядеть свежее, чем есть.
**Коммиты:** см. `git log` («Express total odds per bookmaker»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — пересчёт сегодняшних экспрессов; ручное обновление кэфов
**Запросы пользователя:** удалить экспрессы с сегодня и собрать заново по новым правилам → «нельзя просто оставить и пересчитать кэфы»; затем — чтобы пользователь сам обновлял кэфы на вкладке «Экспрессы» с пересчётом.
**Сделано:** удалённые `exp-2026-12-02-1/2` восстановлены из копии `sportiq-20261202-173637.db` (новые id версий — SQLite переиспользует id; старый «Мой экспресс №1» не восстанавливался — пользователь уже собрал новый с тем же ID) и пересчитаны новой версией по текущим кэфам трёх контор (при утренней сборке Winline/Olimpbet ещё не было): №1 3.00 → 3.07 у 1xBet; №2 3.08 → 2.99 у 1xBet (ниже 3.00 — предупреждение). Пересборка «с нуля» ничего не дала: правило 8 ч + ИИ снял матч «Тампы». Ошибка: снятие события проверкой ИИ искало кандидата по равенству объекта, а после выбора конторы котировка другая → `ValueError`; теперь по матчу (+тест). Ручное обновление — см. раздел 2. Найдено и исправлено: импорт одних подробностей матча (коэффициенты, составы) запускал `link_fixtures` по всему архиву (~25 с на матч, и в фоне тоже) — теперь только при списках матчей.
**Проверки:** pytest 225/225, frontend lint, 20/20; живой вызов обновления на сервере — 4 матча за 6,5 с (было 77 с).
**Коммиты:** см. `git log` («Precheck veto removes candidate by match», «Expresses tab: refresh odds…», «Flashscore import: skip full fixture relink…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — подсветка событий по итогу, идущие матчи
**Запрос пользователя:** вместо точек — подсвечивать всё событие и экспресс цветом итога (зелёный/красный/жёлтый), удобно показывать идущие матчи, с анимацией.
**Сделано:** `ui/ExpressCard.tsx` — `TINT` (мягкий фон + полоса 4 px слева: жёлтый — ждёт, оранжевый — идёт, зелёный — прошло, красный — нет, серый — возврат/снято), `ResultIcon` (часы / пульсирующая точка / галочка / крестик — итог читается без цвета), `liveLabel` («Идёт · 35 мин» — от времени начала, живой минуты у источника нет); строка события (`LegRow`) и шапка экспресса подсвечиваются, у идущих — бегущая полоска внизу (`.live-sweep`, `.live-dot` в `index.css`; при «Уменьшении движения» выключены). «История» — строки экспрессов, событий и событий в карточке экспресса так же.
**Проверки:** frontend lint, 20/20; снимки 390 px светлая/тёмная (демо с временными итогами, файл восстановлен).
**Коммиты:** см. `git log` («Tinted result rows…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — подсветка итогов: строгий минимализм
**Запрос пользователя:** предыдущий вариант (значки, точки, полосы, бегущая линия) — «ИИ-слоп»; нужно минималистично, аккуратно, с хорошей анимацией.
**Сделано:** убраны значки итога, точки, полосы слева и подписи «Прошло/Не прошло» у событий; итог — только мягкая заливка блока (`TINT`: ждёт — светло-жёлтый, идёт — тёплый оранжевый, прошло — зелёный, не прошло — красный; возврат/снято — без заливки), смена итога перетекает за 0,9 с (`.result-tint`). Идущий матч — медленный световой блик по строке (`.live-sheen`, 3,2 с; выключен при «Уменьшении движения») и время с начала справа («35′», «1:12»). Шапка экспресса — заливка и текст итога без значка. Сводка дня — числа крупно, подписи серым, без точек. «История» — та же заливка.
**Проверки:** frontend lint, 20/20; снимки 390 px светлая/тёмная (демо с временными итогами, файл восстановлен).
**Коммиты:** см. `git log` («Minimal result tint…»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — «История» карточками; анимация идущего матча
**Запрос пользователя:** «Историю» сделать так же, как «Экспрессы»; заметная красивая анимация идущего матча.
**Сделано:** «История» — каждый экспресс карточкой (`HistoryExpressCard` в `HistoryPage.tsx`): шапка с заливкой итога, названием, «мой», конторой и общим кэфом (по нажатию — подробности), ниже события с заливкой своего итога, счётом или временем с начала; нажатие на событие открывает матч. В историю событий сервер пишет `startTimeIso` (`lifecycle.settle`) — до расчёта начавшийся матч показывается «идёт». Анимация идущего матча (`index.css`): тёплый градиент медленно переливается (`liveAurora`, 6 с), по строке проходит световой блик (`liveSheen`, 3,4 с), штрих минуты мигает как на табло (`LiveTime`, `.live-tick`); всё выключается при «Уменьшении движения».
**Проверки:** pytest, frontend lint, 20/20; снимки 390 px («История», «Экспрессы» с идущими событиями — два кадра анимации).
**Коммиты:** см. `git log` («History as express cards; live match animation»).

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — руководство пользователя для заказчика
**Запрос пользователя:** документ со скриншотами — методичка для заказчика.
**Сделано:** документ «SPORTIQ — руководство пользователя» (Claude Docs, приватный, у пользователя): вход, вкладка «Экспрессы» (цвета итога, общий кэф у трёх контор, «Обновить», «+»), как бот собирает экспресс (7 шагов), экран экспресса, свой экспресс, матчи и карточка матча, история и статистика, настройки и уведомления, ограничения; 9 снимков 390 px (демо-сборка с временными итогами и `bookmakerTotals`, таблица коэффициентов — реальный матч Тоттенхэм — Фулхэм 03.12; временные правки `mockData.ts`, `App.tsx`, `api.ts` откатены).
**Не сделано / открыто:** экспорт в PDF/Word — из меню документа; при изменениях интерфейса снимки обновлять.

### 2026-12-02 — Claude Opus 5.5 (Claude Code) — управление доступом из приложения
**Запрос пользователя:** в настройках администратор добавляет Telegram ID, чтобы дать доступ к боту.
**Сделано:** см. раздел 2 («Доступ»). Экран `AccessPage.tsx` (запросы из бота, добавление по ID с именем, список с «Убрать» и подтверждением, администраторы с пометкой «вы»); строка «Доступ» в «Настройках» видна только администратору (для остальных `/access` → 403), счётчик новых запросов синей «таблеткой». Новому пользователю приходит «Вам открыт доступ к SPORTIQ» с кнопкой приложения.
**Проверки:** pytest (3 новых в `tests/test_access.py`: выдача → вход → снятие действует сразу; администратор не убирается, неверный ID; запрос из бота без повторов и после отказа), frontend lint, 20/20; снимок экрана 390 px (демо с временным списком).
**Ловушка:** `git checkout <файл>` для отката временной демо-правки откатывает и незакоммиченную работу в том же файле — временные правки делать в копии или коммитить сначала.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — Торпедо — Сочи «идёт 0:0» после окончания
**Запрос пользователя:** матч завершился 6:0, а в приложении «идёт» и 0:0.
**Причина:** на странице турнира идущих и только что сыгранных матчей нет ни в results, ни в fixtures; у нас оставался снимок страницы у начала (стадия 14, 0:0), а итог появлялся только при следующем часовом обновлении страницы (до ~1 ч). Снимок 0:0 показывался как текущий счёт.
**Сделано:** `card_payload` — у идущего матча счёт и периоды не показываются (только итог завершённого); быстрый цикл (раз в 5 мин) — `finishing_competitions` / `refresh_finishing`: пока матч уже должен был закончиться (футбол 110, хоккей 140, баскетбол 125, волейбол 95 мин после начала; до 8 ч), страница его турнира перечитывается раз в 10 минут, карточка обновляется сразу. Торпедо — Сочи: 6:0 (3:0, 2:0, 1:0), событие экспресса №2 рассчитано «прошло».
**Ловушка:** в `flashscore_network.py` уже есть `refresh_card(db, fm)` — новая функция с тем же именем перекрывалась; названа `update_linked_card`.
**Проверки:** pytest 230/230 (2 новых в `test_flashscore_hockey.py`). Сборка образа один раз упала на Docker Hub (522) — повтор прошёл.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — Кендзежин-Козле — ChKS Chelm без итога
**Запрос пользователя:** волейбольное событие (фора ChKS +16.5 очков) давно сыграно, а итога нет.
**Причина:** итог 3:1 пришёл не со страницы турнира, а из формы команд (стадия «1», без очков партий); для форы по очкам нужны очки партий → «Нет данных по периоду»; быстрый цикл такие «завершённые» не ждал.
**Сделано:** `result_incomplete` (завершён, но стадия не из `FINAL_STAGES`) — такие матчи тоже в `finishing_competitions` (страница турнира раз в 10 мин до 8 ч); `leg_result` — если своих данных для расчёта нет, итог по расчёту конторы во Flashscore (`_provider_result_any`, как у тенниса); после матча коэффициенты с итогами дозапрашиваются раз в час (до 2 суток) для всех событий экспрессов, а не только тенниса (`_express_match_ids`). Событие рассчитано: прошло, очки 97:84.
**Проверки:** pytest 231/231 (новый — ожидание неполного итога и расчёт по источнику).

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — итоги матчей: общая самопроверка
**Запрос пользователя:** исправления должны работать для всех матчей, а не только для показанных.
**Сделано:** проверка всей базы за 3 дня нашла ещё 2 хоккейные карточки «ожидается/идёт» при завершённом архиве: страница турнира приносит итоги всех его матчей, а быстрый цикл обновлял карточки только ожидаемых. Теперь `refresh_finishing` обновляет карточки всех матчей турнира (−8 ч…+36 ч), а `heal_cards` в каждом быстром цикле (раз в 5 мин, без запросов) подтягивает в карточку итог/перенос из архива, если они расходятся. Тест `test_heal_cards_syncs_finished_archive_to_card`.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — оповещение «нет итога события»
**Запрос пользователя:** чтобы в будущем всё работало для всех видов спорта без его напоминаний.
**Сделано:** `monitoring.check_results` (worker, раз в 10 мин вместе с проверкой источников): событие экспресса (бот или своё) не рассчитано через 3 ч после ожидаемого окончания матча — одно сообщение администраторам на матч; автоматические попытки продолжаются. Сводка по итогам матчей — раздел 2 («Итоги матчей»). Тест `test_stuck_result_alert_once_per_match`.
**Проверки:** pytest 233/233.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — живой счёт идущих матчей (Olimpbet)
**Запрос пользователя:** Реал Сосьедад — Реал Мадрид давно идёт, а в карточке только время, без счёта.
**Сделано:** см. раздел 2 («Живой счёт»). Найден открытый источник: список живых матчей Olimpbet со счётом, минутой и счётом по периодам; направление счёта проверено по живым коэффициентам (≈130 матчей). Интерфейс: «Матчи» — вместо «Live» минута/период красным со «штрихом», счёт у команд; событие экспресса — счёт и минута.
**Проверки:** pytest 234/234 (новый — разворот счёта под нашего хозяина, свежесть, итог важнее), frontend lint, 20/20.
**Находки:** в `.env` пользователя `FLASHSCORE_DAILY_REQUEST_LIMIT=20000`, `AI_DAILY_CALL_LIMIT=80`; лимит Olimpbet не задан.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — «почему этот исход» в экспрессе и карточке матча
**Запрос пользователя (замечание заказчика):** описания приходят к повторной проверке за 30 минут, а нужно объяснение, почему выбран исход.
**Находка:** объяснение ИИ было шаблонным («выбраны исходы, которые букмекеры считают вероятными», «в отчёте приведены последние матчи»): ему передавались сырые списки матчей, а правила запрещают числа, которых нет в фактах, — посчитать «4 победы из 5» он не мог.
**Сделано:** см. раздел 2 («Почему этот исход»).
**Проверки:** pytest 238/238 (4 новых в `tests/test_rationale.py`: форма/таблица/очные/движение за и против, тотал и фора против линии, новости без выдумок, пункты как факты ИИ), frontend lint, 20/20.
**Дополнение:** проверка ИИ-ответа больше не бракует весь ответ из-за пустых строк в рисках (они отбрасываются); сохранённый отклонённый ответ при тех же фактах проверяется заново по текущим правилам без нового запроса (`explain_version`, пометка `revalidated`). Сегодняшние экспрессы получили обоснование новой версией (без пересборки) и новые объяснения ИИ. pytest 239/239.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — «Поделиться» экспрессом
**Запрос пользователя (заказчик):** кнопка «переслать» экспресс, как файл — с выбором, куда отправить (Telegram, другие приложения).
**Сделано:** см. раздел 2 («Поделиться» экспрессом).
**Проверки:** pytest 244/244 (5 новых в `tests/test_share.py`: картинка только со входом, публичная ссылка только с верной подписью и только для своего экспресса, подготовка сообщения и отправка в чат с ботом с подменой Bot API, ошибка Telegram, ссылки без бота); frontend lint, 20/20; снимок панели 390 px (демо с временно включённой кнопкой, файл восстановлен из копии).
**Не сделано / открыто:** проверка на телефоне заказчика — окно «выберите чат» требует Telegram с Bot API 8.0+; системное меню «Поделиться» внутри Telegram открывается не на всех телефонах (тогда сохранение файла или чат с ботом).

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — «Отправить в Telegram» в Unigram
**Запрос пользователя:** «Отправить в Telegram» не работает, показывает «WebAppShareMessageOpened».
**Находка:** в документации Telegram такого текста нет; по всей видимости, непереведённый ключ стороннего клиента (у пользователя — Unigram), где окно `shareMessage` не открывается. Не проверено на других клиентах.
**Сделано:** `ShareSheet` — в Unigram (`platform === 'unigram'`) и без Bot API 8.0 сразу ссылка `t.me/share/url` (выбор чата в любом клиенте: картинка по публичной ссылке + текст экспресса); при событии `shareMessageFailed` — переключение на ту же ссылку; кнопка «Окно не открылось? Отправить ссылкой».
**Проверки:** frontend lint, 20/20.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — вид спорта и турнир на картинке «Поделиться»
**Запрос пользователя:** в событиях картинки показывать, что это за матч: «Футбол · АПЛ» и т. п. для всех видов спорта.
**Сделано:** `share_card.where` — строка «Вид спорта · турнир» над командами в каждом событии картинки и в подписи сообщения.
**Находка:** у экспресса 03.12 №1 общий кэф Winline 3.06 против 1xBet 2.54 — Winline выше на каждом событии на 0,06–0,10, включая волейбол (Суперлига); ранее (02.12) у Winline во Flashscore волейбольной линии не находили — на российские турниры, видимо, есть. Не перепроверялось отдельно.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — картинка «Поделиться»: эмблемы, значки контор, страна
**Запрос пользователя:** эмблемы команд и контор, страна; убрать «SPORTIQ» и нижнюю надпись.
**Сделано:** см. раздел 2 («Поделиться» экспрессом); ширина названий команд — короткое целиком, длинному остаток. Подпись сообщения — без строки «не гарантия результата».
**Проверки:** test_share 5/5; картинки двух экспрессов 03.12 просмотрены.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — пересылка: кэш Telegram и пропорции фото
**Запрос пользователя:** скриншот заказчика — пересылка с iPhone работает (окно выбора чата, кнопка «Открыть SPORTIQ»), но картинка старого вида и с серой полосой внизу.
**Находка:** сообщение отправлено в 12:37, новая картинка выкачена в 12:39 — старый вид из-за времени. Но адрес картинки был постоянным, а Telegram кэширует фото по адресу — после изменений могла уходить старая версия.
**Сделано:** к публичному адресу добавляется `?v=<отпечаток JPEG>` (`share_card.fingerprint`), в подготовленное сообщение — `photo_width`/`photo_height` (без заглушки неверной пропорции).
**Проверки:** pytest 244/244.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — пересылка: только картинка
**Запрос пользователя (заказчик):** без дублирующего текста и без кнопки «Открыть SPORTIQ» — только картинка.
**Сделано:** подготовленное сообщение (`shareMessage`) и сообщение в чат с ботом — только фото; ссылка `t.me/share` — только адрес картинки; системное меню — только файл.
**Проверки:** pytest 244/244, frontend lint, 20/20.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — пересылка без «с помощью @бота»
**Запрос пользователя (заказчик):** серое пятно на картинке и подпись «с помощью @miniappppp_bot» — убрать.
**Находка:** подпись «via @bot» Telegram ставит на любое сообщение, отправленное через окно `shareMessage` (inline-сообщение бота), — убрать нельзя; Telegram скачал картинку один раз успешно (200, лог api), серая часть — особенность показа такого фото у получателя (причина не установлена).
**Сделано:** окно `shareMessage` и ссылка `t.me/share` убраны из панели; «Поделиться» — системное меню телефона с файлом (картинка уходит как обычное фото от человека), «Сохранить картинку» (`downloadFile`, если клиент умеет), «Прислать в чат с ботом» с подсказкой «Скрыть имя отправителя» при пересылке. Серверные `target=telegram` и `prepare_message` оставлены (не используются интерфейсом).
**Проверки:** pytest 244/244, frontend lint, 20/20. На телефоне заказчика не проверено.

### 2026-12-03 — Claude Opus 5.5 (Claude Code) — описание экспресса как настоящий прогноз, перелёты
**Запрос пользователя (заказчик):** описание как у аналитиков: турнирная ситуация и мотивация, кто не сыграет, график и перелёты, вывод «предполагаем, что хозяева выигрывают»; перелёты — «пусть ИИ найдёт».
**Сделано:** см. раздел 2 («Описание как настоящий прогноз»). Километры считаются по координатам, ИИ только находит домашний город (проверка геокодингом).
**Находка (исправлена до выкатки):** в `ensure_places` обращение к полю пустой записи бросало исключение, а `db.rollback()` в месте вызова откатывал незакоммиченную сборку — поиск городов перенесён в отдельную сессию.
**Проверки:** pytest 246/246 (2 новых в `tests/test_travel.py`: города ИИ с проверкой по карте и кэшем, отдых/перелёт/мотивация/потери), frontend lint, 20/20.
**Дополнение (тот же день):** ИИ повторял пояснения из запроса в названии команды («Тоттенхэм (football, …)») — города не сопоставлялись (19 записей `not_found` сброшены); теперь команды нумеруются, сопоставление по `index`, запасное — по названию без скобок (`travel._base`). Описание (PROMPT_VERSION express-v7): без названий источников и технических слов, вывод простыми словами («не проиграет с разницей больше X»); в факты ИИ больше не передаются технические ограничения, статусы и время повторных проверок. pytest 247/247.
**Дополнение 2:** номер команды в ответе ИИ обязателен (иначе сопоставление по порядку); геокодинг Open-Meteo берёт населённый пункт (`feature_code` PPL*) из 5 результатов — для «Nizhny Novgorod» первым шёл аэропорт (касается и погоды); описание v8: обязательные числа и имена из фактов, единицы у форы/тотала, пометка «[против]» вычищается из рисков. pytest 248/248.
**Дополнение 3:** геокодинг принимает только населённый пункт (иначе `None`; Open-Meteo по «Nizhny Novgorod» знает только аэропорт, по «Нижний Новгород» — город); ИИ возвращает и `city_ru`, геокодинг пробует сначала русское название. В факты ИИ не передаются названия источников («по данным Flashscore», издания новостей → «по сообщениям СМИ»), домены контор, «травмы не сообщаются»; в факт исхода добавлена единица счёта (шайбы/голы/очки); готовый текст очищается от названий источников (`explainer._no_sources`). Описание v9: перелёт в км с днями отдыха — обязательно, если есть. pytest 250/250.
