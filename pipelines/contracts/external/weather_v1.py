"""Contrat de données pour une prévision météo.

La météo est la source la plus exposée à la fuite temporelle. Un relevé
*observé* du 14 juillet est de l'information du futur pour une décision prise
le 1er juillet ; seule la *prévision publiée* le 1er juillet est utilisable.

Le contrat impose donc `snapshot_date` — la date à laquelle la prévision a été
publiée — et refuse toute ligne qui décrirait une journée déjà passée. C'est
l'application de la règle R4 au niveau du contrat, avant même la couche ML.
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase

# Au-delà, une prévision n'a plus de valeur prédictive : les modèles météo
# décrochent nettement passé deux semaines.
MAX_FORECAST_HORIZON_DAYS = 16


class WeatherV1(ContractBase):
    """Une prévision météo publiée à une date donnée pour une journée donnée."""

    CONTRACT_VERSION: ClassVar[str] = "external.weather.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    provider: str = Field(min_length=1, max_length=64)
    extracted_at_utc: AwareDatetime

    # ─── Grain ───────────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    forecast_date: date
    snapshot_date: date

    # ─── Mesures ─────────────────────────────────────────────────────────
    temp_min_c: float = Field(ge=-90.0, le=60.0)
    temp_max_c: float = Field(ge=-90.0, le=60.0)
    precipitation_mm: float = Field(ge=0.0, le=2000.0)
    wind_speed_kmh: float | None = Field(default=None, ge=0.0, le=500.0)
    # Code de condition du fournisseur, conservé brut : le rapprochement vers
    # une nomenclature commune appartient à la couche Silver.
    weather_code: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def check_forecast_is_forward_looking(self) -> WeatherV1:
        """Refuse un observé déguisé en prévision (règle R4)."""
        if self.forecast_date < self.snapshot_date:
            raise ValueError(
                f"forecast_date ({self.forecast_date}) antérieure à snapshot_date "
                f"({self.snapshot_date}) : il s'agit d'un relevé observé, pas "
                "d'une prévision — inutilisable comme feature"
            )
        horizon = (self.forecast_date - self.snapshot_date).days
        if horizon > MAX_FORECAST_HORIZON_DAYS:
            raise ValueError(
                f"horizon de {horizon} jours : au-delà de "
                f"{MAX_FORECAST_HORIZON_DAYS}, la prévision n'a pas de valeur"
            )
        return self

    @model_validator(mode="after")
    def check_temperature_range(self) -> WeatherV1:
        """La température maximale ne peut pas être inférieure à la minimale."""
        if self.temp_max_c < self.temp_min_c:
            raise ValueError(
                f"temp_max_c ({self.temp_max_c}) inférieure à temp_min_c ({self.temp_min_c})"
            )
        return self

    @property
    def horizon_days(self) -> int:
        """Nombre de jours entre la publication et la journée décrite."""
        return (self.forecast_date - self.snapshot_date).days
