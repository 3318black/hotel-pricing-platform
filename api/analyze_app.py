"""Service HTTP d'analyse tarifaire, sorti du moteur.

Ce module remplace `engine/hotel_pricing_engine/api.py`, qui violait la règle R3
(le moteur importait FastAPI, ce que refuse le contrat import-linter
`engine-purity`) et portait quatre constats de l'Annexe A :

- A11 : CORS ouvert à toutes les origines. Les origines autorisées viennent
  désormais de `CORS_ALLOWED_ORIGINS` ; sans elle, aucune requête cross-origin
  n'est acceptée, et le joker `*` est refusé au démarrage.
- A12 : `/analyze` sans authentification. Un jeton porteur est exigé, comparé en
  temps constant. Sans jeton configuré, l'API refuse tout (échec fermé) plutôt
  que de s'ouvrir.
- A13 : le message d'exception interne était renvoyé au client. Le client reçoit
  un message générique et un identifiant de requête ; le détail reste dans les
  journaux.
- A14 : aucune limite de taille d'upload. Le fichier est lu par blocs et refusé
  au-delà de `ANALYZE_MAX_UPLOAD_BYTES` (100 Mo par défaut, la limite Nginx de
  la §5).

Le jeton partagé est une étape : la cible de la §5.3 est un JWT RS256 portant le
scope `analyze:write`, livré avec l'API de la phase 5. L'analyse reste
synchrone (A15) ; elle tourne dans un thread pour ne pas bloquer la boucle
d'événements.

Lancer avec : uvicorn api.analyze_app:app --port 8000
(PYTHONPATH doit contenir `engine`, comme pour les tests.)
"""

from __future__ import annotations

import hmac
import logging
import os
import tempfile
import uuid
from pathlib import Path
from typing import Annotated, Any

import anyio
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from hotel_pricing_engine.pipeline import run_pipeline
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

ALLOWED_SUFFIXES = frozenset({".csv", ".xlsx", ".xls", ".docx", ".pptx"})
DEFAULT_MAX_UPLOAD_BYTES = 100 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024

_bearer = HTTPBearer(auto_error=False)


class SegmentOut(BaseModel):
    """Recommandation pour un segment : prix, bandes et contraintes appliquées."""

    segment_key: str
    n: int
    r2: float
    elasticity: float
    recommended_price: float | None
    band_low: float | None
    band_high: float | None
    constraints_applied: list[str]
    reliability: str


class ForecastOut(BaseModel):
    """Qualité du modèle de demande et variables les plus influentes."""

    mae_train: float
    mae_test: float
    top_features: dict[str, float]


class PricingReport(BaseModel):
    """Rapport complet renvoyé par `/v1/analyze`."""

    n_rows_raw: int
    n_rows_clean: int
    n_excluded: int
    n_segments: int
    segments: list[SegmentOut]
    forecast: ForecastOut
    anova_top_factor: str


def _cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ALLOWED_ORIGINS", "")
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if "*" in origins:
        msg = "CORS_ALLOWED_ORIGINS ne peut pas contenir '*' : listez les origines du dashboard."
        raise RuntimeError(msg)
    return origins


def _max_upload_bytes() -> int:
    return int(os.environ.get("ANALYZE_MAX_UPLOAD_BYTES", str(DEFAULT_MAX_UPLOAD_BYTES)))


def require_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Exige le jeton porteur configuré dans `ANALYZE_API_TOKEN`."""
    expected = os.environ.get("ANALYZE_API_TOKEN", "")
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Authentification non configurée.")
    supplied = credentials.credentials if credentials is not None else ""
    # compare_digest : une comparaison ordinaire s'arrête au premier caractère
    # différent, et son temps de réponse renseigne sur le jeton attendu.
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Jeton absent ou invalide.",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def _save_upload(file: UploadFile, suffix: str, limit: int) -> Path:
    """Copie l'upload sur disque par blocs, sans jamais dépasser `limit` octets."""
    fd, name = tempfile.mkstemp(suffix=suffix)
    path = Path(name)
    size = 0
    try:
        with os.fdopen(fd, "wb") as tmp:
            while chunk := await file.read(_CHUNK_BYTES):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"Fichier trop volumineux : {limit // (1024 * 1024)} Mo au maximum.",
                    )
                tmp.write(chunk)
    except BaseException:
        # Un upload interrompu ou refusé ne doit laisser aucun fichier derrière lui.
        # Suppression synchrone voulue : un `await` ici pourrait être annulé à son
        # tour et sauter le nettoyage.
        path.unlink(missing_ok=True)  # noqa: ASYNC240
        raise
    return path


def build_report(result: dict[str, Any]) -> PricingReport:
    """Traduit le résultat du pipeline en réponse HTTP."""
    segments = []
    for key, curve in result["curves"].items():
        decision = result["decisions"][key]
        bands = curve.band_prices(marginal_cost=result["marginal_cost"])
        segments.append(
            SegmentOut(
                segment_key=key,
                n=curve.n,
                r2=round(curve.r2, 3),
                elasticity=round(-curve.b, 4),
                recommended_price=decision.price,
                band_low=bands["baja"],
                band_high=bands["alta"],
                constraints_applied=list(decision.constraints_applied),
                reliability=decision.reliability,
            )
        )
    segments.sort(key=lambda s: s.r2, reverse=True)

    train = result["train_result"]
    ranking = result["anova_ranking"]
    return PricingReport(
        n_rows_raw=result["n_rows_raw"],
        n_rows_clean=result["n_rows_clean"],
        n_excluded=result["n_excluded"],
        n_segments=len(segments),
        segments=segments,
        forecast=ForecastOut(
            mae_train=round(train.mae_train, 3),
            mae_test=round(train.mae_test, 3),
            top_features=train.feature_importances.head(5).round(3).to_dict(),
        ),
        anova_top_factor=str(ranking.iloc[0]["factor"]) if len(ranking) else "N/A",
    )


async def health() -> dict[str, str]:
    """Sonde de vivacité, publique."""
    return {"status": "ok"}


async def analyze(file: Annotated[UploadFile, File()]) -> PricingReport:
    """Reçoit un fichier de réservations et retourne le rapport tarifaire."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Format non pris en charge.")

    path = await _save_upload(file, suffix, _max_upload_bytes())
    try:
        result = await run_in_threadpool(run_pipeline, str(path))
    except Exception as exc:
        request_id = uuid.uuid4().hex
        logger.exception("analyse impossible", extra={"request_id": request_id})
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"message": "Le fichier n'a pas pu être analysé.", "request_id": request_id},
        ) from exc
    finally:
        await anyio.Path(path).unlink(missing_ok=True)
    return build_report(result)


def create_app() -> FastAPI:
    """Construit l'application ; la configuration est lue à cet instant."""
    application = FastAPI(
        title="Moteur de tarification hôtelière",
        description="Segmentation, Gradient Boosting, ANOVA et prix optimal sous contraintes.",
        version="0.2.0",
    )
    origins = _cors_origins()
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )
    application.add_api_route("/health", health, methods=["GET"])
    application.add_api_route(
        "/v1/analyze",
        analyze,
        methods=["POST"],
        response_model=PricingReport,
        dependencies=[Depends(require_token)],
    )
    return application


app = create_app()
