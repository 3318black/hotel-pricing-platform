"""Journal d'audit du moteur : en mémoire, horodaté en UTC, sans fichier (A16)."""

from __future__ import annotations

from datetime import UTC

import pandas as pd
import pytest
from hotel_pricing_engine.audit.log import AuditLog
from hotel_pricing_engine.ingestion.cleaning import clean_bookings
from hotel_pricing_engine.pipeline import run_pipeline


@pytest.mark.unit
def test_record_keeps_order_and_utc_timestamps():
    audit = AuditLog()
    audit.record("ingest", "15 lignes", row_ref="ALL")
    audit.record("exclude_row", "fecha_invalida", row_ref="3", extra={"precio": 10.0})
    assert [e.action for e in audit.entries] == ["ingest", "exclude_row"]
    assert all(e.occurred_at.tzinfo is UTC for e in audit.entries)
    assert audit.read_all()[1]["extra"] == {"precio": 10.0}


@pytest.mark.unit
def test_record_batch_rejects_misaligned_inputs():
    with pytest.raises(ValueError, match="même longueur"):
        AuditLog().record_batch("exclude_row", ["a", "b"], ["1"])


@pytest.mark.unit
def test_record_batch_without_extras():
    audit = AuditLog()
    assert audit.record_batch("exclude_row", ["a", "b"], ["1", "2"]) == 2
    assert len(audit) == 2


@pytest.mark.unit
def test_empty_log_passed_by_the_caller_is_used():
    # Un journal vide vaut False : il ne doit pas être remplacé en silence.
    audit = AuditLog()
    df = pd.DataFrame(
        {"fecha": ["2025-01-01", "pas une date"], "precio": [100, 100], "vendidas": [5, 5]}
    )
    clean_bookings(df, "precio", "vendidas", "fecha", audit=audit)
    assert [e.reason for e in audit.entries] == ["fecha_invalida"]


@pytest.mark.unit
def test_exclusions_are_logged_one_entry_per_row_with_json_safe_context():
    audit = AuditLog()
    df = pd.DataFrame(
        {
            "fecha": ["2025-01-01", "2025-01-02", "2025-01-03"],
            "precio": [100, None, -5],
            "vendidas": [5, 5, 5],
        }
    )
    clean_bookings(df, "precio", "vendidas", "fecha", audit=audit)
    assert [e.row_ref for e in audit.entries] == ["1", "2"]
    assert audit.entries[0].extra["precio"] is None  # NaN converti, pas propagé


@pytest.mark.unit
def test_pipeline_writes_no_file(demo_csv, tmp_path, monkeypatch):
    # A16 et A18 : plus de pipeline_audit.jsonl dans le répertoire courant.
    monkeypatch.chdir(tmp_path)
    result = run_pipeline(str(demo_csv))
    assert list(tmp_path.iterdir()) == []
    assert result["audit"].entries[0].action == "ingest"
