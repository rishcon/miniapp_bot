#!/usr/bin/env bash
# Собирает в одну папку всё, что нужно для переезда и НЕ хранится в git:
#   env/backend.env        — секреты (backend/.env)
#   data/sportiq.db        — база (онлайн-копия через sqlite3 .backup + проверка целостности)
#   data/media/            — эмблемы команд
#   data/youtube_cookies.txt, data/telegram.session — доступ к YouTube и аккаунту Telegram
#   research/              — HAR-файлы (необязательно; --no-research — без них)
# Папка закрыта правами 700: в ней секреты и доступ к аккаунтам. В git её не класть, в чат не отправлять.
#
#   bash scripts/migration-bundle.sh [папка] [--no-research]   (по умолчанию ~/sportiq-migration)
#
# В день переезда: остановить контейнеры (docker compose -f deploy/docker-compose.yml down) и запустить
# скрипт ещё раз — тогда база в папке будет последней, а бот здесь уже не работает.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${SPORTIQ_DATA:-$HOME/sportiq-data}"
OUT="$HOME/sportiq-migration"
RESEARCH=1
for a in "$@"; do
  case "$a" in
    --no-research) RESEARCH=0 ;;
    *) OUT="$a" ;;
  esac
done

[ -f "$ROOT/backend/.env" ] || { echo "Нет backend/.env"; exit 1; }
[ -f "$DATA/sportiq.db" ] || { echo "Нет базы $DATA/sportiq.db"; exit 1; }
command -v sqlite3 >/dev/null || { echo "Нужен sqlite3 (sudo apt install sqlite3)"; exit 1; }

umask 077
mkdir -p "$OUT/env" "$OUT/data"
chmod 700 "$OUT"

echo "1/4 Секреты"
cp "$ROOT/backend/.env" "$OUT/env/backend.env"
chmod 600 "$OUT/env/backend.env"

echo "2/4 База (несколько минут)"
rm -f "$OUT/data/sportiq.db" "$OUT/data/sportiq.db.part"
sqlite3 "$DATA/sportiq.db" ".timeout 60000" ".backup '$OUT/data/sportiq.db.part'"
[ "$(sqlite3 "$OUT/data/sportiq.db.part" 'PRAGMA quick_check;')" = "ok" ] || { echo "Копия базы повреждена"; exit 1; }
mv "$OUT/data/sportiq.db.part" "$OUT/data/sportiq.db"

echo "3/4 Эмблемы и доступы"
rm -rf "$OUT/data/media"
cp -a "$DATA/media" "$OUT/data/media"
for f in youtube_cookies.txt telegram.session; do
  if [ -f "$DATA/$f" ]; then cp -p "$DATA/$f" "$OUT/data/$f"; chmod 600 "$OUT/data/$f"; else echo "   (нет $f — пропущено)"; fi
done

if [ "$RESEARCH" = 1 ] && [ -d "$ROOT/research" ]; then
  echo "4/4 HAR-файлы (research/)"
  rm -rf "$OUT/research"
  cp -a "$ROOT/research" "$OUT/research"
else
  echo "4/4 HAR-файлы — пропущено"
fi

cp "$ROOT/scripts/migration-README.txt" "$OUT/README.txt"
( cd "$OUT" && find . -type f ! -name SHA256SUMS ! -path './research/*' ! -path './data/media/*' -print0 \
    | sort -z | xargs -0 sha256sum > SHA256SUMS )
date -u +"%Y-%m-%dT%H:%M:%SZ" > "$OUT/CREATED_AT"

echo
echo "Готово: $OUT ($(du -sh "$OUT" | cut -f1))"
echo "Скопировать на новый сервер, например:"
echo "  rsync -a --info=progress2 $OUT/ <пользователь>@<новый-сервер>:sportiq-migration/"
