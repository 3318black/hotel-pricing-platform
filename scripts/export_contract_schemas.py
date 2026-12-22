"""Exporte les contrats de données en JSON Schema.

Le JSON Schema est le format que consomment les équipes qui ne sont pas en
Python — un intégrateur PMS, un partenaire, un outil de validation. Le
maintenir à la main dériverait immanquablement du modèle Pydantic ; il est donc
généré, versionné, et vérifié en CI.

Utilisation :
    python scripts/export_contract_schemas.py           # écrit les fichiers
    python scripts/export_contract_schemas.py --check   # vérifie sans écrire
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# Le script est un point d'entrée, appelé par le Makefile et la CI depuis des
# répertoires variables : il rend le dépôt importable plutôt que d'exiger un
# PYTHONPATH correctement positionné par l'appelant.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipelines.contracts.base import ContractBase  # noqa: E402
from pipelines.contracts.registry import ALL_CONTRACTS  # noqa: E402

SCHEMA_DIR = REPO_ROOT / "pipelines" / "contracts" / "schemas"


def render_schema(contract: type[ContractBase]) -> str:
    """Produit le JSON Schema d'un contrat, sous une forme stable.

    Les clés sont triées et l'indentation fixée : sans cela, une réécriture
    sans changement de fond produirait un diff, et la vérification en CI
    deviendrait du bruit.

    Args:
        contract: La classe de contrat à sérialiser.

    Returns:
        Le JSON Schema indenté, terminé par un saut de ligne.
    """
    schema = contract.model_json_schema()
    schema["$id"] = f"https://contracts.dataplatform.io/{contract.CONTRACT_VERSION}.json"
    schema["x-contract-version"] = contract.CONTRACT_VERSION
    return json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main() -> int:
    """Écrit ou vérifie les schémas.

    Returns:
        0 si tout est à jour ou écrit, 1 si un schéma a dérivé en mode `--check`.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="échoue si un schéma exporté diffère du contrat",
    )
    args = parser.parse_args()

    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    stale: list[str] = []

    for contract in ALL_CONTRACTS:
        target = SCHEMA_DIR / contract.schema_filename()
        rendered = render_schema(contract)

        if args.check:
            current = target.read_text(encoding="utf-8") if target.exists() else ""
            if current != rendered:
                stale.append(contract.CONTRACT_VERSION)
            continue

        target.write_text(rendered, encoding="utf-8")

    if stale:
        sys.stderr.write(
            "Schémas JSON désynchronisés : "
            + ", ".join(sorted(stale))
            + "\nExécuter : python scripts/export_contract_schemas.py\n"
        )
        return 1

    if not args.check:
        sys.stdout.write(f"{len(ALL_CONTRACTS)} schémas écrits dans {SCHEMA_DIR}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
