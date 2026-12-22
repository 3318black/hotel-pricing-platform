"""
Pipeline principal : de la ingestion cruda al informe de precios optimos.
Uso:
    python -m hotel_pricing_engine.pipeline demo/demo_bookings.csv
"""

from __future__ import annotations

import sys

from hotel_pricing_engine.audit.log import AuditLog
from hotel_pricing_engine.ingestion.cleaning import clean_bookings
from hotel_pricing_engine.ingestion.loaders import load_any
from hotel_pricing_engine.models.forecast import build_features, train_gradient_boosting
from hotel_pricing_engine.models.segmentation import add_segment_columns, segment_summary
from hotel_pricing_engine.pricing.demand_curve import fit_all_segments
from hotel_pricing_engine.stats.anova import rank_factors

COLUMN_MAP = {
    "date": "fecha",
    "room_type": "tipo_habitacion",
    "price": "precio",
    "sold": "habitaciones_vendidas",
    "otb": "reservas_en_libros",
}


def run_pipeline(path: str, column_map: dict = COLUMN_MAP, capacity: int | None = None) -> dict:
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
    print("--- Ejemplos de precio optimo por segmento (top 5 por R2) ---")
    top_curves = sorted(result["curves"].values(), key=lambda c: c.r2, reverse=True)[:5]
    for c in top_curves:
        bands = c.band_prices()
        print(
            f"  {c.segment_key:30s}  R2={c.r2:.3f}  n={c.n:3d}  "
            f"precio_optimo(media)={bands['media']}  banda=[{bands['baja']}, {bands['alta']}]"
        )


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "demo/demo_bookings.csv"
    result = run_pipeline(path)
    print_report(result)
