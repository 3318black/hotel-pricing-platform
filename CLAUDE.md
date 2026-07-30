# Instructions projet — Plateforme Data Tarification Hôtelière

## Contexte

Plateforme de revenue management hôtelier construite **autour** d'un moteur de tarification existant et validé (`engine/hotel_pricing_engine/` — segmentation, `GradientBoostingRegressor`, ANOVA, prix optimal). Le moteur n'est **pas** à réécrire.

Deux documents font autorité. Les lire avant d'écrire du code :

| Document | Rôle |
|---|---|
| `ARCHITECTURE.md` | Référence architecturale. 15 sections. **Fait foi en cas de contradiction.** |
| `PROJECT_IMPLEMENTATION.md` | Plan d'exécution en 10 phases, avec critères d'acceptation vérifiables par commande |

Avant d'implémenter une tâche `T<n>.<m>`, lire la section de `ARCHITECTURE.md` qu'elle référence (`→ §x.y`) : elle contient le raisonnement, les pièges et le code de référence.

## Règles absolues — les violer invalide le travail

| # | Règle |
|---|---|
| R1 | **Rien n'est jamais supprimé silencieusement.** Exclusion logique (`is_excluded = true`), jamais `DELETE`. Toute exclusion, correction ou décision est tracée dans `audit.event_log` |
| R2 | Le modèle de demande reste **`sklearn.ensemble.GradientBoostingRegressor`**. Jamais XGBoost. Voir `docs/adr/0012` |
| R3 | `engine/hotel_pricing_engine/` n'importe **que** `numpy`, `pandas`, `scikit-learn`, `scipy`. Aucun I/O, aucune base, aucun HTTP |
| R4 | Aucune feature ML n'utilise d'information postérieure à `snapshot_date` |
| R5 | `fct_price_recommendation` et `audit.event_log` sont **append-only**, garanti par `REVOKE UPDATE, DELETE` |
| R6 | Aucun secret en dur, jamais |
| R7 | Aucun `SELECT *` en production. Aucune interpolation de nom de colonne utilisateur dans du SQL — liste blanche obligatoire |
| R8 | Word/PowerPoint traités **côté serveur uniquement**, jamais dans le navigateur |
| R9 | Montants en `Decimal` / `NUMERIC(12,2)`, jamais `float`, aux frontières et en base |
| R10 | Horodatages *aware* en UTC ; les dates de séjour sont **locales à l'établissement** |

## Où commencer

**Phase 0 de `PROJECT_IMPLEMENTATION.md`, tâches T0.1 à T0.14.** Ne pas passer à la Phase 1 avant que les 6 critères d'acceptation de la Phase 0 soient verts.

Trois choses à faire avant tout le reste :

```bash
git init && git add -A && git commit -m "chore: socle initial (architecture + squelette)"

# Les requirements/*.txt verrouillés n'existent pas encore — seuls les .in sont
# fournis. `make bootstrap` échouera tant que ceci n'est pas fait (tâche T0.2) :
pip install pip-tools
for f in requirements/*.in; do pip-compile --generate-hashes --resolver=backtracking "$f"; done

# Tâche T0.14 : répertoire parasite hérité de l'archive d'origine
rm -rf "engine/hotel_pricing_engine/{ingestion,models,stats,pricing,audit,demo,tests}"
```

## Corrections prioritaires du moteur

Vérifiées empiriquement, détail complet en Annexe A de `ARCHITECTURE.md`. Traiter dans cet ordre :

