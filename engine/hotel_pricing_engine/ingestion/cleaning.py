"""
Nettoyage des donnees de reservation.
Chaque exclusion est marquee ET journalisee (audit), jamais juste supprimee
en silence -- coherent avec le principe du TFM.
"""

from __future__ import annotations

import pandas as pd

from hotel_pricing_engine.audit.log import AuditLog

# Effectif minimal avant d'estimer moyenne et ecart-type sur les prix.
MIN_ROWS_FOR_OUTLIER_RULE = 5


def clean_bookings(
    df: pd.DataFrame,
    price_col: str,
    sold_col: str,
    date_col: str,
    capacity: int | None = None,
    audit: AuditLog | None = None,
) -> pd.DataFrame:
    """Retourne un DataFrame nettoye avec une colonne booleenne '_excluded'.
    Rien n'est supprime physiquement -- on filtre ensuite avec _excluded==False."""
    audit = audit or AuditLog()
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

    # 3. valores atipicos estadisticos (regla de negocio: fuera de 3 desviaciones)
    valid = ~df["_excluded"]
    if valid.sum() > MIN_ROWS_FOR_OUTLIER_RULE:
        mean_p, std_p = df.loc[valid, price_col].mean(), df.loc[valid, price_col].std()
        outliers = valid & ((df[price_col] - mean_p).abs() > 3 * std_p)
        df.loc[outliers, "_excluded"] = True
        df.loc[outliers & (df["_exclusion_reason"] == ""), "_exclusion_reason"] = (
            "precio_atipico_3dt"
        )

    # 4. tope de capacidad (regla de negocio)
    if capacity is not None:
        over_capacity = df[sold_col] > capacity
        df.loc[over_capacity, "_excluded"] = True
        df.loc[over_capacity & (df["_exclusion_reason"] == ""), "_exclusion_reason"] = (
            "excede_capacidad"
        )

    # journaliser chaque exclusion individuellement (auditable)
    for idx, row in df[df["_excluded"]].iterrows():
        audit.record(
            action="exclude_row",
            reason=row["_exclusion_reason"],
            row_ref=str(idx),
            extra={price_col: row.get(price_col), sold_col: row.get(sold_col)},
        )

    return df
