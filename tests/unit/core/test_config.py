"""Vérifie que `Settings` est complet, strict et documenté par `.env.example`."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_EXAMPLE = REPO_ROOT / ".env.example"

MINIMAL_ENV: dict[str, str] = {
    "SECRET_KEY": "test-secret",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_DB": "dataplatform",
    "POSTGRES_USER": "dataplatform",
    "POSTGRES_PASSWORD": "test",
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/d",
    "DATABASE_URL_SYNC": "postgresql+psycopg://u:p@localhost:5432/d",
    "REDIS_URL": "redis://localhost:6379/0",
    "RABBITMQ_URL": "amqp://guest:guest@localhost:5672//",
    "CELERY_BROKER_URL": "amqp://guest:guest@localhost:5672//",
    "CELERY_RESULT_BACKEND": "redis://localhost:6379/1",
    "S3_ENDPOINT_URL": "http://localhost:9000",
    "S3_ACCESS_KEY": "minioadmin",
    "S3_SECRET_KEY": "test",
    "S3_BUCKET_BRONZE": "dp-bronze",
    "S3_BUCKET_SILVER": "dp-silver",
    "S3_BUCKET_GOLD": "dp-gold",
    "S3_BUCKET_QUARANTINE": "dp-quarantine",
    "S3_BUCKET_MODELS": "dp-models",
    "JWT_PRIVATE_KEY_PATH": "/run/secrets/jwt_private.pem",
    "JWT_PUBLIC_KEY_PATH": "/run/secrets/jwt_public.pem",
    "JWT_ISSUER": "https://api.dataplatform.local",
    "JWT_AUDIENCE": "dataplatform",
    "PII_HMAC_SALT": "test-salt",
    "CORS_ALLOWED_ORIGINS": "http://localhost:3000",
    "MEWS_BASE_URL": "https://api.mews-demo.com",
    "MEWS_CLIENT_TOKEN": "test",
    "MEWS_ACCESS_TOKEN": "test",
    "CLOUDBEDS_CLIENT_ID": "test",
    "CLOUDBEDS_CLIENT_SECRET": "test",
    "RATE_SHOP_API_KEY": "test",
    "PREDICTHQ_TOKEN": "test",
    "OPENWEATHERMAP_API_KEY": "test",
    "WEBHOOK_HMAC_SECRET": "test",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
    "PROMETHEUS_PUSHGATEWAY_URL": "http://localhost:9091",
    "SLACK_WEBHOOK_URL": "test",
    "PAGERDUTY_ROUTING_KEY": "test",
}


def _env_example_keys() -> set[str]:
    pattern = re.compile(r"^([A-Z][A-Z0-9_]*)=")
    return {
        match.group(1)
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if (match := pattern.match(line.strip()))
    }


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Isole le test des variables réellement présentes dans l'environnement."""
    for key in _env_example_keys() | set(MINIMAL_ENV):
        monkeypatch.delenv(key, raising=False)
    for key, value in MINIMAL_ENV.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


@pytest.mark.unit
def test_env_example_covers_every_setting() -> None:
    """Chaque champ de `Settings` doit être documenté dans `.env.example`."""
    documented = _env_example_keys()
    missing = {name.upper() for name in Settings.model_fields} - documented
    assert not missing, f"Variables absentes de .env.example : {sorted(missing)}"


@pytest.mark.unit
def test_minimal_environment_is_valid(env: pytest.MonkeyPatch) -> None:
    """L'environnement minimal suffit à construire une configuration."""
    settings = Settings()  # type: ignore[call-arg]
    assert settings.env == "local"
    assert settings.cors_allowed_origins == ["http://localhost:3000"]


@pytest.mark.unit
def test_wildcard_cors_is_rejected(env: pytest.MonkeyPatch) -> None:
    """Constat A11 : `*` ne doit jamais être une origine acceptée."""
    env.setenv("CORS_ALLOWED_ORIGINS", "*")
    with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.unit
def test_unknown_setting_is_rejected(env: pytest.MonkeyPatch) -> None:
    """`extra=\"forbid\"` : une clé inconnue fait échouer le démarrage."""
    with pytest.raises(ValidationError):
        Settings(unknown_option="x")  # type: ignore[call-arg]


@pytest.mark.unit
def test_reliable_threshold_dominates_existence_threshold(
    env: pytest.MonkeyPatch,
) -> None:
    """`MIN_OBS_RELIABLE_SEGMENT` ne peut pas être inférieur à son seuil d'existence."""
    env.setenv("MIN_OBS_PER_SEGMENT", "20")
    env.setenv("MIN_OBS_RELIABLE_SEGMENT", "5")
    with pytest.raises(ValidationError, match="MIN_OBS_RELIABLE_SEGMENT"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.unit
def test_placeholder_secrets_are_rejected_outside_development(
    env: pytest.MonkeyPatch,
) -> None:
    """Règle R6 : les valeurs factices de `.env.example` ne passent pas en production."""
    env.setenv("ENV", "production")
    env.setenv("SECRET_KEY", "CHANGE_ME_openssl_rand_hex_32")
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings()  # type: ignore[call-arg]
