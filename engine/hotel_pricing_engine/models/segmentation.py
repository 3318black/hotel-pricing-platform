"""
Segmentation : tipo de habitacion x mes x (entre semana / fin de semana).
Fidele a la logique du TFM (48 segmentos = 2 x 12 x 2 pour l'exemple Miami ;
le nombre reel depend du nombre de tipos de habitacion du hotel).
Los segmentos con muy pocas observaciones se agrupan al patron estacional
general en vez de construir una curva sobre ruido.
"""

from __future__ import annotations

import pandas as pd

MIN_OBS_PER_SEGMENT = 5


def add_segment_columns(df: pd.DataFrame, date_col: str, room_type_col: str) -> pd.DataFrame:
    df = df.copy()
    df["_month"] = df[date_col].dt.month
    df["_is_weekend"] = df[date_col].dt.dayofweek.isin([5, 6])
    df["_segment_key"] = (
        df[room_type_col].astype(str)
        + "__"
        + df["_month"].astype(str)
        + "__"
        + df["_is_weekend"].map({True: "FDS", False: "Semana"})
    )
    return df


def segment_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Retourne le nombre d'observations par segment, et marque les segments
    trop petits (< MIN_OBS_PER_SEGMENT) pour fallback vers le patron general."""
    counts = df.groupby("_segment_key").size().rename("n_obs").reset_index()
    counts["reliable"] = counts["n_obs"] >= MIN_OBS_PER_SEGMENT
    return counts.sort_values("n_obs", ascending=False)


def general_seasonal_pattern(df: pd.DataFrame, sold_col: str) -> pd.Series:
    """Patron estacional general (por mes), usado comme repli pour les
    segments con pocos datos."""
    return df.groupby("_month")[sold_col].mean()
