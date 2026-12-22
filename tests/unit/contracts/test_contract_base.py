"""Invariants communs à tous les contrats.

Ces tests s'appliquent à l'ensemble du registre : un contrat ajouté demain les
subit sans qu'on ait à y penser.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

import pytest

from pipelines.contracts.base import ContractBase
from pipelines.contracts.registry import ALL_CONTRACTS, CONTRACTS_BY_VERSION

pytestmark = pytest.mark.unit

SCHEMA_DIR = Path(__file__).resolve().parents[3] / "pipelines" / "contracts" / "schemas"


@pytest.mark.parametrize("contract", ALL_CONTRACTS, ids=lambda c: c.CONTRACT_VERSION)
def test_contract_is_frozen(contract: type[ContractBase]) -> None:
    """Un contrat est une valeur : le muter après validation n'a pas de sens."""
    assert contract.model_config["frozen"] is True


@pytest.mark.parametrize("contract", ALL_CONTRACTS, ids=lambda c: c.CONTRACT_VERSION)
def test_contract_version_is_well_formed(contract: type[ContractBase]) -> None:
    """`<domaine>.<entité>.v<n>` — la version doit être analysable."""
    parts = contract.CONTRACT_VERSION.split(".")
    assert len(parts) == 3, contract.CONTRACT_VERSION
    assert parts[2].startswith("v")
    assert parts[2][1:].isdigit()


def test_contract_versions_are_unique() -> None:
    """Deux contrats partageant une version rendraient le lac ambigu."""
    assert len(CONTRACTS_BY_VERSION) == len(ALL_CONTRACTS)


@pytest.mark.parametrize("contract", ALL_CONTRACTS, ids=lambda c: c.CONTRACT_VERSION)
def test_exported_schema_matches_contract(contract: type[ContractBase]) -> None:
    """Le JSON Schema publié ne doit jamais dériver du modèle Pydantic."""
    path = SCHEMA_DIR / contract.schema_filename()
    assert path.exists(), "schéma manquant : lancer scripts/export_contract_schemas.py"

    exported = json.loads(path.read_text(encoding="utf-8"))
    assert exported["x-contract-version"] == contract.CONTRACT_VERSION
    assert exported["properties"].keys() == contract.model_json_schema()["properties"].keys()


def test_concrete_contract_without_version_is_refused_at_import() -> None:
    """Une donnée Bronze sans version de contrat est inexploitable plus tard."""
    with pytest.raises(TypeError, match="CONTRACT_VERSION"):

        class BrokenContract(ContractBase):
            field: str


def test_subclass_named_base_may_omit_version() -> None:
    """Une classe intermédiaire abstraite reste possible."""

    class IntermediateBase(ContractBase):
        shared_field: str

    class Concrete(IntermediateBase):
        CONTRACT_VERSION: ClassVar[str] = "test.concrete.v1"

    assert Concrete(shared_field="x").CONTRACT_VERSION == "test.concrete.v1"
