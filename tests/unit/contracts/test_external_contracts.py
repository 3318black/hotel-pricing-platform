"""Contrats externes : cas nominal et cas limites.

Les cas les plus importants de ce fichier sont ceux qui refusent une
information postérieure à la décision. La règle R4 est habituellement traitée
dans la couche ML ; l'appliquer dès le contrat la rend impossible à contourner
par distraction.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from pipelines.contracts.external.competitor_rate_v1 import CompetitorRateV1
from pipelines.contracts.external.event_v1 import EventV1
from pipelines.contracts.external.weather_v1 import WeatherV1

pytestmark = pytest.mark.unit


# ─── CompetitorRateV1 ─────────────────────────────────────────────────────


def test_competitor_rate_nominal(competitor_rate: dict[str, Any]) -> None:
    cr = CompetitorRateV1.model_validate(competitor_rate)
    assert cr.days_before_stay == 15
    assert cr.amt_rate == Decimal("312.00")


def test_competitor_rate_rejects_snapshot_after_stay(competitor_rate: dict[str, Any]) -> None:
    """Règle R4 : un relevé postérieur au séjour est de l'information du futur."""
    competitor_rate["snapshot_date"] = "2026-08-20"
    with pytest.raises(ValidationError, match="non disponible à la décision"):
        CompetitorRateV1.model_validate(competitor_rate)


def test_competitor_rate_rejects_missing_rate_when_not_sold_out(
    competitor_rate: dict[str, Any],
) -> None:
    competitor_rate["amt_rate"] = None
    competitor_rate["is_sold_out"] = False
    with pytest.raises(ValidationError, match="relevé incomplet"):
        CompetitorRateV1.model_validate(competitor_rate)


def test_competitor_rate_accepts_sold_out_without_rate(
    competitor_rate: dict[str, Any],
) -> None:
    """Un concurrent complet n'a pas de prix : c'est une information, pas un trou."""
    competitor_rate["amt_rate"] = None
    competitor_rate["is_sold_out"] = True
    assert CompetitorRateV1.model_validate(competitor_rate).amt_rate is None


def test_competitor_rate_rejects_implausible_rate(competitor_rate: dict[str, Any]) -> None:
    competitor_rate["amt_rate"] = "99999999.00"
    with pytest.raises(ValidationError, match="implausible"):
        CompetitorRateV1.model_validate(competitor_rate)


def test_competitor_rate_rejects_negative_rate(competitor_rate: dict[str, Any]) -> None:
    competitor_rate["amt_rate"] = "-10.00"
    with pytest.raises(ValidationError, match="amt_rate"):
        CompetitorRateV1.model_validate(competitor_rate)


def test_competitor_rate_accepts_same_day_snapshot(competitor_rate: dict[str, Any]) -> None:
    """Un relevé le jour même reste exploitable pour la vente de dernière minute."""
    competitor_rate["snapshot_date"] = competitor_rate["stay_date"]
    assert CompetitorRateV1.model_validate(competitor_rate).days_before_stay == 0


# ─── EventV1 ──────────────────────────────────────────────────────────────


def test_event_nominal(event: dict[str, Any]) -> None:
    ev = EventV1.model_validate(event)
    assert ev.impact_rank == 78
    assert ev.predicted_attendance == 25_000


def test_event_rejects_end_before_start(event: dict[str, Any]) -> None:
    event["end_date"] = "2026-08-10"
    with pytest.raises(ValidationError, match="end_date"):
        EventV1.model_validate(event)


def test_event_rejects_excessive_duration(event: dict[str, Any]) -> None:
    event["end_date"] = "2027-08-17"
    with pytest.raises(ValidationError, match="saisonnalité"):
        EventV1.model_validate(event)


def test_event_rejects_lonely_latitude(event: dict[str, Any]) -> None:
    event["longitude"] = None
    with pytest.raises(ValidationError, match="ensemble"):
        EventV1.model_validate(event)


def test_event_rejects_out_of_range_impact_rank(event: dict[str, Any]) -> None:
    event["impact_rank"] = 101
    with pytest.raises(ValidationError, match="impact_rank"):
        EventV1.model_validate(event)


def test_event_rejects_malformed_country_code(event: dict[str, Any]) -> None:
    event["country_code"] = "FRA"
    with pytest.raises(ValidationError, match="country_code"):
        EventV1.model_validate(event)


def test_event_rejects_impossible_latitude(event: dict[str, Any]) -> None:
    event["latitude"] = 91.0
    with pytest.raises(ValidationError, match="latitude"):
        EventV1.model_validate(event)


# ─── WeatherV1 ────────────────────────────────────────────────────────────


def test_weather_nominal(weather: dict[str, Any]) -> None:
    w = WeatherV1.model_validate(weather)
    assert w.horizon_days == 6


def test_weather_rejects_observation_disguised_as_forecast(weather: dict[str, Any]) -> None:
    """Règle R4 : un relevé daté avant sa publication est un observé."""
    weather["forecast_date"] = "2026-07-25"
    with pytest.raises(ValidationError, match="relevé observé"):
        WeatherV1.model_validate(weather)


def test_weather_rejects_horizon_beyond_forecast_skill(weather: dict[str, Any]) -> None:
    weather["forecast_date"] = "2026-09-30"
    with pytest.raises(ValidationError, match="valeur"):
        WeatherV1.model_validate(weather)


def test_weather_rejects_inverted_temperatures(weather: dict[str, Any]) -> None:
    weather["temp_min_c"] = 32.0
    weather["temp_max_c"] = 18.0
    with pytest.raises(ValidationError, match="temp_max_c"):
        WeatherV1.model_validate(weather)


def test_weather_rejects_negative_precipitation(weather: dict[str, Any]) -> None:
    weather["precipitation_mm"] = -1.0
    with pytest.raises(ValidationError, match="precipitation_mm"):
        WeatherV1.model_validate(weather)


def test_weather_rejects_impossible_temperature(weather: dict[str, Any]) -> None:
    weather["temp_max_c"] = 120.0
    with pytest.raises(ValidationError, match="temp_max_c"):
        WeatherV1.model_validate(weather)


def test_weather_accepts_same_day_forecast(weather: dict[str, Any]) -> None:
    weather["forecast_date"] = weather["snapshot_date"]
    assert WeatherV1.model_validate(weather).horizon_days == 0
