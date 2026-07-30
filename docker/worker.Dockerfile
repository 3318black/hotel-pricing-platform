FROM python:3.13-slim AS builder
ENV PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY requirements/base.txt requirements/api.txt requirements/pipelines.txt requirements/engine.txt ./
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --require-hashes -r api.txt -r pipelines.txt -r engine.txt

FROM python:3.13-slim AS runtime
RUN groupadd -r app -g 10001 && useradd -r -g app -u 10001 -s /sbin/nologin app \
 && apt-get update && apt-get install -y --no-install-recommends libpq5 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --chown=app:app app/ ./app/
COPY --chown=app:app pipelines/ ./pipelines/
COPY --chown=app:app analytics/ ./analytics/
COPY --chown=app:app engine/hotel_pricing_engine/ ./hotel_pricing_engine/
USER app
HEALTHCHECK --interval=60s --timeout=10s --retries=3 \
    CMD celery -A app.worker inspect ping -d celery@$HOSTNAME || exit 1
ENTRYPOINT ["celery", "-A", "app.worker", "worker", "-l", "INFO"]
