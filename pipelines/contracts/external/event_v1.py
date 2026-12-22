"""Contrat de données pour un événement local.

Un congrès, un festival ou un match déplacent la demande bien plus fortement
que la saisonnalité moyenne. L'événement est connu à l'avance : contrairement à
la météo, il ne pose pas de problème de fuite temporelle tant que l'on
distingue la date de publication de la date de tenue.
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase

# Un événement annoncé pour durer plus d'un trimestre n'est pas un événement
# mais une saison : il relève de la saisonnalité, pas d'un pic de demande.
MAX_PLAUSIBLE_EVENT_DAYS = 92


class EventV1(ContractBase):
    """Un événement local susceptible d'influencer la demande."""

    CONTRACT_VERSION: ClassVar[str] = "external.event.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    provider: str = Field(min_length=1, max_length=64)
    extracted_at_utc: AwareDatetime

    # ─── Identité ────────────────────────────────────────────────────────
    event_source_id: str = Field(min_length=1, max_length=128)
    event_name: str = Field(min_length=1, max_length=500)
    event_category: str = Field(min_length=1, max_length=100)

    # ─── Localisation ────────────────────────────────────────────────────
    # Rattachement géographique plutôt qu'à un établissement : un même événement
    # concerne tous les hôtels d'une ville, avec un impact décroissant.
    city: str = Field(min_length=1, max_length=200)
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    # ─── Fenêtre ─────────────────────────────────────────────────────────
    start_date: date
    end_date: date

    # ─── Ampleur ─────────────────────────────────────────────────────────
    predicted_attendance: int | None = Field(default=None, ge=0, le=10_000_000)
    # Rang d'impact PredictHQ, de 1 à 100. Comparable entre événements, il
    # évite d'avoir à calibrer une fréquentation absolue par ville.
    impact_rank: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def check_event_window(self) -> EventV1:
        """Vérifie la cohérence et la plausibilité de la fenêtre."""
        if self.end_date < self.start_date:
            raise ValueError(
                f"end_date ({self.end_date}) antérieure à start_date ({self.start_date})"
            )
        duration = (self.end_date - self.start_date).days + 1
        if duration > MAX_PLAUSIBLE_EVENT_DAYS:
            raise ValueError(
                f"événement de {duration} jours : au-delà de "
                f"{MAX_PLAUSIBLE_EVENT_DAYS}, il relève de la saisonnalité"
            )
        return self

    @model_validator(mode="after")
    def check_coordinates_are_paired(self) -> EventV1:
        """Une latitude sans longitude ne localise rien."""
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude et longitude doivent être fournies ensemble")
        return self
