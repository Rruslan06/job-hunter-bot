# Job Hunter Bot

Асинхронный Telegram-бот для мониторинга IT-вакансий (**Хабр Карьера**, **hh.ru**), AI-оценки их релевантности, генерации сопроводительных писем и управления откликами.

## Основные возможности

- **Сбор вакансий:**
  - Парсинг RSS-ленты Хабр Карьеры (`httpx` + `BeautifulSoup4` + `xml.etree`).
  - Мониторинг выдачи `hh.ru` через headless Chromium (`Playwright`) с блокировкой лишних ресурсов (изображения, стили, шрифты, медиа) и пре-фильтрацией по стоп-словам.
- **AI-анализ и генерация писем (GigaChat API):**
  - Скоринг совпадения вакансии с профилем кандидата (от 1 до 10) и краткое резюме в строгом JSON-формате.
  - Генерация и перегенерация персональных сопроводительных писем.
  - Защита от превышения квоты потоков (rate limit 429) через `asyncio.Lock` и механизм повторных попыток.
- **Интерактивный интерфейс в Telegram (`aiogram 3`):**
  - Лента вакансий в одном сообщении с inline-пагинацией (`⬅️` / `➡️`) и переключением вкладок (Карточка / Описание / Письмо).
  - Ручное редактирование сопроводительного письма с помощью `FSMContext`.
  - Всплывающие уведомления (`show_alert`) и автоочистка старых сообщений.
- **Интеграция с профилем hh.ru (`storage_state`):**
  - Использование сохранённой браузерной сессии без хранения паролей в коде/конфигах.
  - Синхронизация истории откликов из `hh.ru/applicant/negotiations`.
  - Автоматизированная отправка откликов с сопроводительным письмом (с проверкой на наличие обязательных анкет/тестов работодателя).
- **Хранение и планировщик:**
  - Асинхронная БД SQLite (`aiosqlite`) для исключения дублей и отслеживания статусов (`new`, `applied`, `skipped`, `rejected`).
  - Фоновый запуск проверок по расписанию (`APScheduler`).

## Стек технологий

- **Python 3.13**, **Poetry**
- **aiogram 3** (FSM, CallbackData, Router filters)
- **Playwright** (headless Chromium, `storage_state`, network route interception)
- **GigaChat API** (`gigachat`)
- **httpx**, **BeautifulSoup4**
- **aiosqlite**, **APScheduler**, **Pydantic Settings**
- **Docker**, **Docker Compose**

## Структура проекта

```text
job_hunter_bot/
├── app/
│   ├── scrapers/
│   │   ├── habr.py        # Парсер RSS Хабр Карьеры и фильтр стоп-слов
│   │   └── hh.py          # Playwright-парсер, синхронизация и отклики на hh.ru
│   ├── bot.py             # Хендлеры Telegram, FSM и inline-навигация
│   ├── config.py          # Конфигурация через Pydantic Settings (.env)
│   ├── database.py        # Асинхронная работа с SQLite (aiosqlite)
│   ├── llm_client.py      # Клиент GigaChat API, очередь запросов и промпты
│   ├── main.py            # Точка входа (бот + APScheduler)
│   └── models.py          # Dataclass-модели вакансий и результатов анализа
├── login_once.py          # Скрипт разовой авторизации для сохранения storage_state
├── pyproject.toml
├── Dockerfile
└── docker-compose.yml
```

## Быстрый старт (локально)

1. Клонируйте репозиторий и установите зависимости:
   ```bash
   git clone https://github.com/Rruslan06/job-hunter-bot.git
   cd job-hunter-bot
   poetry install
   poetry run playwright install chromium
   ```

2. Создайте файл `.env` на основе `.env.example` и заполните переменные:
   ```env
   BOT_TOKEN=your_telegram_bot_token
   ADMIN_CHAT_ID=your_telegram_user_id

   GIGACHAT_CREDENTIALS=your_gigachat_authorization_key
   GIGACHAT_SCOPE=GIGACHAT_API_PERS
   GIGACHAT_MODEL=GigaChat-2-Pro
   GIGACHAT_VERIFY_SSL=false

   CHECK_INTERVAL_MINUTES=30
   DATA_DIR=.
   ```

3. *(Опционально)* Сохраните авторизованную сессию `hh.ru` в `auth_state.json`:
   ```bash
   poetry run python login_once.py
   ```

4. Запустите бота:
   ```bash
   poetry run python -m app.main
   ```

## Запуск в Docker

1. Создайте директорию для хранения БД и файла сессии:
   ```bash
   mkdir -p data
   # При необходимости скопируйте auth_state.json в ./data/auth_state.json
   ```

2. Запустите контейнер:
   ```bash
   docker compose up -d --build
   ```