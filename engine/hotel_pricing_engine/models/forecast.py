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
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import train_test_split

FEATURES_NUMERIC = [
    "on_the_books",
    "month_sin",
    "month_cos",
    "is_weekend",
    "day_of_week",
]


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
    room_dummies = pd.get_dummies(df[room_type_col], prefix="room")
    X = pd.concat([df[FEATURES_NUMERIC], room_dummies], axis=1)
    return X


@dataclass
class TrainResult:
    model: GradientBoostingRegressor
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

    model = GradientBoostingRegressor(
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        max_depth=max_depth,
        random_state=random_state,
    )
    model.fit(X_train, y_train)

    mae_train = mean_absolute_error(y_train, model.predict(X_train))
    mae_test = mean_absolute_error(y_test, model.predict(X_test))

    importances = pd.Series(model.feature_importances_, index=X.columns).sort_values(
        ascending=False
    )

    return TrainResult(
        model=model,
        mae_train=mae_train,
        mae_test=mae_test,
        feature_importances=importances,
        feature_names=list(X.columns),
    )


def pickup_baseline_mae(
    on_the_books: pd.Series, historical_pickup: pd.Series, actual_final: pd.Series
) -> float:
    """Metodo clasico del sector: prediccion = on_the_books + pickup historico.
    Sirve de referencia para demostrar la mejora del modelo (objetivo: mitad del error)."""
    prediction = on_the_books + historical_pickup
    return mean_absolute_error(actual_final, prediction)
