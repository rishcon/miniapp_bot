#!/usr/bin/env bash
# Ежедневная резервная копия рабочей SQLite (онлайн, через sqlite3 .backup) + проверка целостности.
# Хранятся последние KEEP копий. Запускается таймером sportiq-backup.timer.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DB="${SPORTIQ_DB:-${SPORTIQ_DATA:-$HOME/sportiq-data}/sportiq.db}"  # Docker: данные в ~/sportiq-data
DEST="${SPORTIQ_BACKUP_DIR:-$HOME/sportiq-backups}"
KEEP="${KEEP:-7}"
mkdir -p "$DEST"
OUT="$DEST/sportiq-$(date +%Y%m%d-%H%M%S).db"
sqlite3 "$DB" ".timeout 60000" ".backup '$OUT.part'"
[ "$(sqlite3 "$OUT.part" 'PRAGMA quick_check;')" = "ok" ] || { echo "Копия повреждена: $OUT.part"; exit 1; }
mv "$OUT.part" "$OUT"
echo "Копия: $OUT ($(du -h "$OUT" | cut -f1))"
ls -1t "$DEST"/sportiq-*.db | tail -n +"$((KEEP + 1))" | xargs -r rm -f
