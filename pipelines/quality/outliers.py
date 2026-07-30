"""Détection d'atypiques robuste, par segment.

Corrige le constat A1 de l'Annexe A de ARCHITECTURE.md.

Le moteur actuel (`ingestion/cleaning.py`, règle 3) applique un seuil de ±3
écarts-types sur le prix **global**, toutes saisons et tous types de chambre
confondus. Mesuré sur les 15 330 lignes de démonstration, ce seuil produit
**0 exclusion** : bornes [-72,6 ; 509,8] contre une amplitude réelle
[21,7 ; 503,9]. En regroupant les segments, la règle mélange la variance ENTRE
segments (saisonnalité, positionnement des catégories — du signal métier) avec
le bruit INTRA segment (la seule chose à mesurer). L'écart-type global vaut 2,5x
l'écart-type intra-segment médian, ce qui repousse les bornes hors de portée :
une anomalie devrait s'écarter d'environ 7,5 écarts-types intra-segment pour
être détectée. C'est l'effet de masquage, et il vide la règle de toute utilité.

Le mode de défaillance inverse — sur-exclusion des prix légitimes de haute
saison — apparaît quand un segment dominant à faible variance écrase la
distribution groupée. Prévisible dès 8 à 15 types de chambre de gammes très
différentes ; non observé sur le jeu de démonstration à deux catégories.

Deux corrections :
  1. Calcul PAR SEGMENT (établissement × type de chambre × mois), ce qui
     neutralise la saisonnalité et l'effet catégorie : du signal métier, pas du
     bruit.
  2. Statistique ROBUSTE (médiane / MAD) au lieu de moyenne / écart-type, qui
     sont eux-mêmes tirés par les atypiques qu'on cherche à détecter — l'effet
     de masquage.
"""

from __future__ import annotations

from collections.abc import Sequence

import polars as pl

# Facteur de cohérence : sous hypothèse gaussienne, MAD × 1.4826 estime sigma.
MAD_TO_SIGMA = 1.4826

# 3.5 sur score z robuste ≈ 0,05 % de faux positifs sous hypothèse gaussienne,
# contre ~0,3 % pour un seuil 3-sigma classique.
DEFAULT_Z_THRESHOLD = 3.5

# En dessous de 12 observations, la MAD n'est pas estimable de façon fiable :
# on préfère ne rien exclure plutôt que d'exclure du vrai.
DEFAULT_MIN_OBS = 12

DEFAULT_SEGMENT_COLS: tuple[str, ...] = ("hotel_key", "room_type_key", "stay_month")


def flag_outliers_by_segment(
    df: pl.DataFrame,
    value_col: str,
    segment_cols: Sequence[str] = DEFAULT_SEGMENT_COLS,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
    min_obs: int = DEFAULT_MIN_OBS,
) -> pl.DataFrame:
    """Marque les valeurs atypiques par un score z robuste calculé par segment.

    Args:
        df: Données à analyser.
        value_col: Colonne numérique à tester (typiquement un prix).
        segment_cols: Colonnes définissant le segment de comparaison.
        z_threshold: Seuil au-delà duquel une valeur est marquée atypique.
        min_obs: Taille minimale de segment pour que le test soit appliqué.

    Returns:
        Le DataFrame enrichi de trois colonnes :
        `<value_col>_robust_z`, `<value_col>_segment_testable`,
        `<value_col>_is_outlier`.

    Note:
        Rien n'est supprimé (règle R1). La fonction se contente de MARQUER ;
        l'exclusion effective est décidée en aval et journalisée.
    """
    missing = [c for c in segment_cols if c not in df.columns]
    if missing:
        raise ValueError(f"colonnes de segment absentes : {missing}")
    if value_col not in df.columns:
        raise ValueError(f"colonne à tester absente : {value_col}")

    seg = list(segment_cols)
    median = pl.col(value_col).median().over(seg)
    mad = (pl.col(value_col) - median).abs().median().over(seg)
    n_obs = pl.len().over(seg)

    robust_z = (
        pl.when(mad > 0)
        .then((pl.col(value_col) - median).abs() / (mad * MAD_TO_SIGMA))
        .otherwise(0.0)
    )
    testable = n_obs >= min_obs

    return df.with_columns(
        robust_z.alias(f"{value_col}_robust_z"),
        testable.alias(f"{value_col}_segment_testable"),
        ((robust_z > z_threshold) & testable).alias(f"{value_col}_is_outlier"),
    )


def apply_business_rules(
    df: pl.DataFrame,
    price_col: str = "price_eur",
    sold_col: str = "n_rooms_sold",
    capacity_col: str = "n_rooms_available",
    adr_median_col: str = "hotel_adr_median_eur",
    max_price_multiple: float = 20.0,
) -> pl.DataFrame:
    """Applique les règles métier dures, indépendantes de toute statistique.

    Ces règles ne souffrent aucune exception : ce sont des bugs de données, pas
    des valeurs extrêmes légitimes. Elles produisent donc zéro faux positif.

    Args:
        df: Données à contrôler.
        price_col: Colonne de prix.
        sold_col: Colonne de chambres vendues.
        capacity_col: Colonne de capacité disponible.
        adr_median_col: ADR médian de l'établissement, pour le garde-fou de saisie.
        max_price_multiple: Multiple de l'ADR médian au-delà duquel le prix est
            considéré comme une erreur de saisie (typiquement trois zéros de trop).

    Returns:
        Le DataFrame enrichi de `violates_business_rule` et `business_rule_reason`.
    """
    rules: list[tuple[pl.Expr, str]] = [
        (pl.col(price_col) <= 0, "prix_negatif_ou_nul"),
        (pl.col(sold_col) < 0, "ventes_negatives"),
    ]
    if capacity_col in df.columns:
        rules.append((pl.col(sold_col) > pl.col(capacity_col), "depasse_capacite"))
    if adr_median_col in df.columns:
        rules.append(
            (
                pl.col(price_col) > pl.col(adr_median_col) * max_price_multiple,
                "prix_implausible_erreur_de_saisie",
            )
        )

    violated = pl.lit(value=False)
    reason = pl.lit("", dtype=pl.String)
    for expr, label in rules:
        safe = expr.fill_null(value=False)
        reason = pl.when(safe & (reason == "")).then(pl.lit(label)).otherwise(reason)
        violated = violated | safe

    return df.with_columns(
        violated.alias("violates_business_rule"),
        reason.alias("business_rule_reason"),
    )
