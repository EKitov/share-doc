# Архитектурный проект и технические решения (DESIGN.md)

**Проект:** ShareDoc — веб-приложение для совместной работы над документами `.docx` с ролевой матрицей доступа и отслеживанием присутствия в реальном времени.

---

## 1. Выбор технологического стека и библиотек

При проектировании системы рассматривались современные инструменты экосистемы Python. Ниже приведено обоснование выбора каждой библиотеки в сравнении с альтернативами.

### 1.1. Веб-фреймворк и валидация данных

| Компонент | Выбранное решение | Рассмотренные альтернативы | Обоснование выбора |
| :--- | :--- | :--- | :--- |
| **HTTP / API фреймворк** | **FastAPI** | Django / DRF, Flask, Litestar | Нативная асинхронность (`ASGI`), автоматическая генерация OpenAPI (Swagger) схем, встроенная инъекция зависимостей (`Depends`), идеальная готовность к подключению `WebSockets` на этапе реалтайм-синхронизации. В отличие от Django, не навязывает синхронный ORM; в отличие от Flask, поддерживает async и строгую типизацию из коробки; в отличие от Litestar, обладает более широкой экосистемой и поддержкой в IDE. |
| **Валидация и настройки** | **Pydantic v2 + pydantic-settings** | Marshmallow, dataclasses, attrs | Ядро валидации на Rust (`pydantic-core`), высокая производительность, строгая интеграция с `mypy`, декларативная загрузка конфигурации из `.env` и переменных окружения Docker. |
| **ASGI-сервер** | **Uvicorn** | Hypercorn, Gunicorn (sync) | Стандартный высокопроизводительный ASGI-сервер на базе `uvloop`/`httptools` с минимальными накладными расходами. |

### 1.2. Работа с базой данных и миграциями

| Компонент | Выбранное решение | Рассмотренные альтернативы | Обоснование выбора |
| :--- | :--- | :--- | :--- |
| **СУБД** | **PostgreSQL 16** | SQLite, MySQL, MongoDB | Строгая транзакционность (ACID), поддержка каскадных внешних ключей (`ON DELETE CASCADE` / `SET NULL`), высокая конкурентность при одновременном обновлении статусов присутствия (`is_editing_now`). |
| **ORM и драйвер** | **SQLAlchemy 2.0 (Async) + asyncpg** | Tortoise ORM, SQLModel, Peewee, psycopg2 | Новый типизированный синтаксис `Mapped[T]` и `mapped_column` в SQLAlchemy 2.0 обеспечивает 100% совместимость со строгим режимом `mypy`. Драйвер `asyncpg` работает по бинарному протоколу PostgreSQL и демонстрирует наивысшую скорость среди всех Python-драйверов. |
| **Миграции схемы БД** | **Alembic (async template)** | Ручные SQL-скрипты, Django Migrations | Автоматическая генерация ревизий по метаданным `Base.metadata`, поддержка сидинга справочника ролей (`owner`, `editor`, `viewer`) и идемпотентное применение миграций при старте Docker-контейнера. |

### 1.3. Обработка `.docx`, безопасность и тестирование

| Компонент | Выбранное решение | Рассмотренные альтернативы | Обоснование выбора |
| :--- | :--- | :--- | :--- |
| **Парсинг и запись `.docx`** | **python-docx + docx-preview (JS)** | LibreOffice Headless, Mammoth.js, Pandoc | Отказ от серверного LibreOffice (~800 МБ) позволил сохранить Docker-образ лёгким (~50 МБ зависимостей) и обеспечить одинаковый запуск на Windows и Linux. `docx-preview` рендерит реальные страницы А4 и стили Word в браузере, а `python-docx` в связке с `difflib` точечно модифицирует XML-структуру на сервере. |
| **Аутентификация и хеширование** | **PyJWT + bcrypt** | passlib, python-jose | Библиотеки `passlib` и `python-jose` устарели и вызывают конфликты на Python 3.10–3.12. Прямое использование `bcrypt` (с криптостойкой солью) и `PyJWT` (с хранением токена в `HttpOnly` cookie и поддержкой `Bearer`-заголовка) гарантирует защиту от XSS и отсутствие устаревших зависимостей. |
| **Тестирование и качество** | **Pytest + Testcontainers + Ruff + Mypy** | unittest, flake8 + black + isort, sqlite-in-memory | `Testcontainers` поднимает реальный PostgreSQL 16 в Docker во время интеграционных тестов (исключая расхождения между SQLite и Postgres). `Ruff` заменяет сразу 5 линтеров (`flake8`, `isort`, `pydocstyle`, `flake8-bugbear`, `flake8-print`) и работает за миллисекунды. |

---

## 2. Выбор архитектурного стиля

