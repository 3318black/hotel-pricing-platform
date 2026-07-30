"""
Module d'ingestion de donnees.
Supporte CSV, Excel (.xlsx/.xls), Word (.docx) et PowerPoint (.pptx).
Chaque loader retourne un pandas.DataFrame avec les colonnes brutes trouvees,
sans les renommer -- le mapping de colonnes se fait dans le pipeline.
"""
from __future__ import annotations
import pandas as pd
from pathlib import Path
from typing import List


def load_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path)


def load_excel(path: str, sheet_name=0) -> pd.DataFrame:
    return pd.read_excel(path, sheet_name=sheet_name, engine="openpyxl")


def load_docx_tables(path: str) -> List[pd.DataFrame]:
    """Extrait chaque tableau d'un document Word comme un DataFrame separe."""
    from docx import Document
    doc = Document(path)
    frames = []
    for table in doc.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if not rows:
            continue
        header, *body = rows
        frames.append(pd.DataFrame(body, columns=header))
    return frames


def load_pptx_tables(path: str) -> List[pd.DataFrame]:
    """Extrait chaque tableau d'une presentation PowerPoint comme un DataFrame separe."""
    from pptx import Presentation
    prs = Presentation(path)
    frames = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if not shape.has_table:
                continue
            tbl = shape.table
            rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            if not rows:
                continue
            header, *body = rows
            frames.append(pd.DataFrame(body, columns=header))
    return frames


def load_any(path: str) -> List[pd.DataFrame]:
    """Point d'entree unique : detecte le format par extension et retourne
    toujours une liste de DataFrames (un seul element pour csv/excel)."""
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        return [load_csv(path)]
    if ext in (".xlsx", ".xls"):
        return [load_excel(path)]
    if ext == ".docx":
        return load_docx_tables(path)
    if ext == ".pptx":
        return load_pptx_tables(path)
    raise ValueError(f"Format non supporte: {ext}")
