FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

# Непривилегированный пользователь; БД SQLite — в томе /data
RUN useradd --create-home --uid 1000 sportiq && mkdir -p /data && chown sportiq /data
USER sportiq

ENV DATABASE_URL=sqlite:////data/sportiq.db
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && python -m app.cli seed-catalog && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
