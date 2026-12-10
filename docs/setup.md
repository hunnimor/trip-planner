# Запуск TripAI

## Подготовка данных

Скачайте [data.7z из TripTailor](https://github.com/swxkfm/TripTailor/blob/main/data.7z) через кнопку **Download raw file** и распакуйте. Укажите импортёру папку, в которой непосредственно лежат `attractions.csv`, `restaurants.csv`, `train.json` и `test.json`. Команда создаёт `data/triptailor/catalog.json` и `data/triptailor/test.json`. Импортированные данные остаются локальными.

## Windows

Установите [Docker Desktop с WSL 2](https://docs.docker.com/desktop/setup/install/windows-install/), запустите его в режиме Linux-контейнеров и установите Python 3.12 или 3.13. Распакуйте архив через 7-Zip или другой распаковщик. Для примера ниже файлы лежат в `Downloads\TripTailor-data`. Выполните в PowerShell.

```powershell
git clone https://github.com/hunnimor/trip-planner.git
cd trip-planner
Copy-Item .env.example .env
py -3.12 -m scripts.import_triptailor "$HOME\Downloads\TripTailor-data"
docker compose --env-file .env -f infrastructure/docker-compose.yml up --build -d
```

Если установлен Python 3.13, используйте `py -3.13`. Если `.env` уже существует, пропустите копирование. Откройте [localhost:8028](http://127.0.0.1:8028/) после перехода контейнера `app` в состояние `healthy`.

## macOS и Linux

Установите Python 3.12 или 3.13 и Docker с Compose. Из корня репозитория выполните.

```sh
cp -n .env.example .env
python3 -m scripts.import_triptailor ~/Downloads/TripTailor-data
docker compose --env-file .env -f infrastructure/docker-compose.yml up --build -d
```

Если команда `python3` указывает на другую версию, используйте `python3.12` или `python3.13`. На macOS и Linux можно импортировать архив напрямую, если доступна команда `bsdtar` с поддержкой формата 7z.

## Запуск без Docker

Для локальной разработки нужны Python 3.12 или 3.13 и Poetry 2. Из корня репозитория выполните команды, приведённые ниже. Городской каталог должен быть импортирован заранее. В этом режиме состояние хранится в SQLite по умолчанию.

```sh
poetry install
poetry run uvicorn backend.api.main:app --host 127.0.0.1 --port 8028
```

Команды Poetry работают и в PowerShell. Для семантической модели установите `poetry install -E semantic` и настройте `TRIPAI_EMBEDDING_MODEL`. Для локального запуска модели Hugging Face установите `poetry install -E huggingface`.

## Проверки и диагностика

```sh
docker compose --env-file .env -f infrastructure/docker-compose.yml ps -a
docker compose --env-file .env -f infrastructure/docker-compose.yml logs --tail=80 app worker
poetry run pytest --cov=backend --cov-report=term-missing
poetry run python -m scripts.run_eval --sizes 20 50 100
```

- Если порт занят, задайте `TRIPAI_PORT=8029` в `.env`. В браузере откройте адрес с новым портом.
- Если форма пишет, что каталог пуст, проверьте оба файла в `data/triptailor/` и перезапустите `app`.
- Если пропал DeepSeek, убедитесь, что задан `DEEPSEEK_API_KEY` и при запуске Compose передан `--env-file .env`. После изменения ключа повторите команду `up -d`.
- Если Docker долго готовится, проверьте лог `app`. Построение семантических индексов занимает несколько минут. Число потоков CPU регулируется через `TRIPAI_CPU_THREADS`, по умолчанию два.
- Для остановки используйте `docker compose --env-file .env -f infrastructure/docker-compose.yml down`. Данные сохраняются в именованных Docker-томах.
- На `/review` можно посмотреть очередь, одобрить или отклонить маршрут без аккаунта. Управление каталогом и мониторинг доступны администратору.

## Перенос старого состояния из SQLite

Запустите миграцию из окружения, которому доступен PostgreSQL. В `DATABASE_URL` задайте адрес целевой базы. Затем выполните `poetry run python -m scripts.migrate_travel_state data/local/tripai.sqlite3` (или отдельно с файлом `data/local/travel.sqlite3`). Миграция читает старые файлы и сохраняет уже перенесённые записи при повторном запуске.

## Администрирование

Просмотр и проверка маршрутов работают без аккаунта. Для управления каталогом и мониторинга создайте администратора из терминала, где запущен Compose.

```sh
docker compose --env-file .env -f infrastructure/docker-compose.yml exec app python -m scripts.create_admin admin@example.org
```

Команда интерактивно запросит пароль нового аккаунта. Для существующего аккаунта она обновит роль. Войти можно через **Администрирование** на `/review`.
