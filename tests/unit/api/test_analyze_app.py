"""Service d'analyse : authentification (A12), CORS (A11), erreurs (A13), taille (A14)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import analyze_app

TOKEN = "jeton-de-test-0123456789"  # noqa: S105 - jeton fictif propre aux tests
DEMO_CSV = (
    Path(__file__).resolve().parents[3]
    / "engine"
    / "hotel_pricing_engine"
    / "demo"
    / "demo_bookings.csv"
)

pytestmark = pytest.mark.security


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ANALYZE_API_TOKEN", TOKEN)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://dashboard.example.com")
    return TestClient(analyze_app.create_app())


def auth(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def csv_upload(
    content: bytes = b"a,b\n1,2\n", name: str = "bookings.csv"
) -> dict[str, tuple[str, bytes, str]]:
    return {"file": (name, content, "text/csv")}


def test_health_is_public(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer mauvais"}, {"Authorization": "Basic eDp5"}]
)
def test_analyze_refuses_missing_or_wrong_token(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.post("/v1/analyze", files=csv_upload(), headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_analyze_fails_closed_without_configured_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANALYZE_API_TOKEN", raising=False)
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    response = TestClient(analyze_app.create_app()).post(
        "/v1/analyze", files=csv_upload(), headers=auth("")
    )
    assert response.status_code == 503


def test_old_unauthenticated_route_is_gone(client: TestClient) -> None:
    assert client.post("/analyze", files=csv_upload()).status_code == 404


def test_cors_allows_only_listed_origins(client: TestClient) -> None:
    def preflight(origin: str) -> dict[str, str]:
        return dict(
            client.options(
                "/v1/analyze",
                headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
            ).headers
        )

    assert (
        preflight("https://dashboard.example.com")["access-control-allow-origin"]
        == "https://dashboard.example.com"
    )
    assert "access-control-allow-origin" not in preflight("https://attaquant.example")


def test_cors_wildcard_is_refused_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://a.example, *")
    with pytest.raises(RuntimeError, match=r"\*"):
        analyze_app.create_app()


def test_unsupported_format_is_rejected(client: TestClient) -> None:
    response = client.post("/v1/analyze", files=csv_upload(name="script.exe"), headers=auth())
    assert response.status_code == 400


def test_oversized_upload_is_rejected_and_not_left_on_disk(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ANALYZE_MAX_UPLOAD_BYTES", "1024")
    monkeypatch.setattr(analyze_app.tempfile, "tempdir", str(tmp_path))
    response = client.post("/v1/analyze", files=csv_upload(b"x" * 5000), headers=auth())
    assert response.status_code == 413
    assert list(tmp_path.iterdir()) == []


def test_analysis_error_hides_internal_details(client: TestClient) -> None:
    response = client.post(
        "/v1/analyze", files=csv_upload(b"colonne_inconnue\n1\n"), headers=auth()
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["message"] == "Le fichier n'a pas pu être analysé."
    assert len(detail["request_id"]) == 32
    assert "Traceback" not in response.text and "KeyError" not in response.text


def test_demo_file_returns_constrained_recommendations(client: TestClient) -> None:
    response = client.post("/v1/analyze", files=csv_upload(DEMO_CSV.read_bytes()), headers=auth())
    assert response.status_code == 200
    report = response.json()
    assert report["n_rows_raw"] == 15330
    assert report["n_segments"] == len(report["segments"]) == 48
    assert report["forecast"]["mae_test"] == pytest.approx(3.17, abs=0.10)
    segment = report["segments"][0]
    assert segment["recommended_price"] is not None
    assert "margin_optimum" in segment["constraints_applied"]
    assert segment["reliability"] in {"reliable", "low_confidence"}
