"""Journal d'audit du moteur : collecte en mémoire, sans aucune écriture.

Corrige les constats A16, A17 et A18 de l'Annexe A de ARCHITECTURE.md. Le
journal était écrit en JSONL sur le disque local, dans un chemin relatif au
répertoire courant : perdu au redémarrage d'un conteneur, ouvert et refermé à
chaque événement, et contraire à la règle R3 (le moteur ne fait aucune I/O).

Le moteur collecte désormais les événements ; l'appelant les persiste dans
`audit.event_log` (append-only, chaîné par hash) via `app.services.audit`, en un
seul aller-retour grâce à `record_batch`. Les champs de `AuditEntry` reprennent
ceux de `AuditEvent` pour que la conversion soit directe.

Principe du TFM conservé : « nunca borramos nada ». Toute exclusion de donnée
est tracée, jamais supprimée en silence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Un événement tracé par le moteur.

    Attributes:
        action: Verbe de l'action, en anglais et en snake_case (`exclude_row`).
        reason: Motif lisible par un humain.
        row_ref: Référence de la ligne concernée, si applicable.
        extra: Contexte structuré, sérialisable en JSON.
        occurred_at: Horodatage aware en UTC (règle R10).
    """

    action: str
    reason: str | None = None
    row_ref: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class AuditLog:
    """Collecteur d'événements d'audit, en mémoire et dans l'ordre d'arrivée."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []

    def record(
        self,
        action: str,
        reason: str | None = None,
        row_ref: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> AuditEntry:
        entry = AuditEntry(action=action, reason=reason, row_ref=row_ref, extra=dict(extra or {}))
        self._entries.append(entry)
        return entry

    def record_batch(
        self,
        action: str,
        reasons: Iterable[str | None],
        row_refs: Iterable[str | None],
        extras: Iterable[Mapping[str, Any]] | None = None,
    ) -> int:
        """Trace un lot d'événements de même nature, avec un horodatage commun.

        Remplace la boucle `iterrows` du nettoyage (constat A2) : un appel par
        lot au lieu d'un appel par ligne exclue.
        """
        now = datetime.now(UTC)
        reasons, row_refs = list(reasons), list(row_refs)
        extras_list = list(extras) if extras is not None else [{}] * len(reasons)
        if not len(reasons) == len(row_refs) == len(extras_list):
            msg = "reasons, row_refs et extras doivent avoir la même longueur"
            raise ValueError(msg)
        self._entries.extend(
            AuditEntry(action=action, reason=r, row_ref=ref, extra=dict(x), occurred_at=now)
            for r, ref, x in zip(reasons, row_refs, extras_list, strict=True)
        )
        return len(reasons)

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        return tuple(self._entries)

    def read_all(self) -> list[dict[str, Any]]:
        """Les événements sous forme de dictionnaires, prêts à être persistés."""
        return [asdict(entry) for entry in self._entries]

    def __len__(self) -> int:
        return len(self._entries)
