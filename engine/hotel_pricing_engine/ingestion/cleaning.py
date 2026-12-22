"""
Nettoyage des donnees de reservation.
Chaque exclusion est marquee ET journalisee (audit), jamais juste supprimee
en silence -- coherent avec le principe du TFM.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from hotel_pricing_engine.audit.log import AuditLog

# Règle 3 — prix atypiques, corrigée (constat A1 de l'Annexe A).
#
# L'ancienne règle comparait chaque prix à ±3 écarts-types du prix GLOBAL. Sur
# les 15 330 lignes de démonstration, elle n'excluait rien : bornes
# [-72,6 ; 509,8] pour une amplitude réelle [21,7 ; 503,9]. L'écart-type global
# mélange la variance entre segments (saison, catégorie : du signal métier) au
# bruit intra-segment, et vaut 2,5 fois ce dernier. C'est l'effet de masquage.
#
# Même algorithme que pipelines/quality/outliers.py, réécrit en pandas car le
# moteur n'importe pas polars (règle R3) : médiane et MAD, robustes aux
# atypiques qu'elles servent à détecter, calculées par segment.

# Sous hypothèse gaussienne, MAD × 1,4826 estime l'écart-type.
MAD_TO_SIGMA = 1.4826
# 3,5 sur un score z robuste ≈ 0,05 % de faux positifs gaussiens.
ROBUST_Z_THRESHOLD = 3.5
# En dessous de 12 observations, la MAD n'est pas fiable : mieux vaut ne rien
# exclure que d'exclure un vrai prix.
MIN_ROWS_PER_SEGMENT = 12


def robust_price_outliers(
    df: pd.DataFrame,
    price_col: str,
    date_col: str,
    room_type_col: str | None = None,
) -> pd.Series:
    """Marque les prix atypiques par score z robuste, segment par segment.

    Le segment est type de chambre × mois de séjour (le mois seul si le type de
    chambre n'est pas fourni). Rien n'est exclu ici : la fonction retourne un
    masque booléen aligné sur `df`, l'exclusion et sa trace sont décidées par
    l'appelant (règle R1).
    """
    keys = [df[date_col].dt.month.rename("_stay_month")]
    if room_type_col is not None:
        keys.insert(0, df[room_type_col])
    price = df[price_col]
    median = price.groupby(keys).transform("median")
    deviation = (price - median).abs()
    mad = deviation.groupby(keys).transform("median")
    n_obs = price.groupby(keys).transform("size")
    # MAD nulle : la majorité des prix du segment est identique, le score n'est
    # pas défini. Comme dans pipelines/quality/outliers.py, on ne marque rien.
    robust_z = pd.Series(
        np.where(mad > 0, deviation / (mad * MAD_TO_SIGMA), 0.0), index=df.index
    )
    return ((robust_z > ROBUST_Z_THRESHOLD) & (n_obs >= MIN_ROWS_PER_SEGMENT)).astype(bool)


def clean_bookings(
    df: pd.DataFrame,
    price_col: str,
    sold_col: str,
    date_col: str,
    capacity: int | None = None,
    audit: AuditLog | None = None,
    room_type_col: str | None = None,
) -> pd.DataFrame:
    """Retourne un DataFrame nettoye avec une colonne booleenne '_excluded'.
    Rien n'est supprime physiquement -- on filtre ensuite avec _excluded==False."""
    # « is None » et non « or » : un journal vide est faux, et serait remplacé.
    if audit is None:
        audit = AuditLog()
    df = df.copy()
    df["_excluded"] = False
    df["_exclusion_reason"] = ""

    # 1. dates invalides
    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    bad_dates = df[date_col].isna()
    df.loc[bad_dates, "_excluded"] = True
    df.loc[bad_dates, "_exclusion_reason"] = "fecha_invalida"

    # 2. prix / ventes non numeriques ou negatifs
    df[price_col] = pd.to_numeric(df[price_col], errors="coerce")
    df[sold_col] = pd.to_numeric(df[sold_col], errors="coerce")
    bad_numeric = (
        df[price_col].isna() | df[sold_col].isna() | (df[price_col] < 0) | (df[sold_col] < 0)
    )
    df.loc[bad_numeric & ~df["_excluded"], "_excluded"] = True
    df.loc[bad_numeric & (df["_exclusion_reason"] == ""), "_exclusion_reason"] = (
        "valor_no_numerico_o_negativo"
    )

    # 3. prix atypiques, par segment et par statistique robuste (voir en tête)
    valid = ~df["_excluded"]
    outliers = (
        robust_price_outliers(df[valid], price_col, date_col, room_type_col)
        .reindex(df.index, fill_value=False)
        .astype(bool)
    )
    df.loc[outliers, "_excluded"] = True
    df.loc[outliers & (df["_exclusion_reason"] == ""), "_exclusion_reason"] = (
        "prix_atypique_segment"
    )

    # 4. tope de capacidad (regla de negocio)
    if capacity is not None:
        over_capacity = df[sold_col] > capacity
        df.loc[over_capacity, "_excluded"] = True
        df.loc[over_capacity & (df["_exclusion_reason"] == ""), "_exclusion_reason"] = (
            "excede_capacidad"
        )

    # Chaque exclusion reste tracée individuellement, mais en un seul appel
    # (constat A2) : NaN devient None, que JSON sait représenter.
    excluded = df[df["_excluded"]]
    context = excluded[[price_col, sold_col]].astype(object)
    audit.record_batch(
        action="exclude_row",
        reasons=excluded["_exclusion_reason"].tolist(),
        row_refs=[str(idx) for idx in excluded.index],
        extras=context.where(context.notna(), None).to_dict("records"),
    )

    return df
