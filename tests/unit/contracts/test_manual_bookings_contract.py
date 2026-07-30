"""Contrat fichier : tolérant sur la forme, strict sur le fond."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from pipelines.contracts.files.manual_bookings_v1 import (
    ManualBookingsV1,
    map_to_logical_columns,
    normalize_column_name,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Prix Moyen (€)", "prix_moyen"),
        ("  TIPO_HABITACION  ", "tipo_habitacion"),
        ("Habitaciones Vendidas", "habitaciones_vendidas"),
        ("Date de séjour", "date_de_sejour"),
        ("N° chambres", "n_chambres"),
    ],
)
def test_normalize_column_name(raw: str, expected: str) -> None:
    assert normalize_column_name(raw) == expected


def test_maps_spanish_headers_of_the_demo_file() -> None:
    """Les en-têtes du jeu de démonstration doivent être reconnus tels quels."""
    mapped = map_to_logical_columns(
        {
            "fecha": "2026-08-14",
            "tipo_habitacion": "Vista al mar",
            "precio": "260.00",
            "habitaciones_vendidas": 31,
            "reservas_en_libros": 34,
        }
    )
    assert set(mapped) == {
        "stay_date",
        "room_type",
        "amt_price",
        "n_rooms_sold",
        "n_rooms_on_the_books",
    }


def test_manual_booking_nominal(manual_booking: dict[str, Any]) -> None:
    row = ManualBookingsV1.model_validate(manual_booking)
    assert row.amt_price == Decimal("260.00")
    assert row.n_rooms_on_the_books == 34


def test_accepts_european_formatted_amount() -> None:
    """« 1 234,56 € » est un montant valide dans un export Excel français."""
    row = ManualBookingsV1.from_raw_row(
        {
            "Date": "2026-08-14",
            "Type chambre": "Vue mer",
            "Prix Moyen (€)": "1 234,56 €",
            "Chambres vendues": "31",
        }
    )
    assert row.amt_price == Decimal("1234.56")


def test_accepts_anglo_saxon_formatted_amount() -> None:
    row = ManualBookingsV1.from_raw_row(
        {
            "date": "2026-08-14",
            "room_type": "Sea view",
            "price": "1,234.56",
            "sold": "31",
        }
    )
    assert row.amt_price == Decimal("1234.56")


def test_ignores_unknown_working_columns() -> None:
    """Une feuille de calcul contient des colonnes de travail : elles n'échouent pas."""
    row = ManualBookingsV1.from_raw_row(
        {
            "fecha": "2026-08-14",
            "tipo_habitacion": "Vista al mar",
            "precio": "260.00",
            "habitaciones_vendidas": 31,
            "Total ligne": "=B2*C2",
            "Commentaire": "vérifier avec la réception",
        }
    )
    assert row.room_type == "Vista al mar"


def test_blank_cell_is_absent_not_zero() -> None:
    """Confondre « pas de donnée » et « zéro » fausserait le taux d'occupation."""
    row = ManualBookingsV1.from_raw_row(
        {
            "fecha": "2026-08-14",
            "tipo_habitacion": "Vista al mar",
            "precio": "260.00",
            "habitaciones_vendidas": 31,
            "reservas_en_libros": "   ",
        }
    )
    assert row.n_rooms_on_the_books is None


def test_rejects_on_the_books_below_sold(manual_booking: dict[str, Any]) -> None:
    manual_booking["n_rooms_on_the_books"] = 10
    with pytest.raises(ValidationError, match="n_rooms_on_the_books"):
        ManualBookingsV1.model_validate(manual_booking)


def test_rejects_negative_rooms_sold(manual_booking: dict[str, Any]) -> None:
    """La tolérance porte sur la forme, jamais sur le fond."""
    manual_booking["n_rooms_sold"] = -3
    with pytest.raises(ValidationError, match="n_rooms_sold"):
        ManualBookingsV1.model_validate(manual_booking)


def test_rejects_unparseable_date(manual_booking: dict[str, Any]) -> None:
    manual_booking["stay_date"] = "la semaine prochaine"
    with pytest.raises(ValidationError, match="stay_date"):
        ManualBookingsV1.model_validate(manual_booking)


def test_rejects_missing_price(manual_booking: dict[str, Any]) -> None:
    del manual_booking["amt_price"]
    with pytest.raises(ValidationError, match="amt_price"):
        ManualBookingsV1.model_validate(manual_booking)


def test_rejects_unparseable_price(manual_booking: dict[str, Any]) -> None:
    manual_booking["amt_price"] = "gratuit"
    with pytest.raises(ValidationError, match="amt_price"):
        ManualBookingsV1.model_validate(manual_booking)
