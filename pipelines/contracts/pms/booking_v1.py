"""Contrat de données pour une réservation issue d'un PMS.

Un contrat est le vocabulaire partagé entre la source et la plateforme. Il est
versionné : une évolution incompatible crée un `booking_v2.py`, jamais une
modification en place. C'est ce qui permet de rejouer un historique ingéré sous
l'ancien contrat.

`extra="forbid"` est délibéré : si un PMS ajoute un champ, nous voulons le savoir
(la ligne part en quarantaine, une alerte est levée) plutôt que de l'ignorer
silencieusement et de découvrir six mois plus tard qu'une information utile
existait.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import ClassVar, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# Un séjour de plus d'un an est presque certainement une erreur de saisie ou de
# parsing de date. On le met en quarantaine plutôt que de l'accepter : une
# réservation de 3 000 nuits fausserait tous les agrégats de LOS.
MAX_PLAUSIBLE_LOS_NIGHTS = 365

# Garde-fou contre l'erreur classique des trois zéros (159 € saisi 159000 €).
MAX_PLAUSIBLE_TOTAL_EUR = Decimal("500000.00")


class BookingV1(BaseModel):
    """Une réservation, telle que la source la déclare.

    Aucune normalisation métier ici : le renommage, la conversion de devise et
    le rapprochement des types de chambre appartiennent à la couche Silver.
    Le contrat vérifie uniquement que la donnée est structurellement exploitable.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    CONTRACT_VERSION: ClassVar[str] = "pms.booking.v1"

    # ─── Provenance ──────────────────────────────────────────────────────
    source_system: Literal["mews", "cloudbeds", "opera"]
    source_booking_id: str = Field(min_length=1, max_length=128)
    extracted_at_utc: AwareDatetime

    # ─── Rattachement ────────────────────────────────────────────────────
    hotel_source_id: str = Field(min_length=1, max_length=64)
    room_type_source_id: str = Field(min_length=1, max_length=64)
    rate_plan_source_id: str | None = Field(default=None, max_length=64)
    channel_code: str = Field(min_length=1, max_length=64)

    # ─── Cycle de vie ────────────────────────────────────────────────────
    status: Literal["confirmed", "cancelled", "no_show", "checked_out", "in_house"]
    created_at_utc: AwareDatetime
    cancelled_at_utc: AwareDatetime | None = None

    # ─── Séjour ──────────────────────────────────────────────────────────
    check_in_date: date
    check_out_date: date
    n_adults: int = Field(ge=0, le=20)
    n_children: int = Field(default=0, ge=0, le=20)

    # ─── Montants ────────────────────────────────────────────────────────
    # Decimal et non float : un float ne représente pas exactement 0,10 €, et
    # l'erreur s'accumule sur des millions de lignes (règle R9).
    amt_total: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    amt_commission: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")

    # ─── Client (déjà pseudonymisé par l'extracteur) ─────────────────────
    # Le clair ne descend JAMAIS dans le lac : la pseudonymisation est faite à
    # l'ingestion, avant écriture en Bronze (contrainte RGPD, pas performance).
    guest_pseudo_id: str | None = Field(default=None, min_length=16, max_length=128)
    guest_country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")

    @model_validator(mode="after")
    def check_stay_window(self) -> BookingV1:
        """Vérifie la cohérence de la fenêtre de séjour."""
        if self.check_out_date <= self.check_in_date:
            raise ValueError("check_out_date doit être postérieure à check_in_date")

        los = (self.check_out_date - self.check_in_date).days
        if los > MAX_PLAUSIBLE_LOS_NIGHTS:
            raise ValueError(
                f"séjour de {los} nuits : au-delà de {MAX_PLAUSIBLE_LOS_NIGHTS}, "
                "il s'agit presque certainement d'une erreur de date"
            )
        return self

    @model_validator(mode="after")
    def check_cancellation_consistency(self) -> BookingV1:
        """Un statut annulé exige une date d'annulation, et réciproquement."""
        if self.status == "cancelled" and self.cancelled_at_utc is None:
            raise ValueError("status='cancelled' sans cancelled_at_utc")
        if self.cancelled_at_utc is not None and self.status != "cancelled":
            raise ValueError(f"cancelled_at_utc renseigné mais status='{self.status}'")
        if self.cancelled_at_utc is not None and self.cancelled_at_utc < self.created_at_utc:
            raise ValueError("annulation antérieure à la création de la réservation")
        return self

    @model_validator(mode="after")
    def check_amount_plausibility(self) -> BookingV1:
        """Garde-fou métier sur le montant total."""
        if self.amt_total > MAX_PLAUSIBLE_TOTAL_EUR:
            raise ValueError(
                f"montant total {self.amt_total} implausible "
                f"(> {MAX_PLAUSIBLE_TOTAL_EUR}) : probable erreur de saisie"
            )
        if self.amt_commission > self.amt_total:
            raise ValueError("la commission ne peut pas dépasser le montant total")
        return self

    @model_validator(mode="after")
    def check_occupancy(self) -> BookingV1:
        """Une réservation confirmée doit comporter au moins un occupant."""
        if (
            self.status in ("confirmed", "in_house", "checked_out")
            and (self.n_adults + self.n_children) == 0
        ):
            raise ValueError("réservation active sans aucun occupant")
        return self

    @property
    def length_of_stay_nights(self) -> int:
        """Nombre de nuits du séjour."""
        return (self.check_out_date - self.check_in_date).days

    @property
    def lead_time_days(self) -> int:
        """Délai entre la réservation et l'arrivée, borné à zéro."""
        return max((self.check_in_date - self.created_at_utc.date()).days, 0)
