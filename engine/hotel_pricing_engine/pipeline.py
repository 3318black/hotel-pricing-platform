"""
Pipeline principal : de la ingestion cruda al informe de precios optimos.
Uso:
    python -m hotel_pricing_engine.pipeline demo/demo_bookings.csv
"""

from __future__ import annotations

import sys

import pandas as pd

from hotel_pricing_engine.audit.log import AuditLog
from hotel_pricing_engine.ingestion.cleaning import clean_bookings
from hotel_pricing_engine.ingestion.loaders import load_any
from hotel_pricing_engine.models.forecast import build_features, train_gradient_boosting
from hotel_pricing_engine.models.segmentation import add_segment_columns, segment_summary
from hotel_pricing_engine.pricing.demand_curve import DemandCurve, fit_all_segments
from hotel_pricing_engine.pricing.optimizer import (
    PriceDecision,
    enforce_grid_coherence,
    optimal_price_constrained,
)
from hotel_pricing_engine.stats.anova import rank_factors

COLUMN_MAP = {
    "date": "fecha",
    "room_type": "tipo_habitacion",
    "price": "precio",
    "sold": "habitaciones_vendidas",
    "otb": "reservas_en_libros",
}


def price_decisions(
    curves: dict[str, DemandCurve],
    df_clean: pd.DataFrame,
    room_type_col: str,
    sold_col: str,
    price_col: str,
    capacity: int | None = None,
    marginal_cost: float = 0.0,
    price_floor: float | None = None,
    price_ceiling: float | None = None,
    prev_prices: dict[str, float] | None = None,
) -> tuple[dict[str, PriceDecision], dict[str, int], str]:
    """Prix recommandé par segment, sous contraintes (constats A3, A4, A24).

    Remplace l'affichage de `-a/(2b)`, qui maximise le chiffre d'affaires, ignore
    le coût marginal et peut supposer plus de chambres vendues qu'il n'en
    existe. Chaque contrainte appliquée est tracée dans la décision.

    Returns:
        Les décisions par segment, la capacité retenue par type de chambre, et la
        source de cette capacité (`parametre` ou `maximum_observe`).
    """
    if capacity is not None:
        capacities = {str(rt): capacity for rt in df_clean[room_type_col].unique()}
        source = "parametre"
    else:
        # Sans capacité fournie, le maximum vendu observé est la seule borne
        # défendable : jamais dépassée dans l'historique, donc atteignable.
        observed = df_clean.groupby(room_type_col)[sold_col].max()
        capacities = {str(rt): int(v) for rt, v in observed.items()}
        source = "maximum_observe"

    prev_prices = prev_prices or {}
    decisions: dict[str, PriceDecision] = {}
    for key, curve in curves.items():
        room_type = key.split("__")[0]
        decisions[key] = optimal_price_constrained(
            curve,
            n_rooms_available=capacities.get(room_type, 0),
            marginal_cost=marginal_cost,
            price_floor=price_floor,
            price_ceiling=price_ceiling,
            prev_day_price=prev_prices.get(key),
        )

    # Cohérence de grille : à nuit égale (même mois, même type de jour), une
    # catégorie plus chère en moyenne doit le rester.
    tier = df_clean.groupby(room_type_col)[price_col].median().rank(method="first")
    tier_by_room = {str(rt): int(r) for rt, r in tier.items()}
    nights: dict[str, list[str]] = {}
    for key in decisions:
        nights.setdefault(key.split("__", 1)[1], []).append(key)
    for keys in nights.values():
        group = {k: decisions[k] for k in keys}
        ranks = {k: tier_by_room.get(k.split("__")[0], 0) for k in keys}
        decisions.update(enforce_grid_coherence(group, ranks))
    return decisions, capacities, source


