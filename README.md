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
