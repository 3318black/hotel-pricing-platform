"""Socle commun à tous les contrats de données.

Un contrat est le vocabulaire partagé entre une source et la plateforme. Il est
versionné : une évolution incompatible crée un `*_v2.py`, jamais une
modification en place — c'est ce qui permet de rejouer un historique ingéré
sous l'ancien contrat.

`extra="forbid"` est le choix structurant. Si une source ajoute un champ, la
ligne part en quarantaine et une alerte est levée, au lieu d'être ingérée en
silence. Découvrir six mois plus tard qu'une information utile arrivait sans
être lue coûte plus cher qu'une alerte le jour même.

Ce module n'importe que `pydantic` : les contrats sont le point le plus bas du
graphe de dépendances (§1.3).
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

CONTRACT_VERSION_FIELD = "_contract_version"


class ContractBase(BaseModel):
    """Racine de tous les contrats de données versionnés.

    Attributes:
        CONTRACT_VERSION: Identifiant versionné du contrat, de la forme
            `<domaine>.<entité>.v<n>`. Chaque sous-classe concrète doit le
            définir : l'absence est détectée à l'import, pas en production.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )

    CONTRACT_VERSION: ClassVar[str]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Refuse à l'import une sous-classe concrète sans `CONTRACT_VERSION`.

        Une donnée écrite en Bronze sans version de contrat est inexploitable :
        on ne sait plus sous quelles règles elle a été validée. Mieux vaut un
        échec au démarrage qu'un fichier Parquet orphelin.

        Args:
            **kwargs: Arguments transmis à `BaseModel.__init_subclass__`.

        Raises:
            TypeError: Si la sous-classe n'est pas abstraite et ne déclare pas
                de `CONTRACT_VERSION`.
        """
        super().__init_subclass__(**kwargs)
        is_abstract = cls.__name__.endswith("Base")
        if not is_abstract and "CONTRACT_VERSION" not in cls.__dict__:
            msg = f"{cls.__name__} doit déclarer CONTRACT_VERSION."
            raise TypeError(msg)

    def to_bronze_dict(self) -> dict[str, Any]:
        """Sérialise la ligne pour l'écriture en Bronze.

        Le mode `json` rend les `Decimal` sous forme de chaîne et les dates en
        ISO 8601 : aucun montant ne transite par un `float`, y compris à la
        frontière du lac (règle R9).

        Chaque ligne porte sa propre version de contrat. Le chemin de stockage
        la contient déjà, mais un fichier déplacé ou recopié perd son chemin —
        pas son contenu.

        Returns:
            Un dictionnaire JSON-sérialisable, augmenté de
            `_contract_version`.
        """
        payload: dict[str, Any] = self.model_dump(mode="json")
        payload[CONTRACT_VERSION_FIELD] = self.CONTRACT_VERSION
        return payload

    @classmethod
    def schema_filename(cls) -> str:
        """Nom du fichier JSON Schema exporté pour ce contrat.

        Returns:
            Le nom de fichier, dérivé de `CONTRACT_VERSION`.
        """
        return f"{cls.CONTRACT_VERSION}.json"
