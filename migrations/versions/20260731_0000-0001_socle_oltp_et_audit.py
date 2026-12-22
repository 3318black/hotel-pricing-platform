"""Socle OLTP : schémas, extensions, tables applicatives, audit chaîné, rôles.

La migration exécute les fichiers de `sql/oltp/` plutôt que de reconstruire le
schéma en Python. Ce n'est pas de la paresse : ces fichiers portent trois
choses qu'Alembic ne sait pas décrire correctement — le partitionnement par
plage d'`audit.event_log`, le déclencheur de chaînage de hash, et les
`REVOKE UPDATE, DELETE` qui rendent l'append-only réel (règles R1 et R5).

Les dupliquer en `op.create_table()` créerait deux sources de vérité qui
divergeraient à la première correction.

Revision ID: 0001
Revises:
Create Date: 2026-07-31
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_DIR = Path(__file__).resolve().parents[2] / "sql" / "oltp"

# Ordre imposé : les schémas avant les tables, les tables avant les privilèges.
SQL_FILES: tuple[str, ...] = (
    "01_schemas.sql",
    "02_extensions.sql",
    "03_app_tables.sql",
    "04_audit.sql",
    "05_roles.sql",
)

# Schémas créés par 01_schemas.sql, retirés dans l'ordre inverse au downgrade.
SCHEMAS: tuple[str, ...] = (
    "snapshots",
    "marts",
    "gold",
    "silver",
    "bronze",
    "audit",
    "app",
)

ROLES: tuple[str, ...] = (
    "api_reader",
    "api_writer",
    "bi_reader",
    "etl_writer",
    "auditor",
)


def upgrade() -> None:
    """Crée le socle OLTP en rejouant les fichiers SQL de référence."""
    for filename in SQL_FILES:
        statement = (SQL_DIR / filename).read_text(encoding="utf-8")
        op.execute(statement)


def downgrade() -> None:
    """Supprime le socle.

    Destructif par nature — c'est le propre d'un downgrade de migration
    initiale. La règle R1 protège les *données* d'une suppression silencieuse ;
    elle n'interdit pas de défaire un schéma explicitement, sur demande.
    """
    for schema in SCHEMAS:
        op.execute(f"drop schema if exists {schema} cascade")

    # Les rôles sont globaux à l'instance : un DROP SCHEMA ne les emporte pas.
    for role in ROLES:
        op.execute(f"drop role if exists {role}")
