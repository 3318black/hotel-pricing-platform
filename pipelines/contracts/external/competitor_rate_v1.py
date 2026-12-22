"""Contrat de données pour un tarif concurrent relevé.

Le couple (`stay_date`, `snapshot_date`) est structurant : un tarif concurrent
n'a de sens qu'à la date où il a été relevé. Confondre les deux revient à
entraîner un modèle sur des prix que personne ne connaissait encore — c'est
exactement la fuite que la règle R4 interdit.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import ClassVar

from pydantic import AwareDatetime, Field, model_validator

from pipelines.contracts.base import ContractBase

# Au-delà, il ne s'agit plus d'un tarif hôtelier mais d'une erreur d'unité
# (centimes lus comme des euros) ou d'un tarif de suite exceptionnelle.
MAX_PLAUSIBLE_NIGHTLY_RATE = Decimal("50000.00")


class CompetitorRateV1(ContractBase):
    """Un tarif concurrent pour une nuit donnée, à une date de relevé donnée."""

    CONTRACT_VERSION: ClassVar[str] = "external.competitor_rate.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    provider: str = Field(min_length=1, max_length=64)
    extracted_at_utc: AwareDatetime

    # ─── Grain ───────────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    competitor_id: str = Field(min_length=1, max_length=64)
    stay_date: date
    snapshot_date: date
    room_category: str = Field(min_length=1, max_length=100)

    # ─── Mesure ──────────────────────────────────────────────────────────
    # `None` avec `is_sold_out=True` est le cas normal d'un concurrent complet :
    # l'absence de prix est une information, pas une donnée manquante.
    amt_rate: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    is_sold_out: bool = False

    @model_validator(mode="after")
    def check_snapshot_precedes_stay(self) -> CompetitorRateV1:
        """Un relevé postérieur au séjour ne peut pas alimenter une prévision.

        C'est la garde-fou de la règle R4 au niveau du contrat : une donnée
        datée après la nuit qu'elle décrit est de l'information du futur.
        """
        if self.snapshot_date > self.stay_date:
            raise ValueError(
                f"snapshot_date ({self.snapshot_date}) postérieure à stay_date "
                f"({self.stay_date}) : information non disponible à la décision"
            )
        return self

    @model_validator(mode="after")
    def check_rate_presence(self) -> CompetitorRateV1:
        """Un tarif absent n'est acceptable que si le concurrent est complet."""
        if self.amt_rate is None and not self.is_sold_out:
            raise ValueError(
                "amt_rate absent sans is_sold_out : relevé incomplet, à mettre "
                "en quarantaine plutôt qu'à interpréter comme une indisponibilité"
            )
        if self.amt_rate is not None and self.amt_rate > MAX_PLAUSIBLE_NIGHTLY_RATE:
            raise ValueError(
                f"tarif {self.amt_rate} implausible (> {MAX_PLAUSIBLE_NIGHTLY_RATE}) : "
                "probable erreur d'unité"
            )
        return self

    @property
    def days_before_stay(self) -> int:
        """Nombre de jours entre le relevé et la nuit concernée."""
        return (self.stay_date - self.snapshot_date).days
