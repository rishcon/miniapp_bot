# Сборка из корня репозитория: docker build -f backend/Dockerfile .
# 1) Mini App (React/Vite) → статические файлы; 2) backend (FastAPI) отдаёт их с корня того же адреса.

FROM node:22-slim AS frontend
WORKDIR /fe
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.ts tsconfig.json ./
COPY src ./src
COPY public ./public
# Пустой адрес API — запросы на тот же сервер, что отдал страницу
ARG VITE_API_BASE_URL=""
ENV VITE_DATA_MODE=fastapi VITE_BASE=/ VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run lint && npm test && npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# Зависимости — отдельным слоем: при изменении только кода пересборка занимает секунды
COPY backend/requirements.lock ./
RUN pip install -r requirements.lock

# node — движок JavaScript для yt-dlp (без него YouTube не отдаёт сведения о ролике и субтитры)
COPY --from=frontend /usr/local/bin/node /usr/local/bin/node
RUN node --version

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/app ./app
COPY --from=frontend /fe/dist ./frontend

# Непривилегированный пользователь (uid 1000 — владелец данных на сервере); состояние — в томе /data
RUN useradd --create-home --uid 1000 sportiq && mkdir -p /data && chown sportiq /data
USER sportiq

ENV DATABASE_URL=sqlite:////data/sportiq.db MEDIA_DIR=/data/media FRONTEND_DIR=/app/frontend
EXPOSE 8000
# Миграции — при старте API; каталог (seed-catalog) — вручную при первой установке,
# иначе он перезаписывал бы настройки турниров при каждом запуске
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'"]
