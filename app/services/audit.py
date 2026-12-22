"""Écriture du journal d'audit (corrections A2, A16, A17).

Le moteur écrivait son audit en JSONL sur le disque local du conteneur
(constat A16) : perdu au premier redémarrage, invisible depuis les autres
services, et sans aucune garantie d'intégrité. Le journal vit désormais dans
`audit.event_log`, append-only par privilèges et chaîné par hash.

Deux méthodes, et le choix entre elles compte :

- `record` écrit un événement unitaire — une connexion, un override de prix,
  une promotion de modèle.
- `record_batch` écrit une exclusion de masse en un seul aller-retour. Le
  nettoyage journalisait ligne à ligne dans une boucle `iterrows` (A2/A17) :
  invisible sur les 15 330 lignes de démonstration, plusieurs minutes sur les
  ~288 000 exclusions quotidiennes attendues en production.

`prev_hash` et `entry_hash` ne sont jamais fournis par l'appelant : ils sont
calculés par le déclencheur PostgreSQL. Les renseigner ici les ferait écraser,
en donnant l'illusion inverse.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ActorType = Literal["user", "service", "pipeline", "system"]

_INSERT_EVENT = text(
    """
    insert into audit.event_log
        (actor_type, actor_id, action, reason, row_ref,
         hotel_key, request_id, trace_id, extra)
    values
        (:actor_type, :actor_id, :action, :reason, :row_ref,
         :hotel_key, :request_id, :trace_id, cast(:extra as jsonb))
    """
)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Un événement métier à tracer.

    Attributes:
        action: Verbe de l'action, en anglais et en snake_case
            (`exclude_row`, `price_override`, `promote_model`).
        actor_id: Identifiant de l'acteur — clé utilisateur, nom de DAG,
            nom de service.
        actor_type: Nature de l'acteur.
        reason: Motif lisible par un humain. C'est ce que lira l'auditeur.
        row_ref: Référence de la ligne concernée, si applicable.
        hotel_key: Établissement concerné, pour filtrer par périmètre.
        request_id: Identifiant de la requête HTTP à l'origine de l'action.
        trace_id: Trace OpenTelemetry, pour relier l'audit aux journaux.
        extra: Contexte structuré. Ne doit contenir aucune donnée personnelle
            en clair : le contenu est conservé dix ans.
    """

    action: str
    actor_id: str
    actor_type: ActorType = "system"
    reason: str | None = None
    row_ref: str | None = None
    hotel_key: int | None = None
    request_id: str | None = None
    trace_id: str | None = None
    extra: Mapping[str, Any] | None = None


class AuditSink(Protocol):
    """Contrat d'écriture du journal d'audit.

    Le moteur et les pipelines dépendent de ce protocole, jamais de
    l'implémentation PostgreSQL : c'est ce qui permet de les tester sans base
    et de respecter la règle R3.
    """

    async def record(self, event: AuditEvent) -> None:
        """Écrit un événement unitaire."""
        ...

    async def record_batch(self, events: Sequence[AuditEvent]) -> int:
        """Écrit un lot d'événements en un seul aller-retour.

        Returns:
            Le nombre d'événements écrits.
        """
        ...


def _as_params(event: AuditEvent) -> dict[str, Any]:
    """Aplatit un événement en paramètres nommés pour l'insertion."""
    return {
        "actor_type": event.actor_type,
        "actor_id": event.actor_id,
        "action": event.action,
        "reason": event.reason,
        "row_ref": event.row_ref,
        "hotel_key": event.hotel_key,
        "request_id": event.request_id,
        "trace_id": event.trace_id,
        "extra": json.dumps(dict(event.extra or {}), ensure_ascii=False, default=str),
    }


class PostgresAuditSink:
    """Implémentation `audit.event_log` de l'`AuditSink`."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialise le puits d'audit.

        Args:
            session: Session asynchrone. La transaction est confiée à
                l'appelant : une exclusion et sa trace d'audit doivent être
                validées ensemble, ou pas du tout.
        """
        self._session = session

    async def record(self, event: AuditEvent) -> None:
        """Écrit un événement unitaire.

        Args:
            event: L'événement à tracer.
        """
        await self._session.execute(_INSERT_EVENT, _as_params(event))

    async def record_batch(self, events: Sequence[AuditEvent]) -> int:
        """Écrit un lot d'événements en un seul aller-retour.

        Corrige A2 et A17. Le déclencheur de chaînage reste appelé une fois par
        ligne — c'est ce qui garantit la chaîne — mais l'aller-retour réseau et
        l'analyse de la requête ne sont plus payés à chaque ligne.

        Args:
            events: Les événements à tracer. Un lot vide n'écrit rien.

        Returns:
            Le nombre d'événements écrits.
        """
        if not events:
            return 0

        await self._session.execute(_INSERT_EVENT, [_as_params(e) for e in events])
        return len(events)


def build_exclusion_events(
    *,
    rows: Iterable[tuple[str, str]],
    actor_id: str,
    run_id: str,
    hotel_key: int | None = None,
) -> list[AuditEvent]:
    """Construit les événements d'exclusion d'un lot de lignes.

    Règle R1 : une ligne écartée est marquée et tracée, jamais supprimée.

    Args:
        rows: Couples (référence de ligne, motif d'exclusion).
        actor_id: Pipeline à l'origine de l'exclusion.
        run_id: Exécution concernée, pour rejouer ou expliquer a posteriori.
        hotel_key: Établissement concerné, si connu.

    Returns:
        Les événements prêts pour `record_batch`.
    """
    return [
        AuditEvent(
            action="exclude_row",
            actor_id=actor_id,
            actor_type="pipeline",
            reason=reason,
            row_ref=row_ref,
            hotel_key=hotel_key,
            extra={"run_id": run_id},
        )
        for row_ref, reason in rows
    ]
