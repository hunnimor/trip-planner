FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 POETRY_VIRTUALENVS_CREATE=false
WORKDIR /app
RUN pip install --no-cache-dir poetry
COPY pyproject.toml poetry.lock* ./
ARG POETRY_EXTRAS=""
RUN if [ -n "$POETRY_EXTRAS" ]; then poetry install --only main --no-interaction --no-root --extras "$POETRY_EXTRAS"; \
    else poetry install --only main --no-interaction --no-root; fi
COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
COPY data/demo.json data/russia_demo.json data/guide_notes.json ./data/
RUN useradd --create-home travel && mkdir -p /app/data/local /tmp/huggingface && chown -R travel:travel /app/data/local /tmp/huggingface
USER travel
EXPOSE 8000
CMD ["uvicorn","backend.main:app","--host","0.0.0.0","--port","8000"]
