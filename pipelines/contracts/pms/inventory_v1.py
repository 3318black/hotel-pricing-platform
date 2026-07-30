"""Contrat de données pour l'inventaire quotidien d'un type de chambre.

L'inventaire est la contrainte physique que le moteur de tarification doit
respecter : sans lui, un prix optimal peut recommander de vendre plus de
chambres qu'il n'en existe (constat A4).
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar, Literal

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase


class InventoryV1(ContractBase):
    """L'état de l'inventaire d'un type de chambre pour une date de séjour.

    Le grain est (établissement, type de chambre, date de séjour). Une source
    qui livre deux lignes pour le même grain signale une incohérence côté PMS :
    la déduplication est faite en Silver, pas ici.
    """

    CONTRACT_VERSION: ClassVar[str] = "pms.inventory.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    source_system: Literal["mews", "cloudbeds", "opera"]
    extracted_at_utc: AwareDatetime

    # ─── Grain ───────────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    room_type_source_id: str = Field(min_length=1, max_length=64)
    # Date locale à l'établissement, sans fuseau : une nuit du 14 est la nuit
    # du 14 sur place, quel que soit le fuseau du serveur (règle R10).
    stay_date: date

    # ─── Mesures ─────────────────────────────────────────────────────────
    n_rooms_total: int = Field(ge=0, le=10_000)
    n_rooms_out_of_order: int = Field(default=0, ge=0, le=10_000)
    n_rooms_sold: int = Field(ge=0, le=10_000)

    @model_validator(mode="after")
    def check_inventory_balance(self) -> InventoryV1:
        """Vérifie que l'inventaire se referme.

        Vendre plus de chambres que le parc n'en contient est possible dans un
        PMS (surréservation volontaire), mais dépasser le parc diminué des
        chambres hors service ne l'est pas : c'est une erreur d'extraction.
        """
        if self.n_rooms_out_of_order > self.n_rooms_total:
            raise ValueError(
                f"{self.n_rooms_out_of_order} chambres hors service pour un parc "
                f"de {self.n_rooms_total}"
            )
        sellable = self.n_rooms_total - self.n_rooms_out_of_order
        if self.n_rooms_sold > sellable:
            raise ValueError(
                f"{self.n_rooms_sold} chambres vendues pour {sellable} vendables "
                f"({self.n_rooms_total} au total, {self.n_rooms_out_of_order} hors service)"
            )
        return self

    @property
    def n_rooms_available(self) -> int:
        """Chambres encore vendables pour cette nuit."""
        return self.n_rooms_total - self.n_rooms_out_of_order - self.n_rooms_sold

    @property
    def occupancy_rate(self) -> float:
        """Taux d'occupation sur le parc vendable, borné à zéro si tout est hors service."""
        sellable = self.n_rooms_total - self.n_rooms_out_of_order
        if sellable == 0:
            return 0.0
        return self.n_rooms_sold / sellable
