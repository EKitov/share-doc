FROM node:22-alpine AS editor-build

WORKDIR /editor
COPY package.json package-lock.json ./
RUN npm ci
COPY frontend ./frontend
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Копируем метаданные пакета, исходный код и миграции
COPY pyproject.toml alembic.ini ./
COPY alembic ./alembic
COPY src ./src
COPY --from=editor-build /editor/src/share_doc/static/js/collaboration.bundle.js ./src/share_doc/static/js/

# Устанавливаем пакет и зависимости
RUN pip install --upgrade pip && \
    pip install . && \
    mkdir -p /app/documents

EXPOSE 8000

# При старте контейнера накатываем миграции и запускаем сервер FastAPI
CMD ["sh", "-c", "alembic upgrade head && uvicorn share_doc.main:app --host 0.0.0.0 --port 8000"]
