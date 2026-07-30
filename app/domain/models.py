"""Modèles SQLAlchemy 2.0 du schéma OLTP applicatif.

Ces classes décrivent les tables de `sql/oltp/` : elles ne les définissent pas.
Le SQL reste la source de vérité — il porte des éléments qu'aucun ORM ne sait
exprimer proprement : partitionnement par plage, déclencheur de chaînage de
hash, `REVOKE UPDATE, DELETE`.

Conséquence pratique : la migration Alembic initiale exécute les fichiers SQL
plutôt que de partir d'un `create_all()`. Ce module sert aux requêtes typées
et à la détection de dérive, pas à la génération du schéma.

`audit.event_log` est cartographiée en lecture seule côté ORM. Le
`REVOKE UPDATE, DELETE` de `05_roles.sql` est la garantie réelle (règle R5) ;
le refus applicatif n'est qu'un garde-fou qui échoue plus tôt et plus
lisiblement.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base déclarative commune à tous les modèles OLTP."""


# ─── Schéma `app` ─────────────────────────────────────────────────────────


class Tenant(Base):
    """Un locataire — un groupe hôtelier client de la plateforme."""

    __tablename__ = "tenant"
    __table_args__ = {"schema": "app"}

    tenant_key: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, unique=True)
    tenant_name: Mapped[str] = mapped_column(Text)
    # Référence au secret dans Vault, jamais le sel lui-même (règle R6).
    pii_salt_ref: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    users: Mapped[list[UserAccount]] = relationship(back_populates="tenant")


