"""Fixtures du moteur de tarification."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

DEMO_CSV = (
    Path(__file__).resolve().parents[3]
    / "engine"
    / "hotel_pricing_engine"
    / "demo"
    / "demo_bookings.csv"
)


@pytest.fixture(scope="session")
def demo_csv() -> Path:
    return DEMO_CSV


@pytest.fixture(scope="session")
def demo_df() -> pd.DataFrame:
    return pd.read_csv(DEMO_CSV)