def run_pipeline(
    path: str,
    column_map: dict = COLUMN_MAP,
    capacity: int | None = None,
    marginal_cost: float = 0.0,
    price_floor: float | None = None,
    price_ceiling: float | None = None,
    prev_prices: dict[str, float] | None = None,
) -> dict:
    audit = AuditLog()

    # 1. ingestion
    frames = load_any(path)
    df = frames[0]
    audit.record("ingest", f"loaded {len(df)} rows from {path}", row_ref="ALL")

    # 2. limpieza (con journal d'audit)
    df = clean_bookings(
        df,
        price_col=column_map["price"],
        sold_col=column_map["sold"],
        date_col=column_map["date"],
        capacity=capacity,
        audit=audit,
        room_type_col=column_map["room_type"],
    )
    df_clean = df[~df["_excluded"]].copy()

    # 3. segmentacion
    df_clean = add_segment_columns(df_clean, column_map["date"], column_map["room_type"])
    seg_summary = segment_summary(df_clean)

    # 4. curvas de demanda por segmento (precio optimo)
    curves = fit_all_segments(df_clean, column_map["price"], column_map["sold"])
    decisions, capacities, capacity_source = price_decisions(
        curves,
        df_clean,
        room_type_col=column_map["room_type"],
        sold_col=column_map["sold"],
        price_col=column_map["price"],
        capacity=capacity,
        marginal_cost=marginal_cost,
        price_floor=price_floor,
        price_ceiling=price_ceiling,
        prev_prices=prev_prices,
    )

    # 5. modelo de pronostico Gradient Boosting
    X = build_features(df_clean, column_map["date"], column_map["room_type"], column_map["otb"])
    y = df_clean[column_map["sold"]]
    train_result = train_gradient_boosting(X, y, temporal_order=df_clean[column_map["date"]])

    # 6. ANOVA -- que factores importan de verdad
    anova_df = df_clean.copy()
    anova_df["_dow"] = anova_df[column_map["date"]].dt.dayofweek
    anova_ranking = rank_factors(
        anova_df,
        factor_cols=[column_map["room_type"], "_month", "_is_weekend", "_dow"],
        target_col=column_map["sold"],
    )

    return {
        "n_rows_raw": len(df),
        "n_rows_clean": len(df_clean),
        "n_excluded": int(df["_excluded"].sum()),
        "segment_summary": seg_summary,
        "curves": curves,
        "decisions": decisions,
        "capacities": capacities,
        "capacity_source": capacity_source,
        "marginal_cost": marginal_cost,
        "train_result": train_result,
        "anova_ranking": anova_ranking,
        "audit": audit,
    }


def print_report(result: dict):
    print("=" * 60)
    print("INFORME DEL MOTOR DE PRECIOS")
    print("=" * 60)
    print(f"Filas brutas: {result['n_rows_raw']}")
    print(f"Filas limpias: {result['n_rows_clean']}  |  Excluidas: {result['n_excluded']}")
    print()
    print("--- Segmentos ---")
    print(f"Total de segmentos: {len(result['segment_summary'])}")
    print(result["segment_summary"].head(10).to_string(index=False))
    print()
    print("--- Modelo Gradient Boosting ---")
    tr = result["train_result"]
    print(f"MAE entrenamiento: {tr.mae_train:.2f}  |  MAE prueba: {tr.mae_test:.2f}")
    print("Importancia de variables:")
    print(tr.feature_importances.head(6).to_string())
    print()
    print("--- ANOVA: factores que impulsan los ingresos ---")
    print(result["anova_ranking"].to_string(index=False))
    print()
    print("--- Prix recommandés par segment (top 5 par R2) ---")
    print(
        f"Capacité : {result['capacities']} ({result['capacity_source']})  |  "
        f"coût marginal : {result['marginal_cost']} €"
    )
    top_curves = sorted(result["curves"].values(), key=lambda c: c.r2, reverse=True)[:5]
    for c in top_curves:
        decision = result["decisions"][c.segment_key]
        bands = c.band_prices(marginal_cost=result["marginal_cost"])
        print(
            f"  {c.segment_key:30s}  R2={c.r2:.3f}  n={c.n:3d}  "
            f"prix={decision.price}  bande=[{bands['baja']}, {bands['alta']}]  "
            f"contraintes={','.join(decision.constraints_applied)}  "
            f"fiabilité={decision.reliability}"
        )
    print()
    print(
        "Limite : l'élasticité est estimée sur données observationnelles (§9.5). Les prix "
        "passés ont été fixés en anticipant la demande : la pente est biaisée vers zéro et le "
        "prix optimal surestimé. Lire les bandes, pas un prix ponctuel."
    )


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "demo/demo_bookings.csv"
    result = run_pipeline(path)
    print_report(result)