Для приложения выбрана **многослойная чистая архитектура (Layered Clean Architecture)** с разделением ответственности между транспортным слоем (HTTP/HTML), слоем бизнес-логики (Services) и слоем данных (ORM/Filesystem), дополненная элементами **Event-Driven аудита** (автоматическая генерация событий-уведомлений при мутациях матрицы доступа).

### Почему выбран этот стиль, а не альтернативы:
* **Против монолитного MVC / Transaction Script в роутерах:** смешивание SQL-запросов, файловых операций и HTTP-ответов внутри эндпоинтов FastAPI усложняет модульное тестирование и приводит к дублированию проверок прав доступа.
* **Против избыточного CQRS и полной Гексагональной архитектуры с портами/адаптерами на каждый чих:** в рамках командного проекта излишнее количество абстрактных интерфейсов замедляет разработку. Выделение чёткого сервисного слоя (`services/auth.py`, `services/document.py`, `services/docx_parser.py`, `services/notification.py`) и слоя доменных исключений (`core/exceptions.py`) даёт все преимущества слабой связности без лишнего шаблонного кода.

### Диаграмма компонентов и слоёв системы (Mermaid)

```mermaid
graph TD
    subgraph Client ["Клиентский уровень (Браузер)"]
        UI_Auth["Страница входа/регистрации (auth.html / auth.js)"]
        UI_Work["Рабочее пространство и поиск (index.html / main.js)"]
        UI_Modal["Модальные окна доступа (access_modal.js)"]
        UI_Read["Читалка и редактор Word (reader.html / reader.js / docx-preview)"]
    end

    subgraph API ["Транспортный слой (FastAPI Routers & Dependencies)"]
        R_Pages["HTML Router (api/pages.py)"]
        R_Auth["Auth API (api/auth.py)"]
        R_Docs["Documents & Access API (api/documents.py)"]
        R_Notif["Notifications API (api/notifications.py)"]
        Deps["Auth Dependencies (api/deps.py)"]
    end

    subgraph Services ["Слой бизнес-логики (Services & Domain)"]
        S_Auth["Auth Service (services/auth.py)"]
        S_Doc["Document & RBAC Service (services/document.py)"]
        S_Parser["DOCX Parser & Diff Engine (services/docx_parser.py)"]
        S_Notif["Notification Service (services/notification.py)"]
        Sec["Security: bcrypt, JWT, Avatar Colors (core/security.py)"]
    end

    subgraph Storage ["Слой хранения данных"]
        DB[("PostgreSQL 16 (SQLAlchemy 2.0 Async)")]
        FS[("Файловое хранилище (documents/user{id}/*.docx)")]
    end

    Client --> API
    R_Pages --> Deps
    R_Auth --> Deps
    R_Docs --> Deps
    R_Notif --> Deps

    R_Auth --> S_Auth
    R_Docs --> S_Doc
    R_Docs --> S_Parser
    R_Notif --> S_Notif
    R_Pages --> S_Doc

    S_Auth --> Sec
    S_Doc --> S_Notif
    S_Doc --> S_Parser
    S_Auth --> DB
    S_Doc --> DB
    S_Notif --> DB
    S_Doc --> FS
    S_Parser --> FS
```

---

## 3. Ключевые алгоритмы и инженерные решения

### 3.1. Инкрементальное сохранение текста в `.docx` с сохранением стилей Word
**Проблема:** полная перезапись `.docx` из HTML уничтожает оригинальные шрифты, темы, поля страницы, встроенные изображения (`<w:drawing>`), разрывы страниц и форматирование таблиц.
**Алгоритм (`apply_text_changes_to_docx` в `services/docx_parser.py`):**
1. Исходный файл считывается в буфер `io.BytesIO` (чтобы избежать блокировки файлового дескриптора ОС Windows при перезаписи того же файла).
2. **Обновление таблиц с учётом объединённых ячеек:** в `python-docx` горизонтально объединённые ячейки дублируют ссылку на один XML-узел `_tc`. Алгоритм выполняет дедупликацию ячеек строки по `id(cell._tc)`, приводя их во взаимно-однозначное соответствие с `<td>` в DOM, и обновляет только те ячейки, текст которых изменился.
3. **Дифференциальное обновление абзацев (`difflib.SequenceMatcher`):**
   * Вычисляются опкоды различий (`equal`, `replace`, `insert`, `delete`) между списком исходных абзацев `.docx` и списком абзацев из редактора.
   * **Обратный проход (`reversed(matcher.get_opcodes())`):** операции применяются с конца документа к началу, чтобы вставка или удаление XML-узлов `<w:p>` не сдвигали индексы ещё не обработанных абзацев.
   * Узлы со статусом `equal` **не затрагиваются вообще** (сохраняются байт-в-байт).
   * При `replace` текст записывается в первый `run` (`runs[0].text = cleaned`), что сохраняет как стиль абзаца (`Heading`, отступы), так и символьное форматирование (`<w:rPr>`: шрифт, кегль, цвет, начертание).
   * При `delete` проверяется наличие защищённых XML-тегов (`drawing`, `pict`, `sectPr`) через XPath: если в абзаце есть иллюстрация или разрыв секции, удаляется только текст, а не сам узел.

