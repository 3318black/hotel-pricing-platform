"""Contrat de données pour un plan tarifaire.

Les conditions d'annulation déterminent le risque porté par une réservation :
savoir lesquelles s'appliquaient au moment de la réservation est indispensable
pour interpréter un taux d'annulation (§ dimension `dim_rate_plan`, SCD2).
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase


class RatePlanV1(ContractBase):
    """Un plan tarifaire déclaré par le PMS."""

    CONTRACT_VERSION: ClassVar[str] = "pms.rate_plan.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    source_system: Literal["mews", "cloudbeds", "opera"]
    extracted_at_utc: AwareDatetime

    # ─── Identité ────────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    rate_plan_source_id: str = Field(min_length=1, max_length=64)
    rate_plan_name: str = Field(min_length=1, max_length=200)

    # ─── Conditions ──────────────────────────────────────────────────────
    is_refundable: bool
    includes_breakfast: bool = False
    min_length_of_stay: int = Field(default=1, ge=1, le=365)
    max_length_of_stay: int | None = Field(default=None, ge=1, le=365)
    advance_purchase_days: int = Field(default=0, ge=0, le=730)
    is_active: bool = True

    @model_validator(mode="after")
    def check_stay_bounds(self) -> RatePlanV1:
        """La borne haute de séjour doit dominer la borne basse."""
        if (
            self.max_length_of_stay is not None
            and self.max_length_of_stay < self.min_length_of_stay
        ):
            raise ValueError(
                f"max_length_of_stay ({self.max_length_of_stay}) inférieur à "
                f"min_length_of_stay ({self.min_length_of_stay})"
            )
        return self
