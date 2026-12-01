FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# Зависимости — отдельным слоем: при изменении только кода пересборка занимает секунды
COPY requirements.lock ./
RUN pip install -r requirements.lock

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

# Непривилегированный пользователь (uid 1000 — владелец данных на сервере); состояние — в томе /data
RUN useradd --create-home --uid 1000 sportiq && mkdir -p /data && chown sportiq /data
USER sportiq

ENV DATABASE_URL=sqlite:////data/sportiq.db MEDIA_DIR=/data/media
EXPOSE 8000
# Миграции — при старте API; каталог (seed-catalog) — вручную при первой установке,
# иначе он перезаписывал бы настройки турниров при каждом запуске
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'"]
