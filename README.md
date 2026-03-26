# Асинхронный сервис процессинга платежей

Реализация тестового задания на **FastAPI + Pydantic v2 + SQLAlchemy 2.0 async + PostgreSQL + RabbitMQ/FastStream + Alembic + Docker Compose**.

## Что реализовано

- `POST /api/v1/payments` — создание платежа
- `GET /api/v1/payments/{payment_id}` — получение информации о платеже
- статический API ключ в заголовке `X-API-Key`
- обязательный `Idempotency-Key` для защиты от дублей
- сохранение платежа и события в **одной транзакции** (`payments` + `outbox`)
- фоновый **outbox relay** в API сервисе
- consumer на RabbitMQ через **FastStream**
- эмуляция платежного шлюза: **2–5 сек**, **90% success / 10% failed**
- webhook уведомление о результате
- retry до **3 попыток** с **экспоненциальной задержкой**
- **DLQ** для сообщений, которые окончательно не обработались
- полностью dockerized окружение
- автотесты на `pytest`
- **100% coverage** по пакету `app/`

## Архитектура

### API

При создании платежа API:

1. валидирует `X-API-Key`
2. валидирует `Idempotency-Key`
3. создаёт запись в таблице `payments`
4. создаёт запись в таблице `outbox`
5. возвращает `202 Accepted`

### Outbox relay

Отдельный фоновый цикл внутри API процесса:

1. читает новые записи из `outbox`
2. публикует сообщение в RabbitMQ (`payments` exchange, routing key `payments.new`)
3. помечает outbox запись как `published`

Если публикация удалась, а обновление outbox не успело закоммититься, сообщение может быть опубликовано повторно. Это нормальное **at-least-once** поведение outbox, а consumer реализован идемпотентно.

### Consumer

Consumer:

1. получает событие о новом платеже
2. если платёж ещё `pending`, эмулирует работу шлюза
3. сохраняет финальный статус платежа
4. отправляет webhook
5. если обработка падает — перепубликует сообщение с увеличенным `x-attempt`
6. после 3 неудачных попыток отправляет сообщение в `payments.dlq`

## Очереди и exchange

- exchange `payments`
- queue `payments.new`
- exchange `payments.dlx`
- queue `payments.dlq`

RabbitMQ topology загружается через `definitions.json`.

## Структура проекта

```text
app/
  api/
  db/
  messaging/
  schemas/
  services/
  consumer.py
  main.py
alembic/
deploy/
  rabbitmq/
docker-compose.yml
docker-compose.test.yml
Dockerfile
requirements.txt
requirements-dev.txt
pytest.ini
.coveragerc
```

# Запуск приложения

## 1. Быстрый старт через Docker Compose

```bash
docker compose up --build
```

Сервисы:

- API: `http://localhost:8000`
- Webhook mock: `http://localhost:8002/webhooks/payment`
- RabbitMQ UI: `http://localhost:15672`
  - login: `payments`
  - password: `payments`

## 2. Применение миграций вручную

Если нужно прогнать миграции отдельно:

```bash
docker compose run --rm api alembic upgrade head
```

## 3. Healthcheck

```bash
curl http://localhost:8000/health
```

Ожидаемый ответ:

```json
{"status": "ok"}
```

---

# Примеры API

## Создание платежа

```bash
curl -X POST 'http://localhost:8000/api/v1/payments' \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: super-secret-api-key' \
  -H 'Idempotency-Key: order-100500' \
  -d '{
    "amount": "1.99",
    "currency": "RUB",
    "description": "Оплата заказа #1",
    "metadata": {
      "order_id": 1,
      "customer_id": 42
    },
    "webhook_url": "http://webhook-mock:8002/webhooks/payment"
  }'
```

Ожидаемый ответ:

```json
{
  "payment_id": "3f83e53d-8eff-4e64-b0d5-95f75497db90",
  "status": "pending",
  "created_at": "2026-03-24T10:00:00.000000Z"
}
```

> Внутри `docker compose` для webhook используйте адрес `http://webhook-mock:8002/webhooks/payment`.

## Получение платежа

```bash
curl 'http://localhost:8000/api/v1/payments/<payment_id>' \
  -H 'X-API-Key: super-secret-api-key'
```

Пример ответа:

```json
{
  "payment_id": "3f83e53d-8eff-4e64-b0d5-95f75497db90",
  "amount": "1499.99",
  "currency": "RUB",
  "description": "Оплата заказа #100500",
  "metadata": {
    "order_id": 100500,
    "customer_id": 42
  },
  "status": "succeeded",
  "webhook_url": "http://webhook-mock:8002/webhooks/payment",
  "created_at": "2026-03-24T10:00:00.000000Z",
  "processed_at": "2026-03-24T10:00:03.512000Z",
  "webhook_delivered_at": "2026-03-24T10:00:03.640000Z"
}
```

# Идемпотентность

Если повторно вызвать `POST /api/v1/payments` с тем же `Idempotency-Key`, будет возвращён уже существующий платёж, а новая запись не создастся.

# Retry и DLQ

Retry реализован на уровне consumer:

- попытка 1 → задержка `1s`
- попытка 2 → задержка `2s`
- попытка 3 → после неудачи сообщение отправляется в `payments.dlq`

# Миграции

Применяются через Alembic:

```bash
alembic upgrade head
```

