"""Charges utiles nominales, une par contrat.

Chaque test de cas limite part de la charge nominale et n'en modifie qu'un
champ : ce qui échoue est alors exactement ce que le test nomme.
"""

from __future__ import annotations

from typing import Any

import pytest

NOMINAL_BOOKING: dict[str, Any] = {
    "source_system": "mews",
    "source_booking_id": "BK-000123",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "room_type_source_id": "DBL",
    "rate_plan_source_id": "FLEX",
    "channel_code": "booking.com",
    "status": "confirmed",
    "created_at_utc": "2026-06-01T10:15:00Z",
    "check_in_date": "2026-08-14",
    "check_out_date": "2026-08-17",
    "n_adults": 2,
    "n_children": 1,
    "amt_total": "540.00",
    "amt_commission": "81.00",
    "currency_code": "EUR",
    "guest_pseudo_id": "a" * 64,
    "guest_country_code": "FR",
}

NOMINAL_INVENTORY: dict[str, Any] = {
    "source_system": "mews",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "room_type_source_id": "DBL",
    "stay_date": "2026-08-14",
    "n_rooms_total": 40,
    "n_rooms_out_of_order": 2,
    "n_rooms_sold": 31,
}

NOMINAL_ROOM_TYPE: dict[str, Any] = {
    "source_system": "mews",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "room_type_source_id": "DBL",
    "room_type_name": "Double vue mer",
    "room_category": "Supérieure",
    "max_occupancy": 3,
    "n_rooms_of_type": 40,
    "has_sea_view": True,
    "amt_base_price": "260.00",
    "currency_code": "EUR",
}

NOMINAL_RATE_PLAN: dict[str, Any] = {
    "source_system": "mews",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "rate_plan_source_id": "FLEX",
    "rate_plan_name": "Tarif flexible",
    "is_refundable": True,
    "includes_breakfast": True,
    "min_length_of_stay": 1,
    "max_length_of_stay": 14,
    "advance_purchase_days": 0,
}

NOMINAL_COMPETITOR_RATE: dict[str, Any] = {
    "provider": "mock",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "competitor_id": "COMP-7",
    "stay_date": "2026-08-14",
    "snapshot_date": "2026-07-30",
    "room_category": "Double standard",
    "amt_rate": "312.00",
    "currency_code": "EUR",
    "is_sold_out": False,
}

NOMINAL_EVENT: dict[str, Any] = {
    "provider": "predicthq",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "event_source_id": "EVT-42",
    "event_name": "Festival de jazz",
    "event_category": "concert",
    "city": "Nice",
    "country_code": "FR",
    "latitude": 43.7,
    "longitude": 7.26,
    "start_date": "2026-08-14",
    "end_date": "2026-08-17",
    "predicted_attendance": 25_000,
    "impact_rank": 78,
}

NOMINAL_WEATHER: dict[str, Any] = {
    "provider": "openweathermap",
    "extracted_at_utc": "2026-07-30T04:00:00Z",
    "hotel_source_id": "H1",
    "forecast_date": "2026-08-05",
    "snapshot_date": "2026-07-30",
    "temp_min_c": 21.4,
    "temp_max_c": 29.8,
    "precipitation_mm": 0.0,
    "wind_speed_kmh": 12.5,
    "weather_code": "800",
}

NOMINAL_MANUAL_BOOKING: dict[str, Any] = {
    "stay_date": "2026-08-14",
    "room_type": "Vista al mar",
    "amt_price": "260.00",
    "n_rooms_sold": 31,
    "n_rooms_on_the_books": 34,
}


@pytest.fixture
def booking() -> dict[str, Any]:
    """Réservation nominale."""
    return dict(NOMINAL_BOOKING)


@pytest.fixture
def inventory() -> dict[str, Any]:
    """Inventaire nominal."""
    return dict(NOMINAL_INVENTORY)


@pytest.fixture
def room_type() -> dict[str, Any]:
    """Type de chambre nominal."""
    return dict(NOMINAL_ROOM_TYPE)


@pytest.fixture
def rate_plan() -> dict[str, Any]:
    """Plan tarifaire nominal."""
    return dict(NOMINAL_RATE_PLAN)


@pytest.fixture
def competitor_rate() -> dict[str, Any]:
    """Tarif concurrent nominal."""
    return dict(NOMINAL_COMPETITOR_RATE)


@pytest.fixture
def event() -> dict[str, Any]:
    """Événement nominal."""
    return dict(NOMINAL_EVENT)


@pytest.fixture
def weather() -> dict[str, Any]:
    """Prévision météo nominale."""
    return dict(NOMINAL_WEATHER)


@pytest.fixture
def manual_booking() -> dict[str, Any]:
    """Ligne de fichier manuel nominale."""
    return dict(NOMINAL_MANUAL_BOOKING)
