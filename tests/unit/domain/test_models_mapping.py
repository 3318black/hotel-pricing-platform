"""Cohérence de la cartographie SQLAlchemy.

Ces tests n'ont besoin d'aucune base : ils forcent la configuration des mappers,
ce qui suffit à faire tomber les relations ambiguës. Un modèle peut passer
`mypy --strict` et rester incapable de s'initialiser — le typage statique ne
résout pas les jointures.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import configure_mappers

from app.domain.models import Base, EventLog, UserAccount, UserRole

pytestmark = pytest.mark.unit


def test_every_mapper_configures() -> None:
    """Toutes les relations doivent être résolubles.

    `user_role` porte deux clés étrangères vers `user_account` — titulaire et
    octroyeur : sans `foreign_keys` explicite, l'initialisation échoue.
    """
    configure_mappers()


def test_user_roles_relationship_follows_the_holder_not_the_grantor() -> None:
    """La collection `roles` doit suivre le titulaire, pas celui qui a accordé."""
    configure_mappers()
    join_columns = UserAccount.roles.property.local_remote_pairs
    remote_columns = {remote.name for _, remote in join_columns}
    assert remote_columns == {"user_key"}


def test_declared_tables_match_the_expected_schemas() -> None:
    """Chaque table est rattachée au schéma que le SQL lui donne."""
    schemas = {table.name: table.schema for table in Base.metadata.tables.values()}
    assert schemas["event_log"] == "audit"
    assert schemas["data_quality_run"] == "audit"
    assert schemas["user_account"] == "app"
    assert schemas["tenant"] == "app"


def test_event_log_primary_key_includes_the_partition_key() -> None:
    """PostgreSQL exige que la clé de partitionnement fasse partie de la PK."""
    primary_key = {column.name for column in EventLog.__table__.primary_key}
    assert primary_key == {"created_at", "event_id"}


def test_user_role_primary_key_is_the_pair() -> None:
    """Un utilisateur ne peut pas se voir accorder deux fois le même rôle."""
    primary_key = {column.name for column in UserRole.__table__.primary_key}
    assert primary_key == {"user_key", "role_key"}
