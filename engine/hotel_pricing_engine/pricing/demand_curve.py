"""
Curva de demanda por segmento (recta) y calculo del precio optimo.
Ingreso = precio x habitaciones_vendidas. Con demanda lineal (rooms = a + b*price,
b<0), el ingreso es una parabola y su maximo esta en precio = -a/(2b).
Se generan las 3 versiones (baja, media, alta = -1DT, media, +1DT) descritas
en el TFM.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Une droite a deux parametres exige au moins trois points pour laisser un
# degre de liberte au calcul du R2.
MIN_POINTS_FOR_FIT = 3


@dataclass
class DemandCurve:
    segment_key: str
    a: float  # intercepto
    b: float  # pendiente (elasticidad, negativa)
    r2: float
    n: int
    mean_rooms: float
    std_rooms: float

    @property
    def optimal_price(self) -> float | None:
        if self.b >= 0:
            return None
        return -self.a / (2 * self.b)

    def optimal_revenue(self) -> float | None:
        p = self.optimal_price
        if p is None:
            return None
        rooms = max(self.a + self.b * p, 0)
        return p * rooms

    def band_prices(self, marginal_cost: float = 0.0) -> dict[str, float | None]:
        """Las tres versiones +-1 DT descritas en el TFM: comparten la
        elasticidad (b) pero desplazan el intercepto (a) segun la fuerza
        de demanda de la noche.

        `None` signale une pente positive : la droite de demande n'a alors pas
        d'optimum, et aucun prix ne doit etre affiche.

        Avec un coût marginal `c`, les bandes encadrent l'optimum de MARGE,
        décalé de `c/2` par rapport à l'optimum de revenu (constat A3, voir
        `pricing/optimizer.py`). À `c = 0`, elles sont celles du TFM.
        """
        bands: dict[str, float | None] = {}
        shifts = [("baja", -self.std_rooms), ("media", 0.0), ("alta", self.std_rooms)]
        for label, shift in shifts:
            a_shift = self.a + shift
            if self.b >= 0:
                bands[label] = None
                continue
            price = -a_shift / (2 * self.b) + marginal_cost / 2
            bands[label] = round(price, 2)
        return bands


def fit_segment_curve(
    prices: np.ndarray, rooms: np.ndarray, segment_key: str
) -> DemandCurve | None:
    n = len(prices)
    if n < MIN_POINTS_FOR_FIT:
        return None
    x, y = np.asarray(prices, dtype=float), np.asarray(rooms, dtype=float)
    denom = n * np.sum(x * x) - np.sum(x) ** 2
    if denom == 0:
        return None
    b = (n * np.sum(x * y) - np.sum(x) * np.sum(y)) / denom
    a = (np.sum(y) - b * np.sum(x)) / n
    y_hat = a + b * x
    ss_res = np.sum((y - y_hat) ** 2)
    ss_tot = np.sum((y - y.mean()) ** 2)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return DemandCurve(
        segment_key=segment_key,
        a=a,
        b=b,
        r2=r2,
        n=n,
        mean_rooms=y.mean(),
        std_rooms=y.std(ddof=1) if n > 1 else 0.0,
    )


def fit_all_segments(df: pd.DataFrame, price_col: str, sold_col: str) -> dict[str, DemandCurve]:
    curves = {}
    for key, g in df.groupby("_segment_key"):
        curve = fit_segment_curve(g[price_col].values, g[sold_col].values, key)
        if curve is not None:
            curves[key] = curve
    return curves
