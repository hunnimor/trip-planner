#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -s data/triptailor/catalog.json ] || [ ! -s data/triptailor/test.json ]; then
  if [ "$#" -ne 1 ]; then
    printf '%s\n' 'Передайте путь к архиву TripTailor или распакованному каталогу.' >&2
    exit 2
  fi
  poetry run python -m scripts.import_triptailor "$1"
fi
if [ -f .env ]; then
  exec docker compose --env-file .env -f infrastructure/docker-compose.yml up --build
fi
exec docker compose -f infrastructure/docker-compose.yml up --build
