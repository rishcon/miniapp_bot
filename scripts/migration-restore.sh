#!/usr/bin/env bash
# На НОВОМ сервере: раскладывает папку переезда (scripts/migration-bundle.sh) по местам.
#   bash scripts/migration-restore.sh [папка]   (по умолчанию ~/sportiq-migration)
# Ничего не перезаписывает: если backend/.env или база уже есть — остановится.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${1:-$HOME/sportiq-migration}"
DATA="${SPORTIQ_DATA:-$HOME/sportiq-data}"

[ -f "$SRC/env/backend.env" ] && [ -f "$SRC/data/sportiq.db" ] || { echo "В $SRC нет env/backend.env или data/sportiq.db"; exit 1; }
[ -e "$ROOT/backend/.env" ] && { echo "backend/.env уже есть — не перезаписываю"; exit 1; }
[ -e "$DATA/sportiq.db" ] && { echo "$DATA/sportiq.db уже есть — не перезаписываю"; exit 1; }

echo "Проверка файлов (SHA256)"
( cd "$SRC" && sha256sum --quiet -c SHA256SUMS ) || { echo "Файлы повреждены при копировании"; exit 1; }

umask 077
cp "$SRC/env/backend.env" "$ROOT/backend/.env"
chmod 600 "$ROOT/backend/.env"

mkdir -p "$DATA"
chmod 700 "$DATA"
cp -a "$SRC/data/." "$DATA/"
chmod 600 "$DATA"/*.txt "$DATA"/*.session 2>/dev/null || true

if [ -d "$SRC/research" ] && [ ! -e "$ROOT/research" ]; then
  cp -a "$SRC/research" "$ROOT/research"
fi
mkdir -p "$ROOT/research"

# В контейнере программа работает от пользователя с uid 1000 — ему нужен доступ к данным.
if [ "$(id -u)" != "1000" ]; then
  echo
  echo "ВНИМАНИЕ: ваш uid $(id -u), а контейнерам нужен владелец uid 1000. Выполните:"
  echo "  sudo chown -R 1000:1000 $DATA"
fi

cat <<EOF

Разложено:
  backend/.env          ← секреты
  $DATA  ← база, эмблемы, cookie YouTube, сессия Telegram

Дальше — см. README.txt в папке переезда (шаги 4–8): поменять адрес в backend/.env,
настроить Caddy, запустить Docker, включить ежедневные копии.
EOF
