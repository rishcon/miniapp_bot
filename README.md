# SPORTIQ

Telegram Mini App спортивной аналитики. Сейчас это frontend на демонстрационных данных, сервер ещё не подключён. Техническое задание: [SPORTIQ_TZ_full.md](SPORTIQ_TZ_full.md).

## Локальный запуск

Требуется Node.js 22+.

```bash
npm install
npm run dev        # http://localhost:3000
```

## Проверки

```bash
npm run lint       # проверка типов TypeScript
npm test           # тесты src/utils/analyticsLogic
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

Опубликованная сборка работает только в демо-режиме, доступ к ней не ограничен. Закрытый доступ по Telegram ID появится вместе с backend (раздел 11 ТЗ).
