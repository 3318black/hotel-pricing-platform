"""T4.12 — référence de non-régression du moteur.

Sur les 15 330 lignes de démonstration, le pipeline produit MAE train = 3,12 et
MAE test = 3,17 (Annexe A de ARCHITECTURE.md). Toute correction du moteur doit
reproduire ces valeurs à ±0,10 près : au-delà, la correction a changé ce que le
modèle apprend, pas seulement la façon dont il est servi.
"""

from __future__ import annotations

import pytest

from hotel_pricing_engine.pipeline import run_pipeline

MAE_TRAIN_REFERENCE = 3.12
MAE_TEST_REFERENCE = 3.17
TOLERANCE = 0.10


@pytest.fixture(scope="module")
def demo_result(demo_csv):
    return run_pipeline(str(demo_csv))


@pytest.mark.unit
def test_mae_matches_reference(demo_result):
    train = demo_result["train_result"]
    assert train.mae_train == pytest.approx(MAE_TRAIN_REFERENCE, abs=TOLERANCE)
    assert train.mae_test == pytest.approx(MAE_TEST_REFERENCE, abs=TOLERANCE)


@pytest.mark.unit
def test_every_raw_row_is_accounted_for(demo_result):
    # Règle R1 : une ligne est conservée ou exclue avec motif, jamais perdue.
    assert demo_result["n_rows_raw"] == 15330
    assert demo_result["n_rows_clean"] + demo_result["n_excluded"] == demo_result["n_rows_raw"]


@pytest.mark.unit
def test_segment_count(demo_result):
    # 2 types de chambre × 12 mois × (semaine, week-end).
    assert len(demo_result["segment_summary"]) == 48
