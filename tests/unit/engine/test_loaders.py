"""Chargeurs de fichiers, rapport console et jeu de démonstration."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from docx import Document
from hotel_pricing_engine.demo.generate_demo_data import generate
from hotel_pricing_engine.ingestion.loaders import load_any
from hotel_pricing_engine.pipeline import print_report, run_pipeline
from pptx import Presentation
from pptx.util import Inches

ROWS = [["fecha", "precio"], ["2024-01-01", "120.5"], ["2024-01-02", "130"]]


def test_csv_and_excel_round_trip(tmp_path: Path) -> None:
    df = pd.DataFrame({"fecha": ["2024-01-01"], "precio": [120.5]})
    df.to_csv(tmp_path / "b.csv", index=False)
    df.to_excel(tmp_path / "b.xlsx", index=False)
    for name in ("b.csv", "b.xlsx"):
        (loaded,) = load_any(str(tmp_path / name))
        pd.testing.assert_frame_equal(loaded, df)


def test_word_tables_become_frames(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("Réservations de janvier")
    table = doc.add_table(rows=len(ROWS), cols=2)
    for row, values in zip(table.rows, ROWS, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = f" {value} "
    doc.save(str(tmp_path / "b.docx"))
    (frame,) = load_any(str(tmp_path / "b.docx"))
    assert list(frame.columns) == ["fecha", "precio"]
    assert frame.iloc[1].tolist() == ["2024-01-02", "130"]


def test_powerpoint_tables_become_frames(tmp_path: Path) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    shape = slide.shapes.add_table(len(ROWS), 2, Inches(1), Inches(1), Inches(4), Inches(2))
    for r, values in enumerate(ROWS):
        for c, value in enumerate(values):
            shape.table.cell(r, c).text = value
    prs.save(str(tmp_path / "b.pptx"))
    (frame,) = load_any(str(tmp_path / "b.pptx"))
    assert frame.shape == (2, 2)
    assert frame["precio"].tolist() == ["120.5", "130"]


def test_unknown_format_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\.json"):
        load_any(str(tmp_path / "b.json"))


def test_demo_dataset_is_reproducible(tmp_path: Path, demo_df: pd.DataFrame) -> None:
    # Le CSV de démo est la référence de non-régression : il doit pouvoir être
    # régénéré à l'identique depuis sa graine.
    regenerated = generate(n_years=3, seed=42, out_path=str(tmp_path / "demo.csv"))
    pd.testing.assert_frame_equal(regenerated, demo_df, check_dtype=False)


def test_console_report_shows_prices_and_the_endogeneity_limit(
    demo_csv: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    print_report(run_pipeline(str(demo_csv)))
    out = capsys.readouterr().out
    assert "Prix recommandés par segment" in out
    assert "maximum_observe" in out
    assert "biaisée vers zéro" in out