### 3.2. Гибридный алгоритм отслеживания активных пользователей в файле (`Presence Tracking`)
**Проблема:** необходимо точно показывать список пользователей, работающих над файлом прямо сейчас, и снимать этот статус при: 1) нажатии кнопки «Закрыть», 2) закрытии вкладки/браузера, 3) выходе из аккаунта, 4) внезапном выключении ПК или обрыве сети.
**Алгоритм:**
1. При открытии читалки вызывается `mark_document_active`, устанавливающий `is_editing_now = True` и `last_active_at = now(UTC)`.
2. Каждые **15 секунд** клиент отправляет фоновый `POST /api/documents/{id}/heartbeat`, продлевая `last_active_at`.
3. При закрытии вкладки или браузера срабатывает обработчик `pagehide`/`beforeunload`, отправляющий неблокирующий `navigator.sendBeacon('/api/documents/{id}/close')`.
4. При вызове `/api/auth/logout` выполняется массовый сброс `is_editing_now = False` по всем документам пользователя.
5. **Защита от выключения питания (TTL Cleanup):** если устройство выключилось аварийно и `sendBeacon` не ушёл, при любом запросе списка документов функция `cleanup_stale_presence` автоматически сбрасывает `is_editing_now = False` у всех записей, чей `last_active_at` старше порога `presence_timeout_seconds` (**45 секунд**).

### 3.3. Атомарная передача прав владельца с физическим перемещением файла
При передаче владения документом от пользователя $A$ к пользователю $B$:
1. Вычисляется уникальный путь в целевом каталоге `documents/user{B_id}/` (с автоматической нумерацией `(1)`, `(2)` при совпадении имён).
2. Файл физически перемещается через `shutil.move`.
3. В единой транзакции БД: обновляется `Document.file_path`, роль пользователя $A$ понижается до `editor`, роль пользователя $B$ повышается до `owner` (все остальные участники сохраняют свои роли), создаётся запись в `notifications`.
4. **Компенсирующее действие при сбое:** если транзакция БД завершается ошибкой, блок `except` автоматически возвращает файл на прежний путь на диске и выполняет `session.rollback()`, гарантируя консистентность между ФС и PostgreSQL.

### 3.4. Генерация SVG-превью первой страницы и цветовых аватаров
* **SVG-миниатюра (`/api/documents/{id}/thumbnail`):** парсер извлекает первые 15 строк и заголовков первой страницы `.docx`, экранирует спецсимволы через `html.escape` и формирует векторное изображение листа А4 (`image/svg+xml`). Это работает за `< 5 мс` и не требует сторонних рендереров.
* **Цветовые аватары (`LETTER_AVATAR_COLORS`):** никнейм валидируется регулярным выражением `^[A-Za-z][A-Za-z0-9_]{2,31}$`. Первая латинская буква (`A–Z`) детерминированно отображается в палитру из 26 высококонтрастных цветов.

---

## 4. Проектирование моделей данных и интерфейсов

### 4.1. ER-диаграмма базы данных (Mermaid)

```mermaid
erDiagram
    USERS ||--o{ DOCUMENT_ACCESS : "has access"
    USERS ||--o{ NOTIFICATIONS : "receives (recipient_id)"
    USERS ||--o{ NOTIFICATIONS : "triggers (actor_id)"
    DOCUMENTS ||--o{ DOCUMENT_ACCESS : "controlled by"
    DOCUMENTS ||--o{ NOTIFICATIONS : "referenced in"
    ROLES ||--o{ DOCUMENT_ACCESS : "defines role"
    ROLES ||--o{ NOTIFICATIONS : "assigned role"

    USERS {
        int id PK
        string username UK "Латиница, индекс"
        string email UK "Индекс"
        string full_name
        string hashed_password "bcrypt hash"
        datetime created_at
    }

    DOCUMENTS {
        int id PK
        string file_path UK "POSIX путь: documents/user{id}/file.docx"
        string title "Индекс"
        datetime created_at
        datetime updated_at
    }

    ROLES {
        int id PK
        string name UK "owner | editor | viewer"
    }

    DOCUMENT_ACCESS {
        int id PK
        int user_id FK
        int document_id FK
        int role_id FK
        boolean is_editing_now "Работает ли сейчас"
        datetime last_active_at "Время последнего heartbeat"
    }

    NOTIFICATIONS {
        int id PK
        int recipient_id FK "ON DELETE CASCADE"
        int actor_id FK "ON DELETE SET NULL"
        int document_id FK "ON DELETE SET NULL"
        int role_id FK "ON DELETE SET NULL"
        string event_type "access_granted | role_changed | access_revoked"
        boolean is_read
        datetime created_at
    }
```

