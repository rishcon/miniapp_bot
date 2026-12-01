#!/usr/bin/env bash
# Обновление SPORTIQ на сервере (Docker): git pull → резервная копия при новых миграциях →
# пересборка образа → перезапуск контейнеров (миграции применяет api при старте) → проверка.
#   bash scripts/server-update.sh            # с git pull
#   bash scripts/server-update.sh --no-pull  # только пересобрать и перезапустить локальный код
# sudo не нужен: достаточно членства в группе docker.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -f deploy/docker-compose.yml)
[ "${1:-}" = "--no-pull" ] || git pull --ff-only
"${COMPOSE[@]}" build
cur=$("${COMPOSE[@]}" run --rm --no-deps -T api alembic current 2>/dev/null | awk '/^[0-9a-f]/{print $1}' | tail -1)
head=$("${COMPOSE[@]}" run --rm --no-deps -T api alembic heads 2>/dev/null | awk '/^[0-9a-f]/{print $1}' | tail -1)
if [ "$cur" != "$head" ]; then
  echo "Есть новые миграции ($cur → $head) — сначала резервная копия"
  bash "$ROOT/scripts/server-backup.sh"
fi
"${COMPOSE[@]}" up -d --remove-orphans
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8010/api/v1/health >/dev/null 2>&1 && break
  sleep 3
done
"${COMPOSE[@]}" ps
curl -fsS http://127.0.0.1:8010/api/v1/health && echo
