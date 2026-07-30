"""Environnement Alembic.

L'URL de connexion vient de l'environnement, jamais d'`alembic.ini` : aucun
identifiant en dur (règle R6).

Les migrations utilisent le pilote **synchrone** (`psycopg`). Alembic est un
outil en ligne de commande ; lui imposer une boucle d'événements complique le
diagnostic sans rien apporter, alors que l'API garde son moteur asynchrone.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.domain.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Objets gérés hors ORM : Alembic ne doit pas proposer de les supprimer.
# `event_log` est partitionnée et porte un déclencheur de chaînage de hash ;
# l'autogénération ne sait décrire ni l'un ni l'autre.
UNMANAGED_TABLES = frozenset({"event_log_default"})


def get_database_url() -> str:
    """Lit l'URL synchrone depuis l'environnement.

    Returns:
        L'URL de connexion.

    Raises:
        RuntimeError: Si `DATABASE_URL_SYNC` est absente — mieux vaut échouer
            ici que se connecter à une base par défaut inattendue.
    """
    url = os.getenv("DATABASE_URL_SYNC")
    if not url:
        msg = (
            "DATABASE_URL_SYNC absente. Exemple : "
            "postgresql+psycopg://user:pass@localhost:5432/dataplatform"
        )
        raise RuntimeError(msg)
    return url


def include_object(
    obj: object,
    name: str | None,
    type_: str,
    reflected: bool,  # noqa: ARG001
    compare_to: object,  # noqa: ARG001
) -> bool:
    """Écarte de l'autogénération les objets gérés directement en SQL.

    Args:
        obj: L'objet de schéma considéré.
        name: Son nom.
        type_: Son type (`table`, `column`, `index`…).
        reflected: Inutilisé.
        compare_to: Inutilisé.

    Returns:
        `False` pour ignorer l'objet, `True` sinon.
    """
    del obj
    return not (type_ == "table" and name in UNMANAGED_TABLES)


def run_migrations_offline() -> None:
    """Génère le SQL sans se connecter (`alembic upgrade head --sql`)."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_object=include_object,
        version_table_schema="public",
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Applique les migrations sur une connexion réelle."""
    engine = create_engine(get_database_url(), poolclass=pool.NullPool, future=True)

    with engine.connect() as connection:
        # Échouer vite plutôt que bloquer la production derrière un verrou :
        # une migration qui attend est une migration qui bloque les écritures.
        connection.exec_driver_sql("set lock_timeout = '5s'")
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_object=include_object,
            compare_type=True,
            compare_server_default=True,
            version_table_schema="public",
        )
        with context.begin_transaction():
            context.run_migrations()

    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
