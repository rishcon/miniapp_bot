#!/usr/bin/env bash
# Временный доступ к локальному backend из Telegram через Cloudflare Quick Tunnel.
#   npm run tunnel
# 1) запускает backend с ENV=prod: только реальные данные, вход только через Telegram initData
#    (без /auth/dev и /api/docs). TUNNEL_ENV=demo — показать демо-набор с сервера.
# 2) поднимает туннель и получает https-адрес *.trycloudflare.com
# 3) собирает frontend с этим адресом и публикует на GitHub Pages
# 4) запускает worker (синхронизация, сборка экспрессов, проверка за 30 минут, расчёт)
#    и бота (кнопка приложения, уведомления). NO_WORKER=1 / NO_BOT=1 — не запускать.
# Работает, пока открыто это окно. Ctrl+C — остановить всё.
# После остановки бот покажет ошибку подключения; вернуть демо-сборку: npm run deploy
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CLOUDFLARED="${CLOUDFLARED:-$HOME/tools/cloudflared.exe}"
PORT="${PORT:-8000}"
LOG_DIR="$(mktemp -d)"

[ -x "$CLOUDFLARED" ] || { echo "Не найден cloudflared: $CLOUDFLARED"; exit 1; }

cleanup() {
  echo; echo "Останавливаю backend, туннель, worker и бота..."
  kill "${API_PID:-}" "${TUNNEL_PID:-}" "${WORKER_PID:-}" "${BOT_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

cd "$ROOT/backend"
# Схема БД — до запуска сервисов (новый код может ждать новых таблиц)
.venv/Scripts/alembic upgrade head >/dev/null || { echo "Не удалось применить миграции БД"; exit 1; }
ENV="${TUNNEL_ENV:-prod}" PYTHONIOENCODING=utf-8 .venv/Scripts/python -m uvicorn app.main:app \
  --host 127.0.0.1 --port "$PORT" --proxy-headers >"$LOG_DIR/api.log" 2>&1 &
API_PID=$!

"$CLOUDFLARED" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" >"$LOG_DIR/tunnel.log" 2>&1 &
TUNNEL_PID=$!

URL=""
for _ in $(seq 1 120); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG_DIR/tunnel.log" | head -1 || true)"
  [ -n "$URL" ] && break
  sleep 0.5
done
[ -n "$URL" ] || { echo "Туннель не выдал адрес, лог: $LOG_DIR/tunnel.log"; exit 1; }

for _ in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/v1/health")" = 200 ] && break
  sleep 1
done
echo "Backend доступен: $URL"

cd "$ROOT/backend"
if [ -z "${NO_WORKER:-}" ]; then
  ENV="${TUNNEL_ENV:-prod}" PYTHONIOENCODING=utf-8 .venv/Scripts/python -m app.worker >"$LOG_DIR/worker.log" 2>&1 &
  WORKER_PID=$!
  echo "Worker запущен (лог: $LOG_DIR/worker.log)"
fi
if [ -z "${NO_BOT:-}" ]; then
  # Новая версия в адресе кнопки — клиенты Telegram не возьмут старую страницу из кеша
  WEBAPP_VERSION="$(date +%Y%m%d%H%M%S)" ENV="${TUNNEL_ENV:-prod}" PYTHONIOENCODING=utf-8 .venv/Scripts/python -m app.bot.main >"$LOG_DIR/bot.log" 2>&1 &
  BOT_PID=$!
  echo "Бот запущен (лог: $LOG_DIR/bot.log)"
fi

cd "$ROOT"
VITE_DATA_MODE=fastapi VITE_API_BASE_URL="$URL" npm run deploy
echo
echo "Готово. Закройте и заново откройте Mini App в боте (GitHub Pages обновляется около минуты)."
echo "Логи: $LOG_DIR. Окно не закрывайте — Ctrl+C для остановки."
wait "$API_PID"
