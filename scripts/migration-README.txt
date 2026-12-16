SPORTIQ — переезд на новый сервер
===================================

В ЭТОЙ ПАПКЕ СЕКРЕТЫ И ДОСТУП К АККАУНТАМ (ключи, токен бота, cookie YouTube, сессия Telegram).
Не отправлять в чат и мессенджеры, не класть в git и облако. После переезда — удалить копии.

Содержимое:
  env/backend.env           секреты → backend/.env
  data/sportiq.db           база
  data/media/               эмблемы команд
  data/youtube_cookies.txt  вход в YouTube (если есть)
  data/telegram.session     вход в аккаунт Telegram для каналов (если есть)
  research/                 HAR-файлы (необязательно)
  SHA256SUMS                контрольные суммы

Новый сервер: Ubuntu 24.04, от 2 ядер / 4 ГБ памяти / 100 ГБ диска, Казахстан.

1. Установить пакеты:
     sudo apt update && sudo apt install -y git sqlite3 docker.io docker-compose-v2 caddy
     sudo usermod -aG docker $USER      # затем выйти и зайти заново
2. Код:
     git clone https://github.com/rishcon/miniapp_bot.git ~/miniapp_bot
3. Разложить файлы (папка переезда лежит в ~/sportiq-migration):
     cd ~/miniapp_bot && bash scripts/migration-restore.sh ~/sportiq-migration
4. В backend/.env поменять адрес на новый (значения в чат не присылать):
     WEBAPP_URL=https://<новый-домен>
     CORS_ORIGINS=https://<новый-домен>
5. HTTPS: скопировать deploy/Caddyfile в /etc/caddy/Caddyfile, вместо example.sslip.io вписать домен,
   затем: sudo systemctl reload caddy
   Домен должен указывать на IP сервера (запись A у регистратора). Открыть порты 80 и 443.
6. ОСТАНОВИТЬ СТАРЫЙ СЕРВЕР (бот может работать только в одном месте):
     на старом: cd ~/miniapp_bot && docker compose -f deploy/docker-compose.yml down
   Если база на старом сервере успела измениться — на старом после остановки ещё раз
   bash scripts/migration-bundle.sh и перенести только data/sportiq.db.
7. Запуск на новом:
     cd ~/miniapp_bot && docker compose -f deploy/docker-compose.yml up -d --build
     curl -s http://127.0.0.1:8010/api/v1/health      # {"status":"ok",...}
     docker compose -f deploy/docker-compose.yml logs -f bot   # «Start polling», без Conflict
8. Ежедневные копии базы (04:30): скопировать deploy/systemd/sportiq-backup.service и .timer
   в /etc/systemd/system/, в .service поправить User/Group и пути под нового пользователя, затем
     sudo systemctl daemon-reload && sudo systemctl enable --now sportiq-backup.timer

Обновление кода потом: bash scripts/server-update.sh
