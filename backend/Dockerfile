FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM python:3.12-slim AS base
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv/deskbuddy
ENV UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
RUN groupadd -g 10001 deskbuddy && useradd -u 10001 -g deskbuddy -m deskbuddy \
    && install -d -m 0700 -o deskbuddy -g deskbuddy /data/documents /data/model-cache
COPY . .

FROM base AS api
RUN uv sync --locked --no-dev --group worker
USER deskbuddy
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM base AS worker
RUN uv sync --locked --no-dev --group worker
USER deskbuddy
CMD [".venv/bin/python", "-m", "app.jobs.worker"]
