# TripAI

TripAI строит пешие маршруты на два или три дня по Шанхаю, Нанкину, Сучжоу и Ханчжоу. Пользователь описывает интересы, задаёт бюджет и время начала дня. Приложение подбирает места из TripTailor, проверяет часы работы и переходы, показывает смету, расписание и карту. Правки агента можно посмотреть и подтвердить в чате.

![Форма планирования TripAI](docs/screenshots/planner.jpg)

## Быстрый запуск

Нужны Docker Compose, Python 3.12 или 3.13 и [архив TripTailor](https://github.com/swxkfm/TripTailor/blob/main/data.7z). Распакуйте архив в папку, в которой лежат `attractions.csv`, `restaurants.csv`, `train.json` и `test.json`. Импортёр использует стандартную библиотеку Python. Выполните из корня репозитория.

```sh
cp -n .env.example .env
python3 -m scripts.import_triptailor ~/Downloads/TripTailor-data
docker compose --env-file .env -f infrastructure/docker-compose.yml up --build -d
```

На macOS также можно передать архив `data.7z` напрямую, если установлен `bsdtar` с поддержкой 7z. На Windows см. [запуск в PowerShell и Docker Desktop](docs/setup.md#windows). Откройте [TripAI](http://127.0.0.1:8028/), когда приложение станет готово. На первом запуске Docker скачивает модели, а приложение строит семантические индексы.

- [Запуск, диагностика, тесты и миграция SQLite](docs/setup.md)
- [Модели, ключи и настройка параметров](docs/models.md)
- [Архитектура проекта](docs/architecture.md)
- [Матрица требований и результаты оценки](docs/requirements.md)
- [Презентация для защиты](docs/presentation.html) · [PDF](docs/presentation.pdf) · [Материалы к защите](docs/defense.md) · [Журнал разработки](docs/development-log.md)

## Маршрут и правки

В чате можно попросить «Начни после 11:30» или «Замени место 2 в день 1». Сначала TripAI показывает предлагаемую правку. После подтверждения новая версия появляется в истории. Если Critic оценит план ниже 7 из 10 или проверка найдёт замечания, TripAI сразу спросит в чате, подходит ли маршрут. План с оценкой Critic ниже 7 из 10 или со статусом ручной проверки также попадает в очередь на `/review`, доступную без входа.

[![Маршрут и предложенная правка в чате](docs/screenshots/route-and-chat.jpg)](docs/screenshots/route-and-chat.jpg)

## Модели и оценка

В **Настройки → Модели** можно выбрать встроенную модель или подключить свой OpenAI-совместимый API. Ключ DeepSeek для встроенных профилей задаётся через `DEEPSEEK_API_KEY` в локальном `.env`. Docker также включает локальные Ollama и Hugging Face Transformers.

[![Модели в интерфейсе TripAI](docs/screenshots/models.jpg)](docs/screenshots/models.jpg)

Страница [оценки качества](http://127.0.0.1:8028/evaluation) запускает сравнение на 20, 50 или 100 запросах, показывает метрики и сохраняет результаты. Спецификация REST API доступна в [Swagger](http://127.0.0.1:8028/docs).

[![Результаты контрольной оценки](docs/screenshots/evaluation.jpg)](docs/screenshots/evaluation.jpg)
