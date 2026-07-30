"""Moteurs et sessions SQLAlchemy.

Deux moteurs coexistent : l'asynchrone sert l'API, le synchrone sert Alembic et
les scripts d'exploitation. Les faire cohabiter évite d'imposer une boucle
d'événements aux outils en ligne de commande.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Retourne le moteur asynchrone, créé au premier appel.

    `statement_timeout` est posé au niveau de la connexion : une requête qui
    dérape est coupée par la base, sans dépendre de la discipline de l'appelant.
    """
    settings = get_settings()
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        connect_args={
            "server_settings": {
                "statement_timeout": str(settings.db_statement_timeout_ms),
                "application_name": settings.otel_service_name,
            }
        },
    )


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Retourne la fabrique de sessions asynchrones."""
    return async_sessionmaker(
        bind=get_engine(),
        expire_on_commit=False,
        autoflush=False,
    )


async def get_session() -> AsyncIterator[AsyncSession]:
    """Fournit une session par requête, refermée quoi qu'il arrive.

    Yields:
        La session, annulée automatiquement si l'appelant lève.
    """
    async with get_session_factory()() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
