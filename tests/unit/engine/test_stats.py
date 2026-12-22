"""ANOVA et repli saisonnier."""

from __future__ import annotations

import pandas as pd
import pytest
from hotel_pricing_engine.models.segmentation import general_seasonal_pattern
from hotel_pricing_engine.stats.anova import anova_effect, rank_factors


def test_anova_needs_two_groups() -> None:
    df = pd.DataFrame({"tipo": ["A"] * 5, "ingresos": [1.0, 2, 3, 4, 5]})
    assert anova_effect(df, "tipo", "ingresos")["p_value"] is None


def test_anova_ranks_the_factor_that_separates_revenue_first() -> None:
    df = pd.DataFrame(
        {
            "tipo": ["A", "A", "A", "B", "B", "B"] * 2,
            "dia": ["L", "M"] * 6,
            "ingresos": [10.0, 11, 10, 50, 51, 50] * 2,
        }
    )
    ranking = rank_factors(df, ["dia", "tipo"], "ingresos")
    assert ranking.iloc[0]["factor"] == "tipo"
    assert ranking.iloc[0]["eta_sq"] == pytest.approx(1.0, abs=0.01)


def test_seasonal_fallback_averages_by_month() -> None:
    df = pd.DataFrame({"_month": [1, 1, 2], "vendidas": [10, 20, 5]})
    assert general_seasonal_pattern(df, "vendidas").to_dict() == {1: 15.0, 2: 5.0}
