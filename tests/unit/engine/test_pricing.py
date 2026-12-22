"""Prix optimal : marge (A3), capacité (A4), bornes métier et grille (A24)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from hotel_pricing_engine.pipeline import price_decisions, run_pipeline
from hotel_pricing_engine.pricing.demand_curve import (
    DemandCurve,
    fit_all_segments,
    fit_segment_curve,
)
from hotel_pricing_engine.pricing.optimizer import (
    PriceDecision,
    enforce_grid_coherence,
    optimal_price_constrained,
)


def curve(
    a: float = 100.0, b: float = -0.5, n: int = 30, key: str = "Interior__1__Semana"
) -> DemandCurve:
    return DemandCurve(segment_key=key, a=a, b=b, r2=0.8, n=n, mean_rooms=40.0, std_rooms=4.0)


# --- Courbe de demande -------------------------------------------------------


@pytest.mark.unit
def test_fit_recovers_a_known_line():
    prices = np.array([50.0, 100.0, 150.0, 200.0])
    fitted = fit_segment_curve(prices, 100 - 0.5 * prices, "k")
    assert fitted.a == pytest.approx(100.0) and fitted.b == pytest.approx(-0.5)
    assert fitted.r2 == pytest.approx(1.0)
    assert fitted.optimal_price == pytest.approx(100.0)
    assert fitted.optimal_revenue() == pytest.approx(5000.0)


@pytest.mark.unit
def test_degenerate_fits_are_refused():
    assert fit_segment_curve(np.array([1.0, 2.0]), np.array([1.0, 2.0]), "k") is None
    assert fit_segment_curve(np.array([5.0, 5.0, 5.0]), np.array([1.0, 2.0, 3.0]), "k") is None


@pytest.mark.unit
def test_positive_slope_has_no_price():
    rising = curve(b=0.2)
    assert rising.optimal_price is None and rising.optimal_revenue() is None
    assert rising.band_prices() == {"baja": None, "media": None, "alta": None}


@pytest.mark.unit
def test_bands_follow_the_margin_optimum():
    bands = curve().band_prices(marginal_cost=20.0)
    assert bands["media"] == pytest.approx(110.0)  # 100 + c/2
    assert bands["baja"] < bands["media"] < bands["alta"]


@pytest.mark.unit
def test_fit_all_segments_skips_small_segments():
    df = pd.DataFrame(
        {
            "_segment_key": ["a"] * 4 + ["b"] * 2,
            "p": [1.0, 2, 3, 4, 1, 2],
            "q": [9.0, 8, 7, 6, 1, 1],
        }
    )
    assert list(fit_all_segments(df, "p", "q")) == ["a"]


# --- Optimiseur --------------------------------------------------------------


@pytest.mark.unit
def test_margin_optimum_is_revenue_optimum_plus_half_the_cost():
    decision = optimal_price_constrained(curve(), n_rooms_available=100, marginal_cost=20.0)
    assert decision.price_revenue_optimum == pytest.approx(100.0)
    assert decision.price == pytest.approx(110.0)
    assert decision.constraints_applied == ("margin_optimum",)
    assert decision.reliability == "reliable"


@pytest.mark.unit
def test_capacity_cap_raises_the_price_to_fill_exactly():
    # À 100 €, la droite vend 50 chambres ; il n'en existe que 30.
    decision = optimal_price_constrained(curve(), n_rooms_available=30)
    assert decision.price == pytest.approx(140.0)
    assert decision.predicted_rooms == pytest.approx(30.0)
    assert "capacity_cap" in decision.constraints_applied


@pytest.mark.unit
def test_business_bounds_and_daily_change_are_traced():
    floor = optimal_price_constrained(curve(), 100, price_floor=120.0)
    assert floor.price == 120.0 and "price_floor" in floor.constraints_applied
    ceiling = optimal_price_constrained(curve(), 100, price_ceiling=80.0)
    assert ceiling.price == 80.0 and "price_ceiling" in ceiling.constraints_applied
    daily = optimal_price_constrained(curve(), 100, prev_day_price=70.0)
    assert daily.price == pytest.approx(80.5)  # 70 × 1,15
    assert "daily_change_limit" in daily.constraints_applied


@pytest.mark.unit
def test_unusable_inputs_give_no_price():
    assert (
        optimal_price_constrained(curve(b=0.1), 100).reason == "pente_non_negative_courbe_invalide"
    )
    assert optimal_price_constrained(curve(), 0).reason == "capacite_nulle"
    with pytest.raises(ValueError, match="négatif"):
        optimal_price_constrained(curve(), 100, marginal_cost=-1.0)


@pytest.mark.unit
def test_few_observations_are_flagged_low_confidence():
    assert optimal_price_constrained(curve(n=8), 100).reliability == "low_confidence"


@pytest.mark.unit
def test_grid_coherence_keeps_the_upper_tier_more_expensive():
    decisions = {
        "std": PriceDecision(price=120.0, constraints_applied=("margin_optimum",)),
        "sea": PriceDecision(price=118.0, constraints_applied=("margin_optimum",)),
        "none": PriceDecision(price=None),
    }
    out = enforce_grid_coherence(decisions, {"std": 1, "sea": 2, "none": 3})
    assert out["sea"].price == 125.0
    assert out["sea"].constraints_applied[-1] == "grid_coherence"
    assert out["std"] == decisions["std"]


# --- Branchement dans le pipeline ------------------------------------------


def _segment_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "tipo": ["Interior", "Interior", "Vista", "Vista"],
            "precio": [100.0, 110.0, 200.0, 210.0],
            "vendidas": [30, 35, 20, 25],
        }
    )


@pytest.mark.unit
def test_capacity_defaults_to_the_observed_maximum():
    curves = {
        "Interior__1__Semana": curve(),
        "Vista__1__Semana": curve(a=400, b=-1.0, key="Vista__1__Semana"),
    }
    decisions, capacities, source = price_decisions(
        curves, _segment_frame(), "tipo", "vendidas", "precio"
    )
    assert source == "maximum_observe"
    assert capacities == {"Interior": 35, "Vista": 25}
    assert "capacity_cap" in decisions["Interior__1__Semana"].constraints_applied


@pytest.mark.unit
def test_explicit_capacity_and_grid_coherence_per_night():
    # Vista est la catégorie la plus chère en médiane : elle doit le rester,
    # mais seulement face à Interior LA MÊME NUIT.
    curves = {
        "Interior__1__Semana": curve(a=300, b=-1.0, key="Interior__1__Semana"),  # optimum 150
        "Vista__1__Semana": curve(a=280, b=-1.0, key="Vista__1__Semana"),  # optimum 140
        "Vista__7__Semana": curve(a=200, b=-1.0, key="Vista__7__Semana"),  # optimum 100, autre nuit
    }
    decisions, capacities, source = price_decisions(
        curves,
        _segment_frame(),
        "tipo",
        "vendidas",
        "precio",
        capacity=500,
        prev_prices={"Vista__7__Semana": 95.0},
    )
    assert source == "parametre" and capacities == {"Interior": 500, "Vista": 500}
    assert decisions["Vista__1__Semana"].price == pytest.approx(155.0)
    assert "grid_coherence" in decisions["Vista__1__Semana"].constraints_applied
    assert decisions["Vista__7__Semana"].price == pytest.approx(100.0)
    assert "grid_coherence" not in decisions["Vista__7__Semana"].constraints_applied


@pytest.mark.unit
def test_pipeline_returns_a_decision_per_curve(demo_csv):
    result = run_pipeline(str(demo_csv), marginal_cost=25.0)
    assert set(result["decisions"]) == set(result["curves"])
    decision = result["decisions"]["Interior__1__Semana"]
    assert decision.price_margin_optimum == pytest.approx(
        decision.price_revenue_optimum + 12.5, abs=0.01
    )
