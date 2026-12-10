FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml ./
ARG POETRY_EXTRAS=""
RUN set -eu; \
    set --; \
    for extra in $POETRY_EXTRAS; do set -- "$@" --extra "$extra"; done; \
    uv pip install --system --no-cache --torch-backend=cpu -r pyproject.toml "$@"
COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
COPY data/demo.json data/russia_demo.json data/guide_notes.json ./data/
RUN useradd --create-home travel && mkdir -p /app/data/local /tmp/huggingface && chown -R travel:travel /app/data/local /tmp/huggingface
USER travel
EXPOSE 8000
CMD ["uvicorn","backend.api.main:app","--host","0.0.0.0","--port","8000"]