1. **A11, A12** — `api.py` : CORS `allow_origins=["*"]` et `/analyze` sans authentification. Exploitables immédiatement.
2. **A9** — `models/forecast.py` : `get_dummies` produit un schéma de colonnes dépendant des données. **Reproduit** : entraîné sur 2 catégories, appliqué à 1 → `ValueError: The feature names should match those that were passed during fit`. Un type de chambre retiré du PMS casse l'inférence en production. Remplacer par `OneHotEncoder(handle_unknown="ignore")` persisté avec le modèle.
3. **A16** — `audit/log.py` : audit en JSONL sur disque local, perdu au redémarrage d'un conteneur. Migrer vers `audit.event_log`.
4. **A1** — `ingestion/cleaning.py` règle 3 : le seuil ±3σ global exclut **0 ligne sur 15 330** (bornes [−72,6 ; 509,8] contre amplitude réelle [21,7 ; 503,9]). σ global = 2,5× σ intra-segment → effet de masquage. `pipelines/quality/outliers.py` contient le remplacement.
5. **A3, A4, A24** — prix optimal : `−a/(2b)` maximise le chiffre d'affaires et non la marge (l'optimum est à `+ c/2`), aucun plafond de capacité, aucune limite de variation journalière. `engine/hotel_pricing_engine/pricing/optimizer.py` est écrit et testé — le brancher dans le pipeline.
6. **A22** — aucun test livré alors que le README affirme « testé ». Filet de sécurité pour tout le reste.

## Référence de non-régression

Le pipeline sur `engine/hotel_pricing_engine/demo/demo_bookings.csv` (15 330 lignes) produit `MAE train = 3,12` et `MAE test = 3,17`. Toute modification du moteur doit reproduire ces valeurs à **±0,10** près. Ce test est la tâche T4.12.

## Conventions

Détail en §4 de `PROJECT_IMPLEMENTATION.md`. L'essentiel :

- Français pour documentation, docstrings et commentaires. **Anglais pour tous les identifiants de code.** L'existant mélange français/espagnol/anglais : aligner au fil des modifications, sans réécriture massive.
- dbt : `stg_<source>__<entité>` · `int_<domaine>__<verbe>` · `dim_<entité>` (singulier) · `fct_<événement>` · `mart_<domaine>__<grain>`
- Colonnes : `<entité>_key` (substitution) · `<entité>_id` (naturelle) · `amt_*` · `n_*` · `is_`/`has_` · `*_at` (TIMESTAMPTZ) · `*_date` (DATE) · `_*` (technique)
- Commits : Conventional Commits. Une PR = une tâche du plan.
- Les commentaires expliquent le **pourquoi**, jamais le **quoi**.

## Commandes

`make help` liste tout. Les plus utilisées :

```bash
make up                # postgres · redis · rabbitmq · minio · airflow · superset
make migrate           # Alembic
make warehouse-ddl     # modèle en étoile
make seed              # données de démonstration
make dbt-build         # Silver → Gold → marts (DuckDB)
make dbt-build-pg      # idem sur PostgreSQL — la CI exige les DEUX
make lint              # ruff + mypy --strict + sqlfluff
make arch              # import-linter : vérifie R3
make test-critical     # isolation locataire, fuite ML, append-only, chaîne d'audit, capacité
```

## Portabilité SQL

Le code dbt doit passer sur DuckDB **et** PostgreSQL à chaque commit. Utiliser les macros (`{{ dbt.dateadd(...) }}`, `{{ dataplatform.safe_divide(...) }}`), jamais une fonction spécifique à un moteur en dur. Les extraits SQL lisibles de `ARCHITECTURE.md` sont des illustrations ; le code du dépôt passe par `dbt/macros/portability.sql`.

## Deux limites à ne pas masquer

- **Endogénéité de l'élasticité** (§9.5). La courbe `rooms = a + b·price` est estimée sur données observationnelles : les prix passés ont été fixés *parce que* la demande anticipée était forte. `b` est biaisé vers zéro, donc le prix optimal est surestimé. Segmentation plus fine et contrôles atténuent ; seule l'expérimentation tarifaire randomisée règle vraiment. Afficher les bandes ±1 écart-type, pas un prix ponctuel.
- **`MIN_OBS_PER_SEGMENT = 5`** est trop faible pour ajuster une droite à deux paramètres. Conserver 5 comme seuil d'existence, exiger `n ≥ 20` pour afficher sans avertissement (`curve_is_reliable`).
