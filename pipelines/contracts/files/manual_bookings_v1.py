"""Contrat de données pour un fichier de réservations déposé à la main.

Ce contrat est délibérément plus tolérant que ceux des PMS, et c'est le seul.
Un export Excel produit par un humain arrive avec des en-têtes accentués, des
majuscules aléatoires, des espaces insécables, des montants « 1 234,56 € » et
des dates au format local. Refuser ces lignes reviendrait à refuser la source.

La tolérance porte uniquement sur la **forme**. Le fond reste vérifié aussi
strictement qu'ailleurs : une nuitée négative est rejetée ici comme partout.

`extra="ignore"` remplace `extra="forbid"` pour la même raison : une feuille de
calcul contient presque toujours des colonnes de travail (totaux, notes) qui
n'ont pas à faire échouer l'import.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from pydantic import ConfigDict, Field, field_validator, model_validator

from pipelines.contracts.base import ContractBase

# Synonymes acceptés par colonne logique. Les clés sont déjà normalisées :
# minuscules, sans accent, séparateurs réduits à « _ ».
COLUMN_SYNONYMS: dict[str, frozenset[str]] = {
    "stay_date": frozenset(
        {"stay_date", "date", "fecha", "jour", "nuit", "date_nuitee", "date_de_sejour"}
    ),
    "room_type": frozenset(
        {"room_type", "tipo_habitacion", "type_chambre", "categorie", "chambre", "type"}
    ),
    "amt_price": frozenset({"amt_price", "price", "precio", "prix", "tarif", "adr", "prix_moyen"}),
    "n_rooms_sold": frozenset(
        {
            "n_rooms_sold",
            "sold",
            "habitaciones_vendidas",
            "chambres_vendues",
            "nuitees",
            "vendues",
        }
    ),
    "n_rooms_on_the_books": frozenset(
        {
            "n_rooms_on_the_books",
            "otb",
            "on_the_books",
            "reservas_en_libros",
            "reservations_en_cours",
        }
    ),
}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
# Symboles monétaires et séparateurs de milliers rencontrés dans les exports.
_AMOUNT_NOISE = re.compile(r"[^\d,.\-]")


def normalize_column_name(raw: str) -> str:
    """Réduit un en-tête de colonne à sa forme canonique.

    « Prix Moyen (€) » et « prix_moyen » désignent la même colonne : les
    départager n'apporte rien, les confondre évite un aller-retour avec
    l'utilisateur.

    Args:
        raw: En-tête tel qu'il figure dans le fichier.

    Returns:
        L'en-tête en minuscules, sans accent ni ponctuation, séparé par `_`.
    """
    decomposed = unicodedata.normalize("NFKD", raw)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _NON_ALNUM.sub("_", without_accents.lower()).strip("_")


def map_to_logical_columns(row: dict[str, Any]) -> dict[str, Any]:
    """Renomme les colonnes d'une ligne vers les noms logiques du contrat.

    Args:
        row: Ligne brute, telle que lue dans le fichier.

    Returns:
        La ligne dont les colonnes reconnues portent leur nom logique. Les
        colonnes non reconnues sont conservées telles quelles : c'est
        `extra="ignore"` qui les écartera, pas cette fonction — la distinction
        compte pour diagnostiquer un fichier refusé.
    """
    mapped: dict[str, Any] = {}
    for key, value in row.items():
        normalized = normalize_column_name(str(key))
        logical = next(
            (name for name, synonyms in COLUMN_SYNONYMS.items() if normalized in synonyms),
            normalized,
        )
        mapped[logical] = value
    return mapped


def _parse_amount(value: Any) -> Any:
    """Convertit « 1 234,56 € » en Decimal, en laissant passer le reste."""
    if not isinstance(value, str):
        return value

    cleaned = _AMOUNT_NOISE.sub("", value).strip()
    if not cleaned:
        return value

    # « 1.234,56 » (format européen) contre « 1,234.56 » (format anglo-saxon) :
    # le dernier séparateur rencontré est le séparateur décimal.
    last_comma = cleaned.rfind(",")
    last_dot = cleaned.rfind(".")
    if last_comma > last_dot:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    else:
        cleaned = cleaned.replace(",", "")

    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return value


class ManualBookingsV1(ContractBase):
    """Une ligne d'un fichier de réservations déposé manuellement.

    À construire via `from_raw_row`, qui applique la normalisation des en-têtes
    et des montants avant validation.
    """

    model_config = ConfigDict(
        extra="ignore",
        frozen=True,
        str_strip_whitespace=True,
    )

    CONTRACT_VERSION: ClassVar[str] = "files.manual_bookings.v1"

    stay_date: date
    room_type: str = Field(min_length=1, max_length=200)
    amt_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    n_rooms_sold: int = Field(ge=0, le=10_000)
    n_rooms_on_the_books: int | None = Field(default=None, ge=0, le=10_000)

    @field_validator("amt_price", mode="before")
    @classmethod
    def _coerce_amount(cls, value: Any) -> Any:
        """Accepte les montants formatés à l'européenne ou à l'anglo-saxonne."""
        return _parse_amount(value)

    @field_validator("n_rooms_sold", "n_rooms_on_the_books", mode="before")
    @classmethod
    def _coerce_blank_to_none(cls, value: Any) -> Any:
        """Traite la cellule vide comme absente, pas comme zéro.

        Confondre « pas de donnée » et « zéro vendu » fausserait tout taux
        d'occupation calculé ensuite.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def check_on_the_books_consistency(self) -> ManualBookingsV1:
        """Le portefeuille ne peut pas être inférieur aux chambres déjà vendues."""
        if self.n_rooms_on_the_books is not None and self.n_rooms_on_the_books < self.n_rooms_sold:
            raise ValueError(
                f"n_rooms_on_the_books ({self.n_rooms_on_the_books}) inférieur à "
                f"n_rooms_sold ({self.n_rooms_sold})"
            )
        return self

    @classmethod
    def from_raw_row(cls, row: dict[str, Any]) -> ManualBookingsV1:
        """Construit le contrat depuis une ligne brute de fichier.

        Args:
            row: Ligne telle que lue, en-têtes d'origine compris.

        Returns:
            Le contrat validé.

        Raises:
            pydantic.ValidationError: Si la ligne reste inexploitable après
                normalisation. L'appelant la met en quarantaine (règle R1).
        """
        return cls.model_validate(map_to_logical_columns(row))
