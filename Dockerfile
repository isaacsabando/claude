# Imagen única para api, worker (planificador) y dashboard.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    FR_CONFIG_DIR=/app/config FR_DATA_DIR=/data

RUN useradd --create-home --uid 1000 radar && mkdir -p /data && chown radar /data
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[dashboard,llm]"

COPY alembic.ini ./
COPY migrations ./migrations
COPY config ./config
COPY dashboard ./dashboard
COPY reports ./reports
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

USER radar
VOLUME ["/data"]
ENTRYPOINT ["/entrypoint.sh"]
CMD ["api"]
