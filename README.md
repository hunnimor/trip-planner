# Маршрут

Мультиагентный AI-помощник для планирования поездок и подбора отелей. Пользователь описывает поездку, а приложение уточняет параметры и предлагает варианты с транспортом туда и обратно, жильём, программой по дням и общей сметой.

## Запуск

```sh
poetry install
poetry run uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Интерфейс открывается на `http://127.0.0.1:8000`. Swagger доступен по `/docs`. Для запуска с демонстрационным каталогом достаточно `docker compose -f infrastructure/docker-compose.yml up --build`.

## Модели

Скопируйте `.env.example` в `.env` и задайте `DEEPSEEK_API_KEY`. DeepSeek использует OpenAI-совместимый Chat Completions API. Активная модель и режим меняются в меню **Настройки** и запоминаются в браузере. Серверный ключ хранится в локальном `.env`.

Для ещё одного OpenAI-совместимого сервиса задайте `OPENAI_COMPAT_BASE_URL`, `OPENAI_COMPAT_API_KEY` и список `OPENAI_COMPAT_MODELS` через запятую. Адаптер Ollama использует `OLLAMA_BASE_URL` и `OLLAMA_MODELS`. Для Transformers установите `poetry install -E huggingface` и укажите `HF_MODELS`. Режим **Проверка маршрута** работает локально и использует свои правила.

## Каталог и RAG

В планировщике можно выбрать **Россию** или **Китай**. Российский учебный каталог доступен сразу после запуска и включает маршруты Москва ↔ Казань и Москва ↔ Санкт-Петербург со сметой в рублях. Китайские маршруты рассчитываются в юанях. В учебном каталоге цены, расписания и отели иллюстративны. Подробнее см. [описание регионов и данных](docs/regions.md).

Скачайте английский ZIP из каталога ChinaTravel-Sandbox и импортируйте его. Параметр `--aliases` добавляет китайские названия из второго архива.

```sh
poetry run python -m scripts.import_catalog \
  --archive ~/Downloads/ChinaTravel_sandbox_en.zip \
  --aliases ~/Downloads/ChinaTravel_sandbox_zh.zip
```

Повторный импорт заменяет снимок с теми же идентификаторами. Импортированный каталог хранится в `data/catalog.json`. Данные ChinaTravel опубликованы под CC BY 4.0 авторами Jie-Jing Shao и соавторами. [Каталог](https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel-Sandbox) · [Статья](https://sh-jj.github.io/ChinaTravel/)

По умолчанию локальный поиск объединяет лексический BM25 и косинусное сходство символьных векторов. Для семантического поиска установите `poetry install -E semantic` и задайте `EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Чтобы хранить эмбеддинги в Qdrant, задайте `QDRANT_URL` и запустите Qdrant. В Compose за это отвечает профиль `semantic`; сборке потребуется `POETRY_EXTRAS=semantic`, контейнеру приложения — `QDRANT_URL=http://qdrant:6333`.

## Проверка

```sh
poetry run pytest
```

Архитектура и текущие решения описаны в [docs/architecture.md](docs/architecture.md). Ход работ — в [docs/week-1.md](docs/week-1.md). Состояние требований — в [docs/requirements.md](docs/requirements.md).
