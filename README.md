# Doctors Reviews API

API для сбора отзывов о врачах со СберЗдоровья и ПроДокторов и анализа тональности через OpenAI-совместимый ИИ-провайдер.

[Документация OpenAPI](https://doc-reviews.ak-vps.ru/docs)

## Запуск в Docker

Нужны Docker с Linux-контейнерами (x86_64 или arm64) и Docker Compose с поддержкой `--wait-timeout`. На Windows используйте Git Bash и Docker Desktop.

```bash
git clone https://github.com/ak-flash/doctors-reviews-python.git doctors-reviews
cd doctors-reviews
cp .env.example .env
```

Настройте `.env`, заменив ключи и модель своими:

```dotenv
PORT=9000
AI_API_URL=https://openrouter.ai/api/v1
AI_API_KEY=your-provider-api-key
AI_MODEL=provider/model-name
API_AUTH_ENABLED=true
API_KEY=change-this-api-key
```

`AI_API_URL`, `AI_API_KEY` и `AI_MODEL` должны относиться к одному провайдеру. Остальные настройки — в [.env.example](.env.example). Не публикуйте `.env` и реальные ключи.

```bash
bash docker/deploy.sh
curl http://127.0.0.1:9000/health
```

API: `http://127.0.0.1:9000`, Swagger: `/docs`. Если нет доступа к Docker, используйте `sudo`.

Порт задаётся `PORT` в `.env` (1–65535, по умолчанию `9000`) для Python и Docker. Например, `PORT=9100` → `http://127.0.0.1:9100`. После изменения перезапустите сервис командой `bash docker/deploy.sh` (без Docker — `python main.py`).

Компактный образ (~1,58 ГБ на Linux x86_64) уже содержит Camoufox. Скрипт проверяет браузер и API перед перезапуском, затем ждёт `/health` до 300 секунд. Данные в `data/` и `screenshots/` не удаляются; автоматического отката нет.

Скрипт сам обновляет код из Git перед сборкой: делает `fetch` и только fast-forward. При незакоммиченных изменениях, отсутствии upstream или невозможности fast-forward деплой останавливается без изменения текущей версии.

Параметры деплоя: `bash docker/deploy.sh --help` (без обновления кода — `--skip-pull`, пересборка без кэша — `--no-cache`, таймаут — `--wait-timeout 600`).

## Обновление и управление

Из каталога проекта:

```bash
bash docker/deploy.sh
```

Если обновление кода из Git не нужно:

```bash
bash docker/deploy.sh --skip-pull
```

- Логи: `docker compose logs -f web`.
- Остановка: `docker compose down`.
- Проверка доступа к источникам: `docker compose exec web /app/venv/bin/python check_access.py`.

## API

| Метод и путь | Назначение |
| --- | --- |
| `GET /api/v1/getReviews` | Получить отзывы |
| `POST /api/v1/checkSentiment` | Определить тональность отзыва |
| `GET /health` | Проверить работоспособность |
| `GET /metrics` | Счётчики запросов, ошибок и кэша |

Параметры `getReviews`:

- `url` — ссылка на страницу врача.
- Платформа определяется автоматически по домену URL — параметр `platform` не нужен:
  - `docdoc.ru` и его поддомены, `sberhealth.ru` и его поддомены — СберЗдоровье.
  - `prodoctorov.ru` и его поддомены — ПроДокторов.
- `all_reviews` — собрать все отзывы; по умолчанию `false`, максимум задаётся `MAX_RESULT_REVIEWS` (по умолчанию 200).
- `raw` — вернуть исходный HTML страницы, полученный Camoufox, без парсинга; по умолчанию `false`. Например: `GET /api/v1/getReviews?url=https%3A%2F%2Fprodoctorov.ru%2Fdoctor%2Fa&raw=true`.

Тело запроса `checkSentiment`: `{"review": "текст отзыва"}`.

При включённой авторизации передавайте `X-API-Key: <API_KEY>` для API и `/metrics`. `/health` доступен без ключа.

По умолчанию отзывы кэшируются на 15 минут; затем сохранённые данные доступны ещё до 24 часов с обновлением в фоне. Кэш очищается при перезапуске.

При `503 source_blocked` снизьте частоту запросов или настройте прокси (`HTTPS_PROXY` / `HTTP_PROXY`) в `.env`.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

Для unit-тестов достаточно любого значения `AI_API_KEY` в `.env` или окружении.
