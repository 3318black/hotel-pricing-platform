"""
Modelo de pronostico de demanda -- Gradient Boosting de scikit-learn.
REGLA DE ORO: es GradientBoostingRegressor, nunca XGBoost.

Variables (siguiendo el TFM):
  - habitaciones en libros (on-the-books)
  - clase de habitacion
  - mes (seno y coseno, para que sea ciclico)
  - parte de la semana (entre semana / fin de semana)
  - dia de la semana

Validacion: siempre sobre noches nunca vistas (split temporal por defecto,
tambien se ofrece split aleatorio para contrastar).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

FEATURES_NUMERIC = [
    "on_the_books",
    "month_sin",
    "month_cos",
    "is_weekend",
    "day_of_week",
]

# Le type de chambre reste une colonne brute : l'encodage one-hot est fait par le
# modèle lui-même (voir `make_model`), jamais par `build_features`.
ROOM_FEATURE = "room"


def build_features(
    df: pd.DataFrame, date_col: str, room_type_col: str, otb_col: str
) -> pd.DataFrame:
    df = df.copy()
    dt = df[date_col]
    df["month_sin"] = np.sin(2 * np.pi * dt.dt.month / 12)
    df["month_cos"] = np.cos(2 * np.pi * dt.dt.month / 12)
    df["is_weekend"] = dt.dt.dayofweek.isin([5, 6]).astype(int)
    df["day_of_week"] = dt.dt.dayofweek
    df["on_the_books"] = df[otb_col]
    df[ROOM_FEATURE] = df[room_type_col].astype(str)
    return df[[*FEATURES_NUMERIC, ROOM_FEATURE]]


def make_model(
    n_estimators: int = 100,
    learning_rate: float = 0.1,
    max_depth: int = 3,
    random_state: int = 42,
) -> Pipeline:
    """Encodeur et régresseur dans un seul objet, sérialisé d'un bloc.

    Corrige le constat A9. `pd.get_dummies` dérivait les colonnes des catégories
    présentes dans les données : un modèle entraîné sur deux types de chambre et
    interrogé sur un seul levait `ValueError: The feature names should match`.
    Un type de chambre retiré du PMS cassait donc l'inférence en production.
    L'encodeur appris à l'entraînement fige le schéma ; `handle_unknown="ignore"`
    encode une catégorie inconnue en zéros au lieu d'échouer.

    L'ordre des colonnes (numériques, puis types de chambre triés) est celui que
    produisait `get_dummies` : le modèle appris est identique, à l'octet près.
    """
    encoder = ColumnTransformer(
        [
            ("numeric", "passthrough", FEATURES_NUMERIC),
            ("room", OneHotEncoder(handle_unknown="ignore", sparse_output=False), [ROOM_FEATURE]),
        ],
        verbose_feature_names_out=False,
    )
    regressor = GradientBoostingRegressor(
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        max_depth=max_depth,
        random_state=random_state,
    )
    return Pipeline([("encode", encoder), ("regress", regressor)])


@dataclass
class TrainResult:
    model: Pipeline
    mae_train: float
    mae_test: float
    feature_importances: pd.Series
    feature_names: list


def train_gradient_boosting(
    X: pd.DataFrame,
    y: pd.Series,
    n_estimators: int = 100,
    learning_rate: float = 0.1,
    max_depth: int = 3,
    random_state: int = 42,
    test_size: float = 0.2,
    temporal_order: pd.Series | None = None,
) -> TrainResult:
    if temporal_order is not None:
        order = temporal_order.argsort()
        split_idx = int(len(X) * (1 - test_size))
        train_idx, test_idx = order[:split_idx], order[split_idx:]
        X_train, X_test = X.iloc[train_idx], X.iloc[test_idx]
        y_train, y_test = y.iloc[train_idx], y.iloc[test_idx]
    else:
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=test_size, random_state=random_state
        )

    model = make_model(n_estimators, learning_rate, max_depth, random_state)
    model.fit(X_train, y_train)

    mae_train = mean_absolute_error(y_train, model.predict(X_train))
    mae_test = mean_absolute_error(y_test, model.predict(X_test))

    feature_names = list(model.named_steps["encode"].get_feature_names_out())
    importances = pd.Series(
        model.named_steps["regress"].feature_importances_, index=feature_names
    ).sort_values(ascending=False)

    return TrainResult(
        model=model,
        mae_train=mae_train,
        mae_test=mae_test,
        feature_importances=importances,
        feature_names=feature_names,
    )


def pickup_baseline_mae(
    on_the_books: pd.Series, historical_pickup: pd.Series, actual_final: pd.Series
) -> float:
    """Metodo clasico del sector: prediccion = on_the_books + pickup historico.
    Sirve de referencia para demostrar la mejora del modelo (objetivo: mitad del error)."""
    prediction = on_the_books + historical_pickup
    return mean_absolute_error(actual_final, prediction)
