#!/usr/bin/env bash
# Обновление кода на сервере: git pull → зависимости → миграции → перезапуск сервисов.
#   bash scripts/server-update.sh
# Нужен sudo (перезапуск systemd-сервисов). Перед миграциями делается копия БД.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
git pull --ff-only
cd backend
.venv/bin/pip install -q -r requirements.lock
if [ "$(.venv/bin/alembic current 2>/dev/null | awk '{print $1}')" != "$(.venv/bin/alembic heads | awk '{print $1}')" ]; then
  echo "Есть новые миграции — сначала резервная копия"
  bash "$ROOT/scripts/server-backup.sh"
fi
.venv/bin/alembic upgrade head
sudo systemctl restart sportiq-api sportiq-worker sportiq-bot
sleep 5
systemctl is-active sportiq-api sportiq-worker sportiq-bot
curl -fsS http://127.0.0.1:8010/api/v1/health && echo
