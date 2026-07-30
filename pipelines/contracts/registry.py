"""Registre de tous les contrats de données.

Point unique d'énumération : l'export JSON Schema, les tests et la
documentation partent d'ici. Un contrat ajouté sans être enregistré n'est ni
exporté ni testé — le test `test_every_contract_is_registered` le détecte.
"""

from __future__ import annotations

from pipelines.contracts.base import ContractBase
from pipelines.contracts.external.competitor_rate_v1 import CompetitorRateV1
from pipelines.contracts.external.event_v1 import EventV1
from pipelines.contracts.external.weather_v1 import WeatherV1
from pipelines.contracts.files.manual_bookings_v1 import ManualBookingsV1
from pipelines.contracts.pms.booking_v1 import BookingV1
from pipelines.contracts.pms.inventory_v1 import InventoryV1
from pipelines.contracts.pms.rate_plan_v1 import RatePlanV1
from pipelines.contracts.pms.room_type_v1 import RoomTypeV1

ALL_CONTRACTS: tuple[type[ContractBase], ...] = (
    BookingV1,
    InventoryV1,
    RoomTypeV1,
    RatePlanV1,
    CompetitorRateV1,
    EventV1,
    WeatherV1,
    ManualBookingsV1,
)

CONTRACTS_BY_VERSION: dict[str, type[ContractBase]] = {
    contract.CONTRACT_VERSION: contract for contract in ALL_CONTRACTS
}

__all__ = [
    "ALL_CONTRACTS",
    "CONTRACTS_BY_VERSION",
    "BookingV1",
    "CompetitorRateV1",
    "EventV1",
    "InventoryV1",
    "ManualBookingsV1",
    "RatePlanV1",
    "RoomTypeV1",
    "WeatherV1",
]
