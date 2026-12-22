"""Modèle de prévision : schéma de colonnes figé (A9) et validation temporelle."""

from __future__ import annotations

import pickle

import numpy as np
import pandas as pd
import pytest
from hotel_pricing_engine.models.forecast import (
    build_features,
    pickup_baseline_mae,
    train_gradient_boosting,
)
from sklearn.ensemble import GradientBoostingRegressor


def _bookings(n: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    return pd.DataFrame(
        {
            "fecha": pd.date_range("2025-01-01", periods=n, freq="D"),
            "tipo": ["Interior", "Vista al mar"] * (n // 2),
            "otb": rng.integers(0, 30, n),
            "vendidas": rng.integers(10, 60, n),
        }
    )


@pytest.fixture(scope="module")
def trained():
    df = _bookings()
    features = build_features(df, "fecha", "tipo", "otb")
    return df, train_gradient_boosting(features, df["vendidas"], temporal_order=df["fecha"])


@pytest.mark.unit
def test_model_is_scikit_learn_gradient_boosting(trained):
    # Règle R2 : GradientBoostingRegressor, jamais XGBoost.
    _, result = trained
    assert isinstance(result.model.named_steps["regress"], GradientBoostingRegressor)


@pytest.mark.unit
def test_inference_on_a_single_room_type_works(trained):
    # Reproduction de A9 : entraîné sur deux catégories, interrogé sur une seule.
    df, result = trained
    only_interior = df[df["tipo"] == "Interior"].head(5)
    predictions = result.model.predict(build_features(only_interior, "fecha", "tipo", "otb"))
    assert predictions.shape == (5,)


@pytest.mark.unit
def test_unknown_room_type_is_encoded_instead_of_failing(trained):
    df, result = trained
    new_category = df.head(3).assign(tipo="Suite")
    predictions = result.model.predict(build_features(new_category, "fecha", "tipo", "otb"))
    assert np.isfinite(predictions).all()


@pytest.mark.unit
def test_feature_names_keep_the_historical_naming(trained):
    _, result = trained
    assert result.feature_names == [
        "on_the_books",
        "month_sin",
        "month_cos",
        "is_weekend",
        "day_of_week",
        "room_Interior",
        "room_Vista al mar",
    ]
    assert set(result.feature_importances.index) == set(result.feature_names)


@pytest.mark.unit
def test_serialized_model_carries_its_encoder(trained):
    df, result = trained
    restored = pickle.loads(pickle.dumps(result.model))  # noqa: S301 - objet produit par le test
    features = build_features(df.head(4), "fecha", "tipo", "otb")
    np.testing.assert_array_equal(restored.predict(features), result.model.predict(features))


@pytest.mark.unit
def test_random_split_is_available_for_comparison():
    df = _bookings()
    features = build_features(df, "fecha", "tipo", "otb")
    result = train_gradient_boosting(features, df["vendidas"])
    assert result.mae_train >= 0 and result.mae_test >= 0


@pytest.mark.unit
def test_pickup_baseline_mae():
    otb = pd.Series([10, 20])
    pickup = pd.Series([5, 5])
    actual = pd.Series([16, 24])
    assert pickup_baseline_mae(otb, pickup, actual) == pytest.approx(1.0)
