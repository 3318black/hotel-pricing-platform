# Plateforme Data — Tarification Hôtelière Dynamique

Plateforme complète d'ingestion, stockage, transformation, analyse et visualisation
de données pour le revenue management hôtelier, construite autour du moteur de
tarification `hotel_pricing_engine` (segmentation, `GradientBoostingRegressor`,
ANOVA, prix optimal, audit append-only).

## Documents de référence

| Document | Contenu |
|---|---|
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | Architecture complète : 15 sections, diagrammes Mermaid, justification de chaque choix technique, dette technique identifiée |
| [`PROJECT_IMPLEMENTATION.md`](./PROJECT_IMPLEMENTATION.md) | Plan d'exécution en 10 phases, exploitable directement par un agent IA |

## Démarrage en 5 minutes

```bash
cp .env.example .env          # ajuster si besoin
make bootstrap                # dépendances + pre-commit
make up                       # postgres · redis · rabbitmq · minio · airflow · superset
make migrate                  # schémas OLTP + audit + rôles
make warehouse-ddl            # modèle en étoile
make seed                     # données de démonstration (15 330 réservations)
make dbt-build                # Silver → Gold → marts
make api                      # http://localhost:8000/docs
```

> Les cibles `warehouse-ddl`, `seed`, `dbt-build` et `api` relèvent des phases 2
> à 5 du plan et ne sont pas encore opérationnelles. L'état livré s'arrête à
> `make migrate`.

### Sur Windows, sans `make`

`make` n'est pas fourni avec Windows et le `Makefile` suppose `/bin/bash`.
Les commandes équivalentes, depuis PowerShell à la racine du dépôt :

```powershell
$compose = @('-f','docker/docker-compose.yml','--env-file','.env')

# Démarrer les services (équivaut à `make up`)
docker compose @compose up -d postgres redis rabbitmq minio

# Appliquer les migrations (équivaut à `make migrate`)
docker run --rm --network dataplatform_default `
  -e DATABASE_URL_SYNC="postgresql+psycopg://dataplatform:CHANGE_ME_local_only@postgres:5432/dataplatform" `
  -v "${PWD}:/repo" -w /repo dataplatform-verify:local alembic upgrade head

# Voir les garanties de la phase 1 à l'œuvre
Get-Content scripts/demo_phase1.sql | docker compose @compose exec -T postgres `
  psql -U dataplatform -d dataplatform
```

L'image `dataplatform-verify:local` sert de bac à outils (ruff, mypy, pytest,
alembic). Pour lancer les tests ou le lint :

```powershell
$run = @('run','--rm','--network','dataplatform_default',
         '-e','DATABASE_URL_SYNC=postgresql+psycopg://dataplatform:CHANGE_ME_local_only@postgres:5432/dataplatform',
         '-e','DATABASE_URL=postgresql+asyncpg://dataplatform:CHANGE_ME_local_only@postgres:5432/dataplatform',
         '-v',"${PWD}:/repo",'-w','/repo','dataplatform-verify:local')

docker @run pytest -m unit -q          # tests unitaires
docker @run pytest -m integration -q   # tests d'intégration (base requise)
docker @run ruff check .               # lint
docker @run mypy .                     # typage strict
```

| Service | URL |
|---|---|
| API (Swagger) | http://localhost:8000/docs |
| Airflow | http://localhost:8080 |
| Superset | http://localhost:8088 |
| MinIO console | http://localhost:9001 |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |

## Principes non négociables

1. **Rien n'est jamais supprimé silencieusement.** Toute exclusion est logique et tracée.
2. Le modèle de demande reste **`GradientBoostingRegressor`** de scikit-learn.
3. `engine/hotel_pricing_engine/` est une **bibliothèque pure** : aucun I/O, aucune base.
4. `fct_price_recommendation` et `audit.event_log` sont **append-only**, garantis par les privilèges.
5. Aucune feature ML n'utilise d'information postérieure à `snapshot_date`.

## Commandes

`make help` liste toutes les cibles. Voir §18 de `PROJECT_IMPLEMENTATION.md`.

## Licence

Propriétaire.
