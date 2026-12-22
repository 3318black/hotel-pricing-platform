"""Hiérarchie d'exceptions métier de la plateforme.

Chaque exception porte les éléments nécessaires à la construction d'un
`ProblemDetail` RFC 9457 (§5.5) : un `error_type` stable qui sert de suffixe
d'URI documentaire, un titre lisible et un statut HTTP. La couche API traduit,
le cœur applicatif se contente de lever.
"""

from __future__ import annotations

from typing import Any

ERROR_TYPE_BASE_URI = "https://docs.dataplatform.io/errors"


class DataPlatformError(Exception):
    """Racine de toutes les erreurs métier de la plateforme.

    Attributes:
        error_type: Identifiant stable de la classe d'erreur, en kebab-case.
        title: Titre lisible, indépendant de l'occurrence.
        http_status: Statut HTTP associé lorsque l'erreur traverse l'API.
        context: Données structurées jointes aux journaux. Ne doit contenir
            aucune information sensible : le contenu est journalisé tel quel.
    """

    error_type = "internal-error"
    title = "Erreur interne"
    http_status = 500

    def __init__(self, detail: str, **context: Any) -> None:
        """Initialise l'erreur.

        Args:
            detail: Description de l'occurrence précise, destinée à l'appelant.
            **context: Paires clé-valeur jointes aux journaux structurés.
        """
        super().__init__(detail)
        self.detail = detail
        self.context: dict[str, Any] = context

    @property
    def type_uri(self) -> str:
        """URI documentaire stable de la classe d'erreur."""
        return f"{ERROR_TYPE_BASE_URI}/{self.error_type}"


class ContractViolation(DataPlatformError):
    """Une charge utile entrante ne respecte pas son contrat de données.

    Levée par la couche d'ingestion lorsqu'un enregistrement échoue à la
    validation du contrat versionné. L'enregistrement part en quarantaine, il
    n'est jamais supprimé (règle R1).
    """

    error_type = "contract-violation"
    title = "Violation de contrat de données"
    http_status = 422


class QualityGateFailed(DataPlatformError):
    """Une porte de qualité bloquante est en échec.

    Interrompt le pipeline en amont de la couche Gold : mieux vaut un retard
    visible qu'une recommandation tarifaire calculée sur des données douteuses.
    """

    error_type = "quality-gate-failed"
    title = "Porte de qualité en échec"
    http_status = 503


class TenantAccessDenied(DataPlatformError):
    """Accès demandé hors du périmètre du locataire ou de l'établissement.

    Le statut est 404 et non 403 : distinguer les deux permettrait d'énumérer
    les identifiants d'établissements d'autres locataires (§5.5).
    """

    error_type = "not-found"
    title = "Ressource introuvable"
    http_status = 404


class ModelNotReady(DataPlatformError):
    """Aucun modèle promu n'est disponible pour la demande.

    Couvre l'absence d'entraînement, un artefact illisible et un modèle dont
    la fenêtre de validité est dépassée.
    """

    error_type = "model-not-ready"
    title = "Modèle indisponible"
    http_status = 503


class AppendOnlyViolation(DataPlatformError):
    """Tentative de modifier ou supprimer une donnée append-only (R1, R5).

    En production, le `REVOKE UPDATE, DELETE` de `05_roles.sql` est la garantie
    réelle. Cette exception couvre le cas où il ne s'applique pas : en
    développement, le développeur se connecte souvent en propriétaire des
    tables, et le propriétaire, lui, a le droit de modifier.

    Sans ce garde-fou, un `UPDATE` fautif passerait en local et n'échouerait
    qu'une fois déployé — le pire moment pour le découvrir.
    """

    error_type = "append-only-violation"
    title = "Écriture interdite sur une donnée append-only"
    http_status = 403
