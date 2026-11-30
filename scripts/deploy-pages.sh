#!/usr/bin/env bash
# Публикация сборки в ветку gh-pages (GitHub Pages → Deploy from branch).
# Используется локально, пока GitHub Actions недоступны.
set -euo pipefail

cd "$(dirname "$0")/.."
REPO_URL="$(git remote get-url origin)"
REPO_NAME="$(basename -s .git "$REPO_URL")"

npm run lint
npm test
# MSYS_NO_PATHCONV: не даёт Git Bash на Windows превратить /repo/ в путь C:\...
MSYS_NO_PATHCONV=1 VITE_BASE="/${REPO_NAME}/" npm run build

cd dist
touch .nojekyll
# Текущий адрес сервера: приложение перечитывает его при запуске в обход кеша (старые страницы в кеше
# клиентов Telegram находят новый туннель). Без сервера (демо-сборка) файла нет.
if [ -n "${VITE_API_BASE_URL:-}" ] && [ "${VITE_DATA_MODE:-}" = "fastapi" ]; then
  printf '{"apiBaseUrl": "%s", "publishedAt": "%s"}\n' "$VITE_API_BASE_URL" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > api.json
fi
rm -rf .git
git init -q -b gh-pages
git add -A
git -c user.name="$(git -C .. config user.name)" -c user.email="$(git -C .. config user.email)" \
  commit -qm "Publish $(git -C .. rev-parse --short HEAD)"
git push -f "$REPO_URL" gh-pages
rm -rf .git
echo "Опубликовано: https://$(echo "$REPO_URL" | sed -E 's#.*github.com[:/]([^/]+)/.*#\1#').github.io/${REPO_NAME}/"
