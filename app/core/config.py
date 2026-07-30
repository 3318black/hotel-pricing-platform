"""Configuration de la plateforme, validée au démarrage.

Trois sources, par priorité décroissante : arguments explicites, variables
d'environnement, puis `config/env/<ENV>.yaml`. `extra="forbid"` transforme une
clé YAML mal orthographiée en erreur de démarrage plutôt qu'en valeur par
défaut silencieuse.

Aucune valeur secrète n'a de défaut (règle R6) : une variable manquante fait
échouer le démarrage.
"""

from __future__ import annotations

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

CONFIG_ENV_DIR = Path(__file__).resolve().parents[2] / "config" / "env"

Environment = Literal["local", "dev", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Paramètres applicatifs. Toute variable est déclarée ici ou refusée."""

    model_config = SettingsConfigDict(
        extra="forbid",
        case_sensitive=False,
        frozen=True,
        validate_default=True,
    )

    # ─── Général ──────────────────────────────────────────────────────────
    env: Environment = "local"
    log_level: LogLevel = "INFO"
    secret_key: SecretStr

    # ─── PostgreSQL ───────────────────────────────────────────────────────
    postgres_host: str
    postgres_port: int = 5432
    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    database_url: SecretStr
    database_url_sync: SecretStr
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_statement_timeout_ms: int = Field(default=30_000, ge=1_000)

    # ─── Redis ────────────────────────────────────────────────────────────
    redis_url: SecretStr
    cache_ttl_kpi_s: int = Field(default=60, ge=0)
    cache_ttl_recommendations_s: int = Field(default=300, ge=0)

    # ─── RabbitMQ / Celery ────────────────────────────────────────────────
    rabbitmq_url: SecretStr
    celery_broker_url: SecretStr
    celery_result_backend: SecretStr

    # ─── MinIO / S3 ───────────────────────────────────────────────────────
    s3_endpoint_url: str
    s3_access_key: str
    s3_secret_key: SecretStr
    s3_bucket_bronze: str
    s3_bucket_silver: str
    s3_bucket_gold: str
    s3_bucket_quarantine: str
    s3_bucket_models: str
    s3_region: str = "us-east-1"

    # ─── Authentification ─────────────────────────────────────────────────
    jwt_algorithm: Literal["RS256", "ES256"] = "RS256"
    jwt_private_key_path: Path
    jwt_public_key_path: Path
    jwt_access_ttl_minutes: int = Field(default=15, ge=1)
    jwt_refresh_ttl_days: int = Field(default=30, ge=1)
    jwt_issuer: str
    jwt_audience: str
    pii_hmac_salt: SecretStr

    # ─── CORS ─────────────────────────────────────────────────────────────
    cors_allowed_origins: Annotated[list[str], NoDecode]

    # ─── Limites API ──────────────────────────────────────────────────────
    max_upload_bytes: int = Field(default=104_857_600, ge=1)
    max_stay_window_days: int = Field(default=400, ge=1)
    max_page_size: int = Field(default=1_000, ge=1)
    rate_limit_default: str = "100/minute"
    rate_limit_auth: str = "5/minute"

    # ─── Qualité ──────────────────────────────────────────────────────────
    quality_blocking_score_threshold: float = Field(default=0.80, ge=0.0, le=1.0)
    quarantine_alert_pct: float = Field(default=0.05, ge=0.0, le=1.0)

    # ─── Moteur / pricing ─────────────────────────────────────────────────
    pricing_horizon_days: int = Field(default=400, ge=1)
    min_obs_per_segment: int = Field(default=5, ge=2)
    min_obs_reliable_segment: int = Field(default=20, ge=2)
    default_marginal_cost_eur: Decimal = Field(default=Decimal("25.00"), ge=0)
    max_daily_price_change_pct: float = Field(default=0.15, gt=0.0, le=1.0)
    outlier_robust_z_threshold: float = Field(default=3.5, gt=0.0)

    # ─── Sources externes ─────────────────────────────────────────────────
    mews_base_url: str
    mews_client_token: SecretStr
    mews_access_token: SecretStr
    cloudbeds_client_id: str
    cloudbeds_client_secret: SecretStr
    rate_shop_provider: str = "mock"
    rate_shop_api_key: SecretStr
    predicthq_token: SecretStr
    openweathermap_api_key: SecretStr
    webhook_hmac_secret: SecretStr
    webhook_replay_window_s: int = Field(default=300, ge=1)

    # ─── Observabilité ────────────────────────────────────────────────────
    otel_exporter_otlp_endpoint: str
    otel_service_name: str = "dataplatform-api"
    prometheus_pushgateway_url: str

    # ─── Alerting ─────────────────────────────────────────────────────────
    slack_webhook_url: SecretStr
    pagerduty_routing_key: SecretStr

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Ordonne les sources : arguments, environnement, YAML, secrets fichier.

        `dotenv_settings` est volontairement écarté : avec `extra="forbid"`, un
        `.env` contenant les variables d'Airflow ou de dbt ferait échouer le
        démarrage. Le fichier est chargé par docker-compose, pas par Pydantic.
        """
        env_name = os.getenv("ENV", "local")
        return (
            init_settings,
            env_settings,
            YamlConfigSettingsSource(settings_cls, CONFIG_ENV_DIR / f"{env_name}.yaml"),
            file_secret_settings,
        )

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accepte une liste YAML ou une chaîne séparée par des virgules."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _reject_wildcard_origin(cls, value: list[str]) -> list[str]:
        """Interdit `*` : constat A11, il annule la protection CSRF du navigateur."""
        if "*" in value:
            msg = "CORS_ALLOWED_ORIGINS ne peut pas valoir '*' — lister les origines."
            raise ValueError(msg)
        if not value:
            msg = "CORS_ALLOWED_ORIGINS ne peut pas être vide."
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _check_segment_thresholds(self) -> Settings:
        """Le seuil de fiabilité domine le seuil d'existence."""
        if self.min_obs_reliable_segment < self.min_obs_per_segment:
            msg = "MIN_OBS_RELIABLE_SEGMENT doit être supérieur ou égal à MIN_OBS_PER_SEGMENT."
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _check_no_placeholder_secret(self) -> Settings:
        """Refuse les valeurs factices de `.env.example` hors poste de développement."""
        if self.env in ("local", "dev"):
            return self
        placeholders = {
            "SECRET_KEY": self.secret_key,
            "PII_HMAC_SALT": self.pii_hmac_salt,
            "WEBHOOK_HMAC_SECRET": self.webhook_hmac_secret,
        }
        faulty = [
            name
            for name, secret in placeholders.items()
            if secret.get_secret_value().startswith("CHANGE_ME")
        ]
        if faulty:
            msg = f"Valeurs factices interdites en {self.env} : {', '.join(sorted(faulty))}."
            raise ValueError(msg)
        return self

    @property
    def is_production(self) -> bool:
        """Vrai en production, où les garde-fous sont les plus stricts."""
        return self.env == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Retourne l'instance unique de configuration, construite au premier appel."""
    return Settings()  # type: ignore[call-arg]
