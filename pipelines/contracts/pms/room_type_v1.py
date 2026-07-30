"""Contrat de données pour un type de chambre.

Référentiel à faible cardinalité mais à fort impact : le type de chambre est
l'une des deux dimensions de segmentation du moteur. Un type retiré du PMS
cassait l'inférence tant que `get_dummies` produisait un schéma dépendant des
données (constat A9) — raison de plus pour que le référentiel soit explicite.
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar, Literal

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase


class RoomTypeV1(ContractBase):
    """Un type de chambre déclaré par le PMS."""

    CONTRACT_VERSION: ClassVar[str] = "pms.room_type.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    source_system: Literal["mews", "cloudbeds", "opera"]
    extracted_at_utc: AwareDatetime

    # ─── Identité ────────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    room_type_source_id: str = Field(min_length=1, max_length=64)
    room_type_name: str = Field(min_length=1, max_length=200)
    # Regroupement de plus haut niveau, utilisé pour la cohérence tarifaire
    # entre gammes. Reste libre : chaque enseigne a sa nomenclature.
    room_category: str | None = Field(default=None, max_length=100)

    # ─── Caractéristiques ────────────────────────────────────────────────
    max_occupancy: int = Field(ge=1, le=20)
    n_rooms_of_type: int = Field(ge=0, le=10_000)
    has_sea_view: bool = False

    # ─── Tarif de référence ──────────────────────────────────────────────
    amt_base_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")

    @model_validator(mode="after")
    def check_price_plausibility(self) -> RoomTypeV1:
        """Un tarif de référence nul rendrait toute élasticité indéfinissable."""
        if self.amt_base_price == 0:
            raise ValueError(
                "amt_base_price nul : un type de chambre sans tarif de référence "
                "ne peut pas alimenter de courbe de demande"
            )
        return self
