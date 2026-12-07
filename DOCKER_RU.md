# Запуск ShareDoc через Docker (Windows 11)

## Требования

- Docker Desktop с включённым WSL 2 backend;
- Docker Compose v2 (команда `docker compose`);
- свободные порты `8000` и `5432`.

## Первый запуск

Откройте PowerShell в корневой папке проекта (там, где находится `docker-compose.yml`) и выполните:

```powershell
Copy-Item .env.example .env
```

Откройте `.env` и обязательно замените `JWT_SECRET_KEY` на длинную случайную строку. Для локального тестирования можно оставить остальные параметры из примера.

Соберите образы и запустите приложение:

```powershell
docker compose up --build -d
```

Откройте в браузере: <http://localhost:8000>

При первом старте контейнер приложения дождётся готовности PostgreSQL, применит миграции Alembic и запустит FastAPI.

## Полезные команды

```powershell
# Посмотреть состояние контейнеров
docker compose ps

# Смотреть логи приложения
docker compose logs -f app

# Смотреть логи PostgreSQL
docker compose logs -f db

# Остановить контейнеры, сохранив данные
docker compose down

# Пересобрать приложение после изменения исходников
docker compose up --build -d
```

## Данные и резервная копия

- Загруженные документы хранятся в папке `documents` на компьютере и подключены к контейнеру как volume.
- Данные PostgreSQL хранятся в Docker volume `postgres_data`.
- `docker compose down` не удаляет эти данные.
- **Не используйте `docker compose down -v`, если хотите сохранить базу данных**: ключ `-v` удалит volume PostgreSQL.

## Если порт занят

Измените левую часть `8000:8000` в секции `app.ports` или `POSTGRES_PORT` в `.env` для порта PostgreSQL на компьютере. Внутренний порт PostgreSQL между контейнерами остаётся `5432`.

## Остановка

```powershell
docker compose down
```

Приложение использует CDN для загрузки библиотеки предпросмотра DOCX, поэтому браузеру нужен доступ к интернету для отображения документов.
