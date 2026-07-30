"""Fixtures des tests d'intégration : base réelle, schéma migré.

Ces tests exigent un PostgreSQL joignable via `DATABASE_URL_SYNC`. Ils sont
ignorés — jamais faussement verts — quand la variable est absente.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

SYNC_URL = os.getenv("DATABASE_URL_SYNC")
ASYNC_URL = os.getenv("DATABASE_URL")


@pytest.fixture(scope="session")
def sync_engine() -> Iterator[Engine]:
    """Moteur synchrone, pour les vérifications de privilèges et de schéma."""
    if not SYNC_URL:
        pytest.skip("DATABASE_URL_SYNC absente")
    engine = create_engine(SYNC_URL, future=True)
    yield engine
    engine.dispose()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Session asynchrone dont la transaction est annulée en fin de test.

    L'annulation garde la base propre entre les tests. Le journal d'audit étant
    append-only, un test qui validerait ses écritures les laisserait
    définitivement : le ROLLBACK est ici une nécessité, pas un confort.
    """
    if not ASYNC_URL:
        pytest.skip("DATABASE_URL absente")

    engine = create_async_engine(ASYNC_URL, poolclass=None)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as s:
        yield s
        await s.rollback()
    await engine.dispose()


@pytest.fixture
def clean_audit_log(sync_engine: Engine) -> Iterator[None]:
    """Vide `audit.event_log` avant le test, en tant que propriétaire.

    Le propriétaire de la table conserve le droit de TRUNCATE : c'est
    précisément ce que les tests d'append-only vérifient être refusé aux rôles
    applicatifs. Réservé aux tests.
    """
    with sync_engine.begin() as conn:
        conn.execute(text("truncate table audit.event_log"))
    yield