---

# Тесты

## Что покрыто тестами

Тестовый набор закрывает:

- API-эндпоинты
- авторизацию по `X-API-Key`
- проверку `Idempotency-Key`
- сервис создания платежа
- идемпотентность и обработку `IntegrityError`
- consumer happy-path
- retry / DLQ / nack сценарии
- outbox relay
- webhook sender
- healthcheck
- webhook mock
- topology RabbitMQ
- миграцию Alembic

## Результат покрытия

Локальный прогон тестов даёт:

```text
44 passed
TOTAL 100%
```

## Запуск тестов локально

### 1. Установить зависимости

```bash
python -m venv env
source env/bin/activate
pip install -r requirements-dev.txt
```

Для Windows PowerShell:

```powershell
python -m venv env
env\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

### 2. Запустить тесты

```bash
pytest
```

### 3. Запустить тесты с coverage

```bash
pytest --cov=app --cov-report=term-missing --cov-report=html
```

После этого HTML-отчёт будет доступен в каталоге:

```text
htmlcov/index.html
```

## Запуск тестов в Docker

```bash
docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests
```

Этот сценарий:

1. собирает контейнер проекта
2. устанавливает `requirements-dev.txt`
3. запускает `pytest`
4. завершает compose с кодом возврата тестов

## Запуск тестов по всем тестовым файлам

```bash
pytest -q
```

# Локальная разработка без Docker

## 1. Поднять PostgreSQL и RabbitMQ

Можно использовать системные сервисы или Docker только для инфраструктуры:

```bash
docker compose up -d postgres rabbitmq
```

## 2. Создать `.env`

Пример можно взять из `.env.example`.

## 3. Установить зависимости

```bash
pip install -r requirements.txt
```

## 4. Применить миграции

```bash
alembic upgrade head
```

## 5. Запустить API

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## 6. Запустить consumer

```bash
faststream run app.consumer:app
```

## 7. Запустить webhook mock

```bash
uvicorn app.webhook_mock:app --reload --host 0.0.0.0 --port 8002
```

---

# Деплой проекта

Ниже описан deployment на Linux с Docker Compose.

## Минимальные требования к серверу

- Linux-сервер с доступом по SSH
- Docker Engine
- Docker Compose Plugin
- открытый порт `8000` для API
- достаточно диска для volume PostgreSQL и RabbitMQ

## Рекомендуемая структура на сервере

```text
/opt/payment-service/
  .env.prod
  docker-compose.prod.yml
  project files...
```

## 1. Скопировать проект на сервер

```bash
git clone <your-repo-url> /opt/payment-service
cd /opt/payment-service
```

Если репозиторий не используется, можно скопировать архив проекта и распаковать его ручную.

## 2. Подготовить production env

```bash
cp .env.prod.example .env.prod
```

Обязательно поменяйте:

- `API_KEY`
- пароль PostgreSQL
- пароль RabbitMQ
- все дефолтные секреты

Пример `.env.prod`:

```env
APP_NAME=payment-processing-service
API_KEY=super-secret-api-key
DATABASE_URL=postgresql+asyncpg://payments:strong-postgres-password@postgres:5432/payments
RABBITMQ_URL=amqp://payments:strong-rabbit-password@rabbitmq:5672/
RABBITMQ_DEFAULT_PASS=strong-rabbit-password
OUTBOX_POLL_INTERVAL_SECONDS=1.0
OUTBOX_BATCH_SIZE=100
PROCESSING_RETRY_MAX_ATTEMPTS=3
PROCESSING_RETRY_BASE_DELAY_SECONDS=1.0
PAYMENTS_EXCHANGE_NAME=payments
PAYMENTS_QUEUE_NAME=payments.new
PAYMENTS_DLX_EXCHANGE_NAME=payments.dlx
PAYMENTS_DLQ_QUEUE_NAME=payments.dlq
PAYMENTS_DLQ_ROUTING_KEY=payments.failed
POSTGRES_PASSWORD=strong-postgres-password
RABBITMQ_PASSWORD=strong-rabbit-password
```

> `POSTGRES_PASSWORD` и `RABBITMQ_PASSWORD` используются в `deploy/docker-compose.prod.ml` для инфраструктурных контейнеров.

## 3. Запустить production compose

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d --build
```

## 4. Проверить статус контейнеров

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod ps
```

## 5. Проверить API

```bash
curl http://<server-ip>:8000/health
```

## 6. Посмотреть логи

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod logs -f api
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod logs -f consumer
```

## 7. Перекатить новую версию

```bash
git pull
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d --build
```

## 8. Остановить сервис

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod down
```

Если нужно остановить сервис **без удаления данных**, не удаляйте volume PostgreSQL и abbitMQ.

## 9. Бэкап PostgreSQL

Пример резервного копирования:

```bash
docker exec -t $(docker ps --filter name=postgres --format '{{.ID}}') \
  pg_dump -U payments payments > payments_backup.sql
```

# Полезные команды

## Полный локальный цикл

```bash
docker compose up --build
```

## Остановить окружение

```bash
docker compose down
```

## Остановить окружение с удалением volume

```bash
docker compose down -v
```

## Пересобрать контейнеры

```bash
docker compose build --no-cache
```

## Повторно прогнать миграции

```bash
docker compose run --rm api alembic upgrade head
```