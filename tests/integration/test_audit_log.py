"""Journal d'audit : chaînage, append-only, écriture par lot.

Ce sont les tests que `make test-critical` exécute en priorité. Ils vérifient
des garanties, pas des fonctionnalités : si l'un d'eux tombe, la traçabilité de
la plateforme n'est plus démontrable.
"""

from __future__ import annotations

import os
from itertools import pairwise

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppendOnlyViolation
from app.domain.models import EventLog
from app.services.audit import (
    AuditEvent,
    PostgresAuditSink,
    build_exclusion_events,
)

# Sauté plutôt que faussement vert quand aucune base n'est joignable.
requires_db = pytest.mark.skipif(
    not (os.getenv("DATABASE_URL") and os.getenv("DATABASE_URL_SYNC")),
    reason="DATABASE_URL et DATABASE_URL_SYNC requises",
)

pytestmark = [pytest.mark.integration, requires_db]


async def test_audit_chain_hash_is_computed_on_insert(
    session: AsyncSession, clean_audit_log: None
) -> None:
    """Un événement écrit reçoit un hash calculé par la base."""
    sink = PostgresAuditSink(session)
    await sink.record(
        AuditEvent(
            action="price_override",
            actor_id="u42",
            actor_type="user",
            reason="demande de la direction",
            row_ref="rec-9",
            hotel_key=1,
            extra={"amt_before": "260.00", "amt_after": "290.00"},
        )
    )

    row = (
        await session.execute(
            text("select actor_id, action, entry_hash, extra from audit.event_log")
        )
    ).one()

    assert row.actor_id == "u42"
    assert len(row.entry_hash) == 64  # SHA-256 hexadécimal
    assert row.extra["amt_after"] == "290.00"


async def test_audit_chain_is_continuous_across_a_batch(
    session: AsyncSession, clean_audit_log: None
) -> None:
    """L'écriture par lot ne court-circuite pas le chaînage (A2, A17)."""
    sink = PostgresAuditSink(session)
    events = build_exclusion_events(
        rows=[(f"r{i}", "precio_atipico") for i in range(50)],
        actor_id="quality_gate_bronze",
        run_id="run-2026-07-31",
        hotel_key=1,
    )

    written = await sink.record_batch(events)
    assert written == 50

    rows = (
        await session.execute(
            text("select prev_hash, entry_hash from audit.event_log order by event_id")
        )
    ).all()

    assert len(rows) == 50
    # Chaque entrée référence le hash de la précédente : la chaîne est continue.
    for previous, current in pairwise(rows):
        assert current.prev_hash == previous.entry_hash


async def test_record_batch_of_zero_events_is_a_no_op(session: AsyncSession) -> None:
    """Un lot vide ne doit produire ni écriture ni erreur."""
    assert await PostgresAuditSink(session).record_batch([]) == 0


async def test_audit_chain_verification_accepts_untouched_log(
    session: AsyncSession, clean_audit_log: None
) -> None:
    """La fonction de vérification valide une chaîne intacte."""
    await PostgresAuditSink(session).record_batch(
        build_exclusion_events(
            rows=[("r1", "fecha_invalida"), ("r2", "valor_negativo")],
            actor_id="quality_gate_bronze",
            run_id="run-1",
        )
    )

    result = (await session.execute(text("select * from audit.verify_chain()"))).one()
    assert result.is_valid is True
    assert result.n_checked == 2


def test_append_only_forbids_update_by_applicative_roles(sync_engine: Engine) -> None:
    """Règle R5 : l'append-only tient par les privilèges, pas par le code.

    Un développeur pressé ne peut pas contourner un REVOKE.
    """
    with sync_engine.connect() as conn:
        conn.execute(text("set role etl_writer"))
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text("update audit.event_log set reason = 'falsifie'"))
        conn.rollback()


def test_append_only_forbids_delete_by_applicative_roles(sync_engine: Engine) -> None:
    """Règle R1 : rien n'est jamais supprimé, y compris par un compte de service."""
    with sync_engine.connect() as conn:
        conn.execute(text("set role api_writer"))
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text("delete from audit.event_log"))
        conn.rollback()


async def test_append_only_orm_guard_refuses_update(
    session: AsyncSession, clean_audit_log: None
) -> None:
    """Le garde-fou ORM double le REVOKE là où celui-ci ne s'applique pas.

    En développement, la connexion se fait souvent en propriétaire des tables,
    et le propriétaire a le droit de modifier : sans ce garde-fou, un UPDATE
    fautif passerait en local pour n'échouer qu'en production.
    """
    await PostgresAuditSink(session).record(
        AuditEvent(action="login_success", actor_id="u1", actor_type="user")
    )
    await session.flush()

    entry = (await session.execute(select(EventLog))).scalars().one()
    entry.reason = "falsifie"

    with pytest.raises(AppendOnlyViolation, match="append-only"):
        await session.flush()


async def test_append_only_orm_guard_refuses_delete(
    session: AsyncSession, clean_audit_log: None
) -> None:
    """Règle R1 : la suppression est refusée avant même d'atteindre la base."""
    await PostgresAuditSink(session).record(
        AuditEvent(action="login_success", actor_id="u1", actor_type="user")
    )
    await session.flush()

    entry = (await session.execute(select(EventLog))).scalars().one()
    await session.delete(entry)

    with pytest.raises(AppendOnlyViolation, match="jamais supprimé"):
        await session.flush()
