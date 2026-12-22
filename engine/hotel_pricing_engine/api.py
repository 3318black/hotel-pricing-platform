"""
API FastAPI qui expose le moteur de tarification.
Lancer avec : uvicorn hotel_pricing_engine.api:app --reload --port 8000
Doc interactive auto-generee : http://localhost:8000/docs
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from hotel_pricing_engine.pipeline import run_pipeline

app = FastAPI(
    title="Moteur de tarification hoteliere",
    description="Segmentation, Gradient Boosting, ANOVA et calcul du prix optimal.",
    version="0.1.0",
)

# En production, restreindre allow_origins au domaine reel du dashboard.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SegmentOut(BaseModel):
    segment_key: str
    n: int
    r2: float
    elasticity: float
    optimal_price: float | None
    band_low: float | None
    band_high: float | None


class ForecastOut(BaseModel):
    mae_train: float
    mae_test: float
    top_features: dict[str, float]


class PricingReport(BaseModel):
    n_rows_raw: int
    n_rows_clean: int
    n_excluded: int
    n_segments: int
    segments: list[SegmentOut]
    forecast: ForecastOut
    anova_top_factor: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/analyze", response_model=PricingReport)
async def analyze(file: UploadFile = File(...)):
    """Recoit un fichier de reservations (CSV/Excel/Word/PPTX) et retourne
    le rapport complet : segments, prix optimaux, performance du modele."""
    if not file.filename:
        raise HTTPException(400, "Nom de fichier absent : format indeterminable.")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".csv", ".xlsx", ".xls", ".docx", ".pptx"):
        raise HTTPException(400, f"Format no soportado: {suffix}")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    try:
        result = run_pipeline(tmp_path)
    except Exception as e:
        raise HTTPException(422, f"Error al procesar el archivo: {e}") from e
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    segments_out = []
    for key, curve in result["curves"].items():
        bands = curve.band_prices()
        segments_out.append(
            SegmentOut(
                segment_key=key,
                n=curve.n,
                r2=round(curve.r2, 3),
                elasticity=round(-curve.b, 4),
                optimal_price=bands["media"],
                band_low=bands["baja"],
                band_high=bands["alta"],
            )
        )
    segments_out.sort(key=lambda s: s.r2, reverse=True)

    tr = result["train_result"]
    top_feat = tr.feature_importances.head(5).round(3).to_dict()

    anova_ranking = result["anova_ranking"]
    top_factor = anova_ranking.iloc[0]["factor"] if len(anova_ranking) else "N/A"

    return PricingReport(
        n_rows_raw=result["n_rows_raw"],
        n_rows_clean=result["n_rows_clean"],
        n_excluded=result["n_excluded"],
        n_segments=len(segments_out),
        segments=segments_out,
        forecast=ForecastOut(
            mae_train=round(tr.mae_train, 3),
            mae_test=round(tr.mae_test, 3),
            top_features=top_feat,
        ),
        anova_top_factor=str(top_factor),
    )
