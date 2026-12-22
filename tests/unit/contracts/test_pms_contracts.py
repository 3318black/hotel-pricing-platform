"""Contrats PMS : cas nominal et cas limites."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from pipelines.contracts.pms.booking_v1 import BookingV1
from pipelines.contracts.pms.inventory_v1 import InventoryV1
from pipelines.contracts.pms.rate_plan_v1 import RatePlanV1
from pipelines.contracts.pms.room_type_v1 import RoomTypeV1

pytestmark = pytest.mark.unit


# ─── BookingV1 ────────────────────────────────────────────────────────────


def test_booking_nominal(booking: dict[str, Any]) -> None:
    b = BookingV1.model_validate(booking)
    assert b.length_of_stay_nights == 3
    assert b.lead_time_days == 74
    # Règle R9 : le montant reste un Decimal exact de bout en bout.
    assert b.amt_total == Decimal("540.00")
    assert isinstance(b.amt_total, Decimal)


def test_booking_rejects_checkout_before_checkin(booking: dict[str, Any]) -> None:
    booking["check_out_date"] = "2026-08-14"
    with pytest.raises(ValidationError, match="check_out_date"):
        BookingV1.model_validate(booking)


def test_booking_rejects_implausible_stay_length(booking: dict[str, Any]) -> None:
    booking["check_out_date"] = "2027-09-14"
    with pytest.raises(ValidationError, match="erreur de date"):
        BookingV1.model_validate(booking)


def test_booking_rejects_cancelled_without_timestamp(booking: dict[str, Any]) -> None:
    booking["status"] = "cancelled"
    with pytest.raises(ValidationError, match="cancelled_at_utc"):
        BookingV1.model_validate(booking)


def test_booking_rejects_commission_above_total(booking: dict[str, Any]) -> None:
    booking["amt_commission"] = "600.00"
    with pytest.raises(ValidationError, match="commission"):
        BookingV1.model_validate(booking)


def test_booking_rejects_naive_datetime(booking: dict[str, Any]) -> None:
    """Règle R10 : un horodatage sans fuseau est ambigu, donc refusé."""
    booking["created_at_utc"] = "2026-06-01T10:15:00"
    with pytest.raises(ValidationError, match="created_at_utc"):
        BookingV1.model_validate(booking)


def test_booking_rejects_unknown_field(booking: dict[str, Any]) -> None:
    """`extra=\"forbid\"` : un champ ajouté par la source doit se voir."""
    booking["loyalty_points"] = 250
    with pytest.raises(ValidationError, match="loyalty_points"):
        BookingV1.model_validate(booking)


def test_booking_rejects_active_reservation_without_occupant(booking: dict[str, Any]) -> None:
    booking["n_adults"] = 0
    booking["n_children"] = 0
    with pytest.raises(ValidationError, match="occupant"):
        BookingV1.model_validate(booking)


def test_booking_to_bronze_dict_is_json_safe(booking: dict[str, Any]) -> None:
    """Les montants sortent en chaîne, jamais en float (règle R9)."""
    payload = BookingV1.model_validate(booking).to_bronze_dict()
    assert payload["_contract_version"] == "pms.booking.v1"
    assert payload["amt_total"] == "540.00"
    assert not isinstance(payload["amt_total"], float)


# ─── InventoryV1 ──────────────────────────────────────────────────────────


def test_inventory_nominal(inventory: dict[str, Any]) -> None:
    inv = InventoryV1.model_validate(inventory)
    assert inv.n_rooms_available == 7
    assert inv.occupancy_rate == pytest.approx(31 / 38)


def test_inventory_rejects_sold_above_sellable(inventory: dict[str, Any]) -> None:
    inventory["n_rooms_sold"] = 39
    with pytest.raises(ValidationError, match="vendues"):
        InventoryV1.model_validate(inventory)


def test_inventory_rejects_out_of_order_above_total(inventory: dict[str, Any]) -> None:
    inventory["n_rooms_out_of_order"] = 41
    with pytest.raises(ValidationError, match="hors service"):
        InventoryV1.model_validate(inventory)


def test_inventory_rejects_negative_sold(inventory: dict[str, Any]) -> None:
    inventory["n_rooms_sold"] = -1
    with pytest.raises(ValidationError, match="n_rooms_sold"):
        InventoryV1.model_validate(inventory)


def test_inventory_rejects_missing_stay_date(inventory: dict[str, Any]) -> None:
    del inventory["stay_date"]
    with pytest.raises(ValidationError, match="stay_date"):
        InventoryV1.model_validate(inventory)


def test_inventory_rejects_unknown_source_system(inventory: dict[str, Any]) -> None:
    inventory["source_system"] = "protel"
    with pytest.raises(ValidationError, match="source_system"):
        InventoryV1.model_validate(inventory)


def test_inventory_fully_out_of_order_has_zero_occupancy(inventory: dict[str, Any]) -> None:
    """Aucune division par zéro quand tout le parc est hors service."""
    inventory["n_rooms_out_of_order"] = 40
    inventory["n_rooms_sold"] = 0
    assert InventoryV1.model_validate(inventory).occupancy_rate == 0.0


# ─── RoomTypeV1 ───────────────────────────────────────────────────────────


def test_room_type_nominal(room_type: dict[str, Any]) -> None:
    rt = RoomTypeV1.model_validate(room_type)
    assert rt.has_sea_view is True
    assert rt.amt_base_price == Decimal("260.00")


def test_room_type_rejects_zero_base_price(room_type: dict[str, Any]) -> None:
    room_type["amt_base_price"] = "0.00"
    with pytest.raises(ValidationError, match="courbe de demande"):
        RoomTypeV1.model_validate(room_type)


def test_room_type_rejects_zero_occupancy(room_type: dict[str, Any]) -> None:
    room_type["max_occupancy"] = 0
    with pytest.raises(ValidationError, match="max_occupancy"):
        RoomTypeV1.model_validate(room_type)


def test_room_type_rejects_malformed_currency(room_type: dict[str, Any]) -> None:
    room_type["currency_code"] = "eur"
    with pytest.raises(ValidationError, match="currency_code"):
        RoomTypeV1.model_validate(room_type)


def test_room_type_rejects_empty_name(room_type: dict[str, Any]) -> None:
    room_type["room_type_name"] = "   "
    with pytest.raises(ValidationError, match="room_type_name"):
        RoomTypeV1.model_validate(room_type)


def test_room_type_rejects_excessive_decimal_places(room_type: dict[str, Any]) -> None:
    """Un montant au millième trahit une conversion depuis un float."""
    room_type["amt_base_price"] = "260.123"
    with pytest.raises(ValidationError, match="amt_base_price"):
        RoomTypeV1.model_validate(room_type)


# ─── RatePlanV1 ───────────────────────────────────────────────────────────


def test_rate_plan_nominal(rate_plan: dict[str, Any]) -> None:
    rp = RatePlanV1.model_validate(rate_plan)
    assert rp.is_refundable is True
    assert rp.max_length_of_stay == 14


def test_rate_plan_rejects_inverted_stay_bounds(rate_plan: dict[str, Any]) -> None:
    rate_plan["min_length_of_stay"] = 7
    rate_plan["max_length_of_stay"] = 3
    with pytest.raises(ValidationError, match="max_length_of_stay"):
        RatePlanV1.model_validate(rate_plan)


def test_rate_plan_rejects_zero_min_stay(rate_plan: dict[str, Any]) -> None:
    rate_plan["min_length_of_stay"] = 0
    with pytest.raises(ValidationError, match="min_length_of_stay"):
        RatePlanV1.model_validate(rate_plan)


def test_rate_plan_rejects_missing_refundable_flag(rate_plan: dict[str, Any]) -> None:
    """`is_refundable` n'a pas de défaut : le supposer serait un risque métier."""
    del rate_plan["is_refundable"]
    with pytest.raises(ValidationError, match="is_refundable"):
        RatePlanV1.model_validate(rate_plan)


def test_rate_plan_rejects_negative_advance_purchase(rate_plan: dict[str, Any]) -> None:
    rate_plan["advance_purchase_days"] = -1
    with pytest.raises(ValidationError, match="advance_purchase_days"):
        RatePlanV1.model_validate(rate_plan)


def test_rate_plan_rejects_unknown_field(rate_plan: dict[str, Any]) -> None:
    rate_plan["cancellation_hours"] = 48
    with pytest.raises(ValidationError, match="cancellation_hours"):
        RatePlanV1.model_validate(rate_plan)