### 4.2. Диаграмма последовательности: Редактирование и передача владения (Mermaid)

```mermaid
sequenceDiagram
    actor Owner as Владелец (User A)
    actor Collab as Редактор (User B)
    participant API as FastAPI / Services
    participant FS as Файловая система
    participant DB as PostgreSQL

    Owner->>API: POST /api/documents/upload (file.docx <= 10MB)
    API->>FS: Сохранение в documents/user1/file.docx
    API->>DB: INSERT Document + DocumentAccess(role='owner')
    API-->>Owner: 201 Created

    Owner->>API: POST /api/documents/{id}/access (user_b, role='editor')
    API->>DB: INSERT DocumentAccess + Notification(access_granted)
    API-->>Owner: 200 OK (обновлённый список доступа)

    Collab->>API: PUT /api/documents/{id}/save (paragraphs, tables)
    API->>FS: Инкрементальное обновление XML (SequenceMatcher)
    API->>DB: UPDATE Document.updated_at, last_active_at
    API-->>Collab: 200 OK

    Owner->>API: POST /api/documents/{id}/transfer-ownership (target=User B)
    API->>FS: shutil.move(documents/user1/... -> documents/user2/...)
    API->>DB: UPDATE roles (User A -> editor, User B -> owner) + Notification
    API-->>Owner: 204 No Content
```

### 4.3. Матрица ролевого доступа (RBAC)

| Операция / Интерфейс | Владелец (`owner`) | Редактор (`editor`) | Зритель (`viewer`) |
| :--- | :---: | :---: | :---: |
| Просмотр документа со стилями и страницами | ✅ | ✅ | ✅ |
| Выделение и копирование текста (`Ctrl+C`, ПКМ) | ✅ | ✅ | ❌ *(блокировка CSS + JS)* |
| Редактирование текста и таблиц | ✅ | ✅ | ❌ |
| Сохранение в текущий файл (`PUT /save`) | ✅ | ✅ | ❌ (`403 Forbidden`) |
| Сохранение копии с выбором наследования прав (`POST /save-as`) | ✅ | ❌ (`403`) | ❌ (`403`) |
| Скачивание оригинального `.docx` (`GET /download`) | ✅ | ❌ (`403`) | ❌ (`403`) |
| Управление доступом, ролями и передача владения | ✅ | ❌ (`403`) | ❌ (`403`) |
| Удаление файла (`DELETE /api/documents/{id}`) | ✅ | ❌ (`403`) | ❌ (`403`) |

---

## 5. Стратегия тестирования и метрики качества

1. **Пирамида тестирования (`tests/`):**
   * **Unit-тесты (`tests/test_unit.py`):** проверяют чистую бизнес-логику в изоляции — хеширование паролей `bcrypt`, выпуск и валидацию JWT, параметризованную проверку латинских логинов и санитизацию имён файлов (`@pytest.mark.parametrize`), генерацию SVG-превью и алгоритм дифференциального сохранения `.docx`.
   * **Интеграционные тесты (`tests/test_integration.py` + `tests/conftest.py`):** используют **`testcontainers`** (`PostgresContainer("postgres:16-alpine")`) для запуска реальной СУБД PostgreSQL и `httpx.AsyncClient` (`ASGITransport`) для сквозного тестирования всех HTTP-эндпоинтов, кук, ролевых запретов (`401`, `403`, `409`, `413`) и файловых операций во временном хранилище `tmp_path`.
   * **Фабрики фикстур и мокирование:** применяются фабрики `docx_bytes_factory` (генерация валидных `.docx` в памяти) и `user_payload_factory`, а также `monkeypatch` и `unittest.mock.patch` для имитации превышения лимита в 10 МБ и истечения срока действия JWT.
2. **Метрики качества и CI/CD (`.github/workflows/ci.yml`):**
   * **Покрытие кода (`pytest-cov`):** установлен жёсткий порог `--cov-fail-under=80` с отслеживанием асинхронных переключений `concurrency = ["greenlet", "thread"]`. Фактическое покрытие составляет **~84.5%**.
   * **Статический анализ и типизация:** `ruff check src tests` (правила `E`, `F`, `I`, `N`, `UP`, `B`, `D` — Google-style docstrings, `T20` — запрет сырых `print()`) и `mypy src` (`disallow_untyped_defs = true`).
   * **Непрерывная интеграция (GitHub Actions):** автоматическая проверка линтерами на матрице Python `3.10` и `3.12`, проверка миграций `alembic upgrade head` на чистом Postgres, прогон тестов и тестовая сборка `Dockerfile`.
