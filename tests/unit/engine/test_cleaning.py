"""Nettoyage : règles d'exclusion, et pouvoir de détection des atypiques (A1)."""

from __future__ import annotations

import pandas as pd
import pytest
from hotel_pricing_engine.ingestion.cleaning import clean_bookings, robust_price_outliers

COLS = {"price_col": "precio", "sold_col": "habitaciones_vendidas", "date_col": "fecha"}


def _with_price(
    demo_df: pd.DataFrame, month: int, room: str, price: float
) -> tuple[pd.DataFrame, int]:
    df = demo_df.copy()
    dates = pd.to_datetime(df["fecha"])
    target = df.index[(dates.dt.month == month) & (df["tipo_habitacion"] == room)][0]
    df.loc[target, "precio"] = price
    return df, target


def _old_global_rule_flags(df: pd.DataFrame, idx: int) -> bool:
    mean, std = df["precio"].mean(), df["precio"].std()
    return abs(df.loc[idx, "precio"] - mean) > 3 * std


@pytest.mark.unit
def test_clean_demo_data_has_no_false_positive(demo_df):
    out = clean_bookings(demo_df, room_type_col="tipo_habitacion", **COLS)
    assert not out["_excluded"].any()


@pytest.mark.unit
@pytest.mark.parametrize("price", [400.0, 5.0])
def test_anomaly_missed_by_the_global_rule_is_caught_per_segment(demo_df, price):
    # Avril, chambre Interior : médiane ≈ 171 €. 400 € et 5 € restent dans les
    # bornes globales [-72,6 ; 509,8] : l'ancienne règle les laissait passer.
    df, idx = _with_price(demo_df, month=4, room="Interior", price=price)
    assert not _old_global_rule_flags(df, idx)

    out = clean_bookings(df, room_type_col="tipo_habitacion", **COLS)
    assert out.loc[idx, "_excluded"]
    assert out.loc[idx, "_exclusion_reason"] == "prix_atypique_segment"
    assert out["_excluded"].sum() == 1


@pytest.mark.unit
def test_segments_too_small_are_not_tested():
    df = pd.DataFrame(
        {"fecha": pd.to_datetime(["2025-01-01"] * 11), "precio": [100.0] * 10 + [900.0]}
    )
    assert not robust_price_outliers(df, "precio", "fecha").any()


@pytest.mark.unit
def test_zero_mad_marks_nothing():
    df = pd.DataFrame(
        {"fecha": pd.to_datetime(["2025-01-01"] * 20), "precio": [100.0] * 19 + [900.0]}
    )
    assert not robust_price_outliers(df, "precio", "fecha").any()


@pytest.mark.unit
def test_month_only_segmentation_when_room_type_is_unknown():
    prices = [100.0 + (i % 5) for i in range(30)] + [400.0]
    df = pd.DataFrame({"fecha": pd.to_datetime(["2025-03-10"] * 31), "precio": prices})
    flags = robust_price_outliers(df, "precio", "fecha")
    assert flags.tolist() == [False] * 30 + [True]


@pytest.mark.unit
def test_hard_rules_keep_the_first_reason():
    df = pd.DataFrame(
        {
            "fecha": ["2025-01-01", "pas une date", "2025-01-03", "2025-01-04", "2025-01-05"],
            "precio": [100, 100, -1, "abc", 100],
            "habitaciones_vendidas": [5, 5, 5, 5, 80],
        }
    )
    out = clean_bookings(df, capacity=50, **COLS)
    assert out["_exclusion_reason"].tolist() == [
        "",
        "fecha_invalida",
        "valor_no_numerico_o_negativo",
        "valor_no_numerico_o_negativo",
        "excede_capacidad",
    ]
    # Règle R1 : rien n'est supprimé, tout est marqué.
    assert len(out) == len(df)