class UserAccount(Base):
    """Un compte utilisateur, rattaché à un et un seul locataire."""

    __tablename__ = "user_account"
    __table_args__ = (
        UniqueConstraint("tenant_key", "email", name="uq_user_email"),
        {"schema": "app"},
    )

    user_key: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_key: Mapped[int] = mapped_column(ForeignKey("app.tenant.tenant_key"))
    email: Mapped[str] = mapped_column(Text)
    # argon2id. Le clair ne transite ni en base ni dans les journaux.
    password_hash: Mapped[str] = mapped_column(Text)
    full_name: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_logins: Mapped[int] = mapped_column(SmallInteger, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tenant: Mapped[Tenant] = relationship(back_populates="users")
    roles: Mapped[list[UserRole]] = relationship(back_populates="user")
    hotel_access: Mapped[list[HotelAccess]] = relationship(back_populates="user")


class Role(Base):
    """Un rôle applicatif. Table de référence, alimentée par la migration."""

    __tablename__ = "role"
    __table_args__ = {"schema": "app"}

    role_key: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    role_code: Mapped[str] = mapped_column(Text, unique=True)
    role_name: Mapped[str] = mapped_column(Text)


class UserRole(Base):
    """Attribution d'un rôle à un utilisateur, avec sa traçabilité."""

    __tablename__ = "user_role"
    __table_args__ = {"schema": "app"}

    user_key: Mapped[int] = mapped_column(
        ForeignKey("app.user_account.user_key", ondelete="CASCADE"), primary_key=True
    )
    role_key: Mapped[int] = mapped_column(ForeignKey("app.role.role_key"), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("app.user_account.user_key"))

    user: Mapped[UserAccount] = relationship(back_populates="roles", foreign_keys=[user_key])
    role: Mapped[Role] = relationship()


class HotelAccess(Base):
    """Périmètre d'un utilisateur : les établissements qu'il peut voir.

    C'est la deuxième barrière du cloisonnement locataire, après le filtre par
    `tenant_key`. Les deux sont vérifiées par les tests d'isolation.
    """

    __tablename__ = "hotel_access"
    __table_args__ = {"schema": "app"}

    user_key: Mapped[int] = mapped_column(
        ForeignKey("app.user_account.user_key", ondelete="CASCADE"), primary_key=True
    )
    hotel_key: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    user: Mapped[UserAccount] = relationship(back_populates="hotel_access")


class PipelineState(Base):
    """Curseur d'extraction incrémentale, une ligne par source.

    Le curseur n'avance qu'APRÈS écriture confirmée en Bronze : une interruption
    au milieu de la pagination est rejouable sans doublon ni perte.
    """

    __tablename__ = "pipeline_state"
    __table_args__ = {"schema": "app"}

    source_name: Mapped[str] = mapped_column(Text, primary_key=True)
    cursor_value: Mapped[str | None] = mapped_column(Text)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_id: Mapped[str | None] = mapped_column(Text)
    n_rows_last_run: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdempotencyKey(Base):
    """Rejeu d'écriture API : même clé et même corps renvoient la réponse d'origine.

    Une même clé avec un corps différent est un conflit (409) : c'est un bug
    côté client, pas un rejeu.
    """

    __tablename__ = "idempotency_key"
    __table_args__ = (
        Index("idx_idempotency_expiry", "expires_at"),
        {"schema": "app"},
    )

    idempotency_key: Mapped[str] = mapped_column(Text, primary_key=True)
    user_key: Mapped[int] = mapped_column(ForeignKey("app.user_account.user_key"))
    request_hash: Mapped[str] = mapped_column(Text)
    response_status: Mapped[int | None] = mapped_column(SmallInteger)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HotelColumnMapping(Base):
    """Correspondance des colonnes source, par établissement (constat A19).

    Le moteur portait un `COLUMN_MAP` constant de module : deux établissements
    aux en-têtes différents ne pouvaient pas coexister.
    """

    __tablename__ = "hotel_column_mapping"
    __table_args__ = {"schema": "app"}

    hotel_key: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    logical_col: Mapped[str] = mapped_column(Text, primary_key=True)
    source_col: Mapped[str] = mapped_column(Text)


# ─── Schéma `audit` ───────────────────────────────────────────────────────


class EventLog(Base):
    """Journal d'audit append-only, chaîné par hash (règles R1 et R5).

    `prev_hash` et `entry_hash` sont calculés par un déclencheur PostgreSQL, pas
    par l'application : un client qui les fournirait verrait ses valeurs
    écrasées. Ne jamais les renseigner à l'insertion.

    La clé primaire est composite car la table est partitionnée par plage sur
    `created_at` — PostgreSQL exige que la clé de partitionnement en fasse
    partie.
    """

    __tablename__ = "event_log"
    __table_args__ = (
        PrimaryKeyConstraint("created_at", "event_id"),
        CheckConstraint(
            "actor_type in ('user','service','pipeline','system')",
            name="ck_event_log_actor_type",
        ),
        {"schema": "audit"},
    )

    event_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    row_ref: Mapped[str | None] = mapped_column(Text)
    hotel_key: Mapped[int | None] = mapped_column(BigInteger)
    request_id: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    prev_hash: Mapped[str | None] = mapped_column(Text)
    entry_hash: Mapped[str] = mapped_column(Text)


class DataQualityRun(Base):
    """Score de qualité d'une exécution de pipeline.

    Rendre la fiabilité mesurable est ce qui permet de bloquer sur un seuil
    plutôt que sur une impression.
    """

    __tablename__ = "data_quality_run"
    __table_args__ = (
        CheckConstraint("score between 0 and 1", name="ck_dq_score_range"),
        Index("idx_dq_run_time", "executed_at"),
        {"schema": "audit"},
    )

    run_key: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(Text)
    dag_id: Mapped[str] = mapped_column(Text)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # NUMERIC et non float : le score est comparé à un seuil bloquant, la
    # comparaison doit être exacte (règle R9).
    score: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    passed: Mapped[bool] = mapped_column(Boolean)
    n_rules: Mapped[int] = mapped_column(SmallInteger)
    n_failed: Mapped[int] = mapped_column(SmallInteger)
    blocking_failures: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


__all__ = [
    "Base",
    "DataQualityRun",
    "EventLog",
    "HotelAccess",
    "HotelColumnMapping",
    "IdempotencyKey",
    "PipelineState",
    "Role",
    "Tenant",
    "UserAccount",
    "UserRole",
]
