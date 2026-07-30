# Build multi-étapes : l'image finale ne contient ni compilateur ni cache pip.
FROM python:3.13-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY requirements/base.txt requirements/api.txt requirements/engine.txt ./
# --require-hashes refuse toute dépendance dont le hash ne correspond pas :
# protection contre la substitution de paquet en amont.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --require-hashes -r api.txt -r engine.txt

FROM python:3.13-slim AS runtime
RUN groupadd -r app -g 10001 \
 && useradd -r -g app -u 10001 -s /sbin/nologin app \
 && apt-get update && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=random
WORKDIR /app
COPY --chown=app:app app/ ./app/
COPY --chown=app:app api/ ./api/
COPY --chown=app:app analytics/ ./analytics/
COPY --chown=app:app engine/hotel_pricing_engine/ ./hotel_pricing_engine/
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1
ENTRYPOINT ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
