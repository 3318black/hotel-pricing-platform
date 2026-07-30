# PROJECT_IMPLEMENTATION.md

**Plan d'exécution destiné à un agent IA de développement** (Claude Code, Cursor, Codex, Windsurf, Cline, GitHub Copilot).

> **Lis ce document en entier avant d'écrire une seule ligne de code.** Il est conçu pour être auto-suffisant : tu ne dois pas avoir besoin de poser de question pour démarrer. Si une information manque réellement, applique l'hypothèse par défaut indiquée en §0.4, écris-la dans `docs/adr/`, et continue.
>
> Le document de référence architecturale est `ARCHITECTURE.md`, dans le même dossier. Chaque tâche ci-dessous renvoie à sa section (`→ §x.y`). Consulte-la avant d'implémenter la tâche : elle contient le raisonnement, les pièges et le code de référence.

---

## Table des matières

- [0. Cadre](#0-cadre)
- [1. Vision et objectifs métier](#1-vision-et-objectifs-métier)
- [2. Architecture — rappel opérationnel](#2-architecture--rappel-opérationnel)
- [3. Stack technique imposée](#3-stack-technique-imposée)
- [4. Conventions](#4-conventions)
- [5. Arborescence complète](#5-arborescence-complète)
- [6. Dépendances à installer](#6-dépendances-à-installer)
- [7. Ordre exact de développement — les 10 phases](#7-ordre-exact-de-développement--les-10-phases)
- [8. Interfaces entre modules](#8-interfaces-entre-modules)
- [9. Schémas de données](#9-schémas-de-données)
- [10. Endpoints API](#10-endpoints-api)
- [11. Workflows ETL / ELT](#11-workflows-etl--elt)
- [12. Dashboards à construire](#12-dashboards-à-construire)
- [13. Tests à écrire](#13-tests-à-écrire)
- [14. Règles de sécurité](#14-règles-de-sécurité)
- [15. Optimisations de performance](#15-optimisations-de-performance)
- [16. Bonnes pratiques de code](#16-bonnes-pratiques-de-code)
- [17. Règles de documentation](#17-règles-de-documentation)
- [18. Commandes](#18-commandes)
- [19. Définition de « terminé »](#19-définition-de-terminé)

---

## 0. Cadre

### 0.1 Point de départ

Le dépôt contient déjà, dans `engine/hotel_pricing_engine/`, un moteur de tarification fonctionnel et validé de bout en bout sur 15 330 réservations synthétiques (MAE train 3,12 / test 3,17 ; 48 segments ; ANOVA confirmant le mois et le type de chambre comme facteurs dominants).

**Tu ne réécris pas ce moteur.** Tu construis la plateforme *autour* de lui, et tu appliques les corrections précises listées en Annexe A de `ARCHITECTURE.md`. Le moteur reste une bibliothèque Python pure, sans I/O ni accès base.

### 0.2 Règles absolues — les violer invalide le travail

| # | Règle | Vérification |
|---|---|---|
| R1 | **Rien n'est jamais supprimé silencieusement.** Toute exclusion, correction ou décision est tracée dans `audit.event_log`. Les exclusions sont logiques (`is_excluded = true`), jamais physiques | Test d'intégration + `REVOKE DELETE` |
| R2 | Le modèle de demande reste **`sklearn.ensemble.GradientBoostingRegressor`**. Jamais XGBoost | Revue de code, `grep -r xgboost` doit être vide dans `engine/` |
| R3 | `engine/hotel_pricing_engine/` n'importe **que** `numpy`, `pandas`, `scikit-learn`, `scipy`, `platform_core` | `import-linter` en CI |
| R4 | Aucune feature ML ne peut utiliser d'information postérieure à `snapshot_date` | Test de fuite de données dédié |
| R5 | `fct_price_recommendation` et `audit.event_log` sont **append-only**, garanti par `REVOKE UPDATE, DELETE` | Test d'intégration |
| R6 | Aucun secret en dur, jamais | `gitleaks` en pre-commit et en CI |
| R7 | Aucun `SELECT *` en production ; aucune interpolation de nom de colonne utilisateur dans du SQL | `sqlfluff` + revue |
| R8 | Documents Word/PowerPoint traités **côté serveur uniquement**, jamais dans le navigateur | Revue de code frontend |
| R9 | Montants en `Decimal` / `NUMERIC(12,2)`, jamais en `float`, aux frontières et en base | `mypy --strict` + revue |
| R10 | Tout horodatage est *aware* et en UTC ; les dates de séjour sont locales à l'établissement | `ruff` règle `DTZ` |

### 0.3 Priorités

| Priorité | Phases | Pourquoi cet ordre |
|---|---|---|
| **P0 — bloquant** | Phase 0 à 3 | Sans socle, contrats, entrepôt et qualité, tout le reste est bâti sur du sable |
| **P1 — cœur de valeur** | Phase 4 à 6 | Le moteur intégré, l'API et l'orchestration constituent le produit minimum vendable |
| **P2 — adoption** | Phase 7 à 8 | Analytics et dashboards : sans eux, personne n'utilise la plateforme |
| **P3 — durcissement** | Phase 9 | Sécurité avancée, K8s, DR : indispensable avant la production réelle |

### 0.4 Hypothèses par défaut si l'information manque

| Sujet | Valeur par défaut |
|---|---|
| Devise | `EUR` |
| Fuseau des horodatages système | `UTC` |
| Locale et langue de la documentation | Français ; identifiants de code en anglais |
| Fenêtre de repricing | 400 nuits futures |
| Nombre d'établissements de dimensionnement | 500 |
| Types de chambre par établissement | 8 |
| Coût marginal par chambre vendue | 25 € (`dim_room_type.marginal_cost_eur`) |
| Seuil de fiabilité d'un segment | `n ≥ 20` pour affichage sans avertissement, `n ≥ 5` pour existence |
| Base de données cible initiale | PostgreSQL 16 |
| Cible dbt en développement | DuckDB |
| Fournisseur de rate shopping | Simulé (`mock`) jusqu'à contrat réel |

---

## 1. Vision et objectifs métier

### 1.1 Vision

Transformer un moteur de tarification qui lit un CSV en **service de revenue management multi-établissements** : ingestion continue depuis les PMS, entrepôt historisé et auditable, recommandations de prix versionnées et explicables, dashboards opérationnels, API pour le dashboard React et pour l'agent Claude.

### 1.2 Objectifs métier et mesures de succès

| # | Objectif | Indicateur | Cible |
|---|---|---|---|
| O1 | Augmenter le RevPAR des établissements clients | RevPAR vs période comparable N−1, à conditions de marché égales | +3 à 7 % à 12 mois |
| O2 | Prévoir la demande mieux que la méthode du secteur | MAE du modèle vs MAE de `OTB + pickup historique` | MAE modèle < 0,70 × MAE référence |
| O3 | Faire gagner du temps aux revenue managers | Temps passé sur la révision tarifaire quotidienne | −60 % |
| O4 | Obtenir la confiance dans les recommandations | Taux de recommandations écartées | < 20 % à 6 mois |
| O5 | Garantir la traçabilité complète des décisions de prix | Part de recommandations dont on peut reconstituer l'intégralité des données sources | 100 % |
| O6 | Assurer la fiabilité de la donnée | Score de qualité quotidien | ≥ 0,95 en médiane, jamais < 0,80 en production |
| O7 | Passer l'échelle | Volume ingéré par jour sans dégradation de SLA | ≥ 6 M lignes/jour |

### 1.3 Utilisateurs et ce qu'ils attendent

| Utilisateur | Attente principale | Écran / interface |
|---|---|---|
| Revenue manager | « Quel prix afficher pour les 400 prochaines nuits, et pourquoi ? » | Dashboard D2 (calendrier de prix, drill-down) |
| Directeur d'établissement | « Est-ce que je surperforme mon marché ? » | Dashboard D1 (RGI, RevPAR vs budget) |
| Data analyst | « Je veux explorer librement sans casser quoi que ce soit » | Superset + notebooks sur `mart_*` |
| Data engineer | « Le pipeline est-il sain, et où est le problème ? » | Dashboard D3 + Airflow |
| Data scientist | « Mon modèle dérive-t-il ? » | Dashboard D4 + registre de modèles |
| Agent Claude | « Orchestrer une analyse et proposer une action » | API REST v1 |
| DPO / auditeur | « Prouve-moi ce qui a été fait de cette donnée » | `audit.event_log` + endpoint d'audit |

---

## 2. Architecture — rappel opérationnel

```mermaid
flowchart LR
    S["Sources<br/>PMS · rate shop · événements<br/>météo · fichiers · CDC"]
    --> I["Ingestion<br/>contrats Pydantic v2<br/>quarantaine"]
    --> B["🥉 Bronze<br/>Parquet immuable"]
    --> Q["Porte de qualité<br/>BLOQUANTE"]
    --> D["dbt<br/>Silver → Gold étoile"]
    --> M["Marts<br/>revenue · pricing · ml_features"]
    --> E["Moteur<br/>segmentation · GBR<br/>courbes · prix optimal"]
    --> R["fct_price_recommendation<br/>append-only"]
    --> A["API FastAPI"]
    --> C["Next.js · Superset · Power BI<br/>Jupyter · Agent Claude"]
```

Sept couches, chacune ne connaissant que la précédente (→ §1.2 de `ARCHITECTURE.md`) : Sources → Ingestion → Bronze → Silver/Gold → Métier/ML → Service → Consommation.

**Le volume vient des snapshots, pas des réservations** (→ §3.2). `fct_booking_curve`, `fct_price_recommendation` et `fct_inventory_daily` représentent 84 % des 5,77 M lignes/jour. Dimensionne, partitionne et teste en conséquence.

---

## 3. Stack technique imposée

### Backend

| Technologie | Version minimale | Où |
|---|---|---|
| Python | 3.13 | Partout |
| FastAPI | 0.115 | `api/` |
| SQLAlchemy | 2.0 | `app/`, `api/` |
| Alembic | 1.13 | `migrations/` |
| Pydantic | 2.9 | Contrats, schémas API |
| PostgreSQL | 16 | OLTP + entrepôt |
| Redis | 7 | Cache, verrous, rate limiting |
| Celery | 5.4 | Tâches asynchrones |
| RabbitMQ | 3.13 | Broker Celery (quorum queues) |
| Apache Airflow | 2.9 | `dags/` |
| dbt-core | 1.8 | `dbt/` (+ `dbt-duckdb`, `dbt-postgres`) |
| Apache Spark | 3.5 | Batch > 50 M lignes, backfill |
| Pandas | 2.2 | **Uniquement** dans `engine/` |
| Polars | 1.x | `pipelines/`, `analytics/` |
| PyArrow | 17 | Parquet |
| DuckDB | 1.1 | Analytique locale, cible dbt dev |
| scikit-learn | 1.5 | Modèle de demande (R2) |
| scipy | 1.14 | ANOVA |
| Docker / Compose | 27 / v2 | Dev et petite prod |
| Kubernetes / Helm | 1.30 / 3 | Production |

### Frontend (si interface développée)

React 19 · Next.js 15 (App Router) · TypeScript 5.6 (`strict`) · Tailwind CSS 4 · TanStack Query 5 · Recharts 2 · shadcn/ui · **Zod** (validation de toute réponse API au runtime) · **Axios** (tous les appels HTTP, jamais `fetch` nu).

### Data & BI

SQL · Apache Superset (self-hosted, BI par défaut) · Power BI · Tableau · Looker Studio · Jupyter.

### DevOps

Git · GitHub Actions · Prometheus · Grafana · Loki · OpenTelemetry · Nginx.

---

## 4. Conventions

### 4.1 Nommage

| Élément | Convention | Exemple |
|---|---|---|
| Module Python | `snake_case` | `demand_curve.py` |
| Classe | `PascalCase` | `IncrementalApiExtractor` |
| Fonction / variable | `snake_case` | `flag_outliers_by_segment` |
| Constante | `UPPER_SNAKE` | `MIN_OBS_PER_SEGMENT` |
| Staging dbt | `stg_<source>__<entité>` | `stg_mews__bookings` |
| Intermediate dbt | `int_<domaine>__<verbe>` | `int_bookings__deduplicated` |
| Dimension | `dim_<entité>` (singulier) | `dim_room_type` |
| Fait | `fct_<événement>` | `fct_room_night` |
| Mart | `mart_<domaine>__<grain>` | `mart_revenue__daily` |
| Vue matérialisée | `mv_<sujet>` | `mv_kpi_daily_hotel` |
| Clé de substitution | `<entité>_key` | `hotel_key` |
| Clé naturelle | `<entité>_id` | `hotel_id` |
| Montant | `amt_<sujet>_<devise>` | `amt_room_revenue_eur` |
| Compte | `n_<sujet>` | `n_room_nights_sold` |
| Ratio | `<sujet>_rate` / `pct_<sujet>` | `occupancy_rate` |
| Booléen | `is_` / `has_` | `is_excluded` |
| Horodatage | `<verbe>_at` (TIMESTAMPTZ UTC) | `created_at` |
| Date | `<sujet>_date` (DATE, locale) | `stay_date` |
| Colonne technique | préfixe `_` | `_loaded_at` |
| DAG | `<domaine>_<action>_<fréquence>` | `pms_ingest_daily` |
| Tâche Airflow | `<verbe>_<objet>` | `assert_freshness` |
| Branche | `feat/` `fix/` `chore/` `docs/` + `<ticket>-<slug>` | `feat/DP-142-booking-curve` |
| Commit | Conventional Commits | `feat(pricing): plafond de capacité` |
| Endpoint | `kebab-case`, pluriel | `/api/v1/booking-curve` |
| Métrique | `<domaine>_<sujet>_<unité>` | `pipeline_rows_ingested_total` |
| Fichier de test | `test_<module>.py` | `test_demand_curve.py` |
| Fixture pytest | `<sujet>_fixture` ou nom explicite | `seed_two_tenants` |

### 4.2 Langue

Français pour la documentation, les docstrings, les commentaires et les messages destinés à l'utilisateur. **Anglais pour tous les identifiants de code** (variables, fonctions, colonnes, tables). Le moteur existant mélange français, espagnol et anglais (constat A20) : les nouveaux fichiers appliquent la règle, l'existant est aligné progressivement sans réécriture massive.

### 4.3 Git

- Une PR = une tâche de ce document. Titre = `<type>(<scope>): <description>` + référence de tâche.
- Aucun *force push* sur `main`. Squash merge.
- Toute PR doit passer les 9 portes de CI (→ §12.4 de `ARCHITECTURE.md`).

---

## 5. Arborescence complète

Voir §13 de `ARCHITECTURE.md` pour l'arborescence commentée. La structure est déjà créée dans le dépôt. Ne la modifie pas sans ADR.

```
data-platform/
├── ARCHITECTURE.md · PROJECT_IMPLEMENTATION.md · README.md · Makefile
├── pyproject.toml · .env.example · .pre-commit-config.yaml · .importlinter
├── app/{core,domain,services}/
├── api/{main.py,deps,middleware,v1/{routers,schemas}}/
├── engine/hotel_pricing_engine/{ingestion,models,pricing,stats,audit,demo}/
├── pipelines/{contracts,extract,transform,load,quality}/
├── dags/{ingestion,quality,ml,reporting,maintenance,common}/
├── dbt/{models/{staging,intermediate,marts/{core,revenue,pricing,ml}},snapshots,macros,seeds,tests}/
├── analytics/{kpi,descriptive,timeseries,cohorts,segmentation,funnel,rfm,abc,anomaly}/
├── warehouse/{ddl,seeds,macros}/
├── sql/{oltp,warehouse,marts,maintenance}/
├── migrations/versions/
├── notebooks/ · dashboards/{superset,powerbi,looker}/ · frontend/
├── scripts/ · config/{env,airflow,dbt,spark,postgres,nginx}/
├── tests/{unit,integration,e2e,dags,fixtures}/
├── docs/{architecture,adr,guides,runbooks,compliance}/
├── docker/ · kubernetes/{base,overlays,helm}/ · monitoring/ · deployment/
```

---

## 6. Dépendances à installer

### 6.1 Fichiers de dépendances

Utilise `pip-compile --generate-hashes` (pip-tools) pour produire les `.txt` verrouillés depuis les `.in`.

```
requirements/
├── base.in        # noyau partagé
├── api.in         # -r base.in + FastAPI, uvicorn, SQLAlchemy, alembic, celery
├── pipelines.in   # -r base.in + polars, pyarrow, duckdb, httpx, tenacity, boto3
├── engine.in      # pandas, numpy, scikit-learn, scipy, openpyxl, python-docx, python-pptx
├── airflow.in     # -c constraints Airflow 2.9 + providers
├── analytics.in   # -r base.in + statsmodels, ruptures, matplotlib, seaborn, plotly
├── dev.in         # pytest, hypothesis, testcontainers, ruff, mypy, sqlfluff, bandit...
└── *.txt          # générés, avec hashes — les seuls installés
```

`requirements/base.in`

```
pydantic>=2.9,<3
pydantic-settings>=2.5
structlog>=24.4
orjson>=3.10
python-dateutil>=2.9
pytz>=2024.2
tenacity>=9.0
```

`requirements/api.in`

```
-r base.in
fastapi>=0.115
uvicorn[standard]>=0.32
sqlalchemy[asyncio]>=2.0.35
asyncpg>=0.29
psycopg[binary,pool]>=3.2
alembic>=1.13
redis[hiredis]>=5.1
celery[redis]>=5.4
kombu>=5.4
python-jose[cryptography]>=3.3
argon2-cffi>=23.1
python-multipart>=0.0.12
slowapi>=0.1.9
prometheus-fastapi-instrumentator>=7.0
opentelemetry-distro>=0.48b0
opentelemetry-instrumentation-fastapi>=0.48b0
opentelemetry-instrumentation-sqlalchemy>=0.48b0
opentelemetry-exporter-otlp>=1.27
```

`requirements/pipelines.in`

```
-r base.in
polars>=1.9
pyarrow>=17
duckdb>=1.1
httpx[http2]>=0.27
boto3>=1.35
s3fs>=2024.9
lxml>=5.3
charset-normalizer>=3.4
xmltodict>=0.14
psycopg[binary]>=3.2
```

`requirements/engine.in` — **ne pas élargir** (règle R3)

```
pandas>=2.2,<3
numpy>=1.26,<3
scikit-learn>=1.5,<2
scipy>=1.14
openpyxl>=3.1
python-docx>=1.1
python-pptx>=1.0
joblib>=1.4
```

`requirements/dev.in`

```
pytest>=8.3
pytest-asyncio>=0.24
pytest-cov>=5.0
pytest-xdist>=3.6
hypothesis>=6.112
testcontainers[postgres,redis,minio]>=4.8
respx>=0.21
faker>=30
locust>=2.31
ruff>=0.7
mypy>=1.11
types-python-dateutil
sqlfluff>=3.2
sqlfluff-templater-dbt>=3.2
bandit>=1.7
pip-audit>=2.7
import-linter>=2.1
pre-commit>=4.0
detect-secrets>=1.5
```

### 6.2 dbt

`dbt/packages.yml`

```yaml
packages:
  - package: dbt-labs/dbt_utils
    version: [">=1.3.0", "<2.0.0"]
  - package: calogica/dbt_expectations
    version: [">=0.10.0", "<0.11.0"]
  - package: dbt-labs/codegen
    version: [">=0.13.0", "<0.14.0"]
  - package: dbt-labs/audit_helper
    version: [">=0.12.0", "<0.13.0"]
```

### 6.3 Frontend

```
next@15 react@19 react-dom@19 typescript@5.6
@tanstack/react-query@5 axios zod
tailwindcss@4 class-variance-authority clsx tailwind-merge lucide-react
recharts@2 date-fns
-- dev --
vitest @testing-library/react @playwright/test eslint prettier
```

### 6.4 Extensions PostgreSQL requises

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;            -- hachage, chiffrement de colonnes
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;  -- profilage de requêtes
CREATE EXTENSION IF NOT EXISTS btree_gist;          -- contrainte EXCLUDE sur SCD2
CREATE EXTENSION IF NOT EXISTS pg_partman;          -- partitions automatiques
CREATE EXTENSION IF NOT EXISTS pg_trgm;             -- recherche floue sur libellés
```

---

## 7. Ordre exact de développement — les 10 phases

> Chaque phase est livrable et testable. **Ne commence pas une phase avant que les critères d'acceptation de la précédente soient tous verts.** Chaque tâche indique sa priorité, son estimation et les sections de `ARCHITECTURE.md` à lire.

### Phase 0 — Socle du dépôt (P0)

**Objectif** : un dépôt qui démarre, se teste et se vérifie en une commande.

- [ ] **T0.1** `pyproject.toml` : métadonnées, config `ruff` (line-length 100, règles `E,F,W,I,N,UP,B,A,C4,DTZ,T20,SIM,ARG,PTH,PL,RUF,D`), `mypy --strict`, `pytest`, `coverage` (fail-under 85). → §14.1
- [ ] **T0.2** `requirements/*.in` puis `pip-compile --generate-hashes` pour tous. → §6.1
- [ ] **T0.3** `.env.example` avec **toutes** les variables et des valeurs factices explicitement fausses.
- [ ] **T0.4** `app/core/config.py` : `Settings(BaseSettings)` Pydantic v2, chargement `config/env/*.yaml` + surcharge par variables d'environnement, validation stricte au démarrage (`extra="forbid"`).
- [ ] **T0.5** `app/core/logging.py` : `structlog` JSON + processeur de rédaction des champs sensibles + contexte de trace. → §5.6
- [ ] **T0.6** `app/core/exceptions.py` : hiérarchie d'exceptions métier (`DataPlatformError` → `ContractViolation`, `QualityGateFailed`, `TenantAccessDenied`, `ModelNotReady`).
- [ ] **T0.7** `.pre-commit-config.yaml` : ruff, ruff-format, mypy, sqlfluff, gitleaks, detect-secrets, check-yaml, end-of-file-fixer, no-commit-to-branch (main).
- [ ] **T0.8** `.importlinter` : contrats du graphe de dépendances (R3). → §1.3
- [ ] **T0.9** `Makefile` : toutes les cibles de §18.
- [ ] **T0.10** `docker/docker-compose.yml` : postgres, redis, rabbitmq, minio, api, worker, airflow, superset, prometheus, grafana. Volumes nommés, healthchecks, réseau dédié.
- [ ] **T0.11** `docker/*.Dockerfile` : api, worker, airflow, pipelines. Multi-étapes, non-root UID 10001, `--require-hashes`, healthcheck. → §12.2
- [ ] **T0.12** `.github/workflows/ci.yml` : les 9 portes. → §12.4
- [ ] **T0.13** `README.md` : démarrage en 5 minutes.
- [ ] **T0.14** Nettoyer le répertoire parasite `{ingestion,models,...}` dans `engine/` (constat A21).

**Critères d'acceptation**

| Critère | Commande de vérification |
|---|---|
| `make up` démarre tous les services, tous sains | `docker compose ps` → tous `healthy` |
| `make lint` passe sans erreur | `make lint` → exit 0 |
| `make test` passe (même avec 0 test métier) | `make test` → exit 0 |
| CI verte sur une PR vide | GitHub Actions |
| Aucun secret détecté | `gitleaks detect --no-git` → exit 0 |
| `.env.example` couvre toutes les variables de `Settings` | Test unitaire dédié |

---

### Phase 1 — Contrats de données et OLTP (P0)

**Objectif** : le vocabulaire partagé et le socle transactionnel, avec audit inaltérable.

- [ ] **T1.1** `pipelines/contracts/base.py` : `ContractBase(BaseModel)` avec `model_config = ConfigDict(extra="forbid", frozen=True)`, `CONTRACT_VERSION: ClassVar[str]`, méthode `to_bronze_dict()`.
- [ ] **T1.2** Contrats PMS : `booking_v1.py`, `inventory_v1.py`, `room_type_v1.py`, `rate_plan_v1.py`. → §1.4 pour le modèle complet de `BookingV1`.
- [ ] **T1.3** Contrats externes : `competitor_rate_v1.py`, `event_v1.py`, `weather_v1.py`.
- [ ] **T1.4** Contrat fichier : `manual_bookings_v1.py` — tolérant (les fichiers humains sont sales), avec normalisation des noms de colonnes.
- [ ] **T1.5** Export automatique en JSON Schema → `pipelines/contracts/schemas/*.json`, vérifié en CI (un contrat modifié sans régénération fait échouer la CI).
- [ ] **T1.6** `sql/oltp/01_schemas.sql` : schémas `app`, `audit`, `bronze`, `silver`, `gold`, `marts`, `snapshots`.
- [ ] **T1.7** `sql/oltp/02_extensions.sql` → §6.4.
- [ ] **T1.8** `sql/oltp/03_app_tables.sql` : `app.tenant`, `app.user_account`, `app.role`, `app.user_role`, `app.hotel_access`, `app.pipeline_state` (curseurs), `app.idempotency_key`.
- [ ] **T1.9** `sql/oltp/04_audit.sql` : `audit.event_log` partitionnée + trigger de chaînage de hash + fonction de vérification de chaîne. → §11.5
- [ ] **T1.10** `sql/oltp/05_roles.sql` : rôles, `GRANT`, et surtout les `REVOKE UPDATE, DELETE` (R1, R5). → §11.2
- [ ] **T1.11** Modèles SQLAlchemy 2.0 (`app/domain/models.py`) avec `Mapped[]` / `mapped_column()`, typés.
- [ ] **T1.12** Alembic : `alembic init migrations`, configuration async, première migration = tout le contenu de `sql/oltp/`.
- [ ] **T1.13** `app/services/audit.py` : `AuditSink` avec `record()` **et `record_batch()`** (correction A2/A17). → §10.7

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Tous les contrats valident un cas nominal et rejettent 5 cas limites chacun | `pytest tests/unit/contracts` |
| `alembic upgrade head` puis `downgrade base` fonctionne | Test d'intégration |
| Un `UPDATE` sur `audit.event_log` avec le rôle `etl_writer` échoue | `pytest tests/integration/test_append_only.py` |
| Le chaînage de hash détecte une altération | Test : `UPDATE` en superuser → `verify_audit_chain()` retourne `false` |
| `record_batch` de 100 000 exclusions en < 2 s | Test de performance |
| JSON Schema à jour | `make contracts-check` |

---

### Phase 2 — Ingestion et lac de données (P0)

**Objectif** : les données arrivent en Bronze, immuables, avec quarantaine et sans perte.

- [ ] **T2.1** `pipelines/load/lake.py` : `LakeWriter` (MinIO/S3 via `s3fs` + `pyarrow`). Écriture Parquet zstd, partitionnement `source=/ingest_date=`, manifeste JSON par lot (nombre de lignes, hash, contrat, `run_id`), idempotence par `content_hash`. → §2.5, §10.5
- [ ] **T2.2** `pipelines/extract/base.py` : `IncrementalApiExtractor` — le patron complet est fourni en §2.2a. Invariants : curseur avancé **après** écriture, quarantaine jamais perdue, `tenacity` avec jitter.
- [ ] **T2.3** `pipelines/extract/state.py` : `StateStore` sur `app.pipeline_state`, avec verrou `SELECT ... FOR UPDATE`.
- [ ] **T2.4** Extracteurs PMS : `mews.py`, `cloudbeds.py`, `opera.py`. En l'absence d'accès réel, implémenter contre un serveur simulé `respx` fidèle à la documentation publique, et isoler la couche transport pour un basculement trivial.
- [ ] **T2.5** Extracteurs externes : `rate_shop.py` (simulé), `events.py` (PredictHQ), `weather.py` (OpenWeatherMap).
- [ ] **T2.6** `pipelines/extract/files.py` : réutilise `engine/hotel_pricing_engine/ingestion/loaders.py`, **étendu à JSON/NDJSON et XML**. XML : `resolve_entities=False, no_network=True`, taille bornée (R8, sécurité XXE). → §2.2b
- [ ] **T2.7** Récepteur webhooks : `api/v1/routers/webhooks.py` — vérification HMAC, fenêtre anti-rejeu 300 s, déduplication Redis `SETNX` (TTL 24 h), publication RabbitMQ, réponse `202` en < 50 ms. → §2.2c
- [ ] **T2.8** Worker Celery de micro-batch : fenêtre 60 s ou 5 000 événements (éviter le *small files problem*). → §2.2c
- [ ] **T2.9** `pipelines/load/postgres_copy.py` : chargement par `COPY ... FROM STDIN (FORMAT binary)`, > 80 k lignes/s. → §2.5
- [ ] **T2.10** `pipelines/load/quarantine.py` : écriture en quarantaine + entrée d'audit + métrique Prometheus.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Extraction de 100 000 lignes simulées → Bronze, relancée deux fois → aucun doublon | `pytest tests/integration/test_idempotency.py` |
| Interruption au milieu de la pagination : le curseur n'a pas avancé au-delà du dernier lot écrit | Test avec exception injectée |
| Une ligne violant le contrat part en quarantaine, avec entrée d'audit, et n'est jamais perdue | Test d'intégration |
| Un XML avec bombe d'entités est rejeté sans consommer de mémoire | Test de sécurité |
| Webhook : p99 de la réponse < 50 ms sous 200 req/s | Test Locust |
| Webhook rejoué avec le même `event_id` → traité une seule fois | Test d'intégration |
| `COPY` de 1 M lignes en < 15 s | Test de performance |

---

### Phase 3 — Entrepôt, dbt et qualité (P0)

**Objectif** : le modèle en étoile, historisé, testé, avec une porte de qualité bloquante.

- [ ] **T3.1** `sql/warehouse/*.sql` : DDL complet des `dim_*` et `fct_*`, partitions, index, contraintes (dont `EXCLUDE USING gist` sur les SCD2). → §3.5, §4.3
- [ ] **T3.2** `dbt/dbt_project.yml`, `profiles.yml` (cibles `duckdb_dev`, `postgres_local`, `postgres_prod`), `packages.yml`.
- [ ] **T3.3** Macros : `safe_divide`, `month_sin`/`month_cos` (**définitions identiques au moteur**, R4/A9), `pi()` avec dispatch par adaptateur, `generate_room_night_key`. → §14.4
- [ ] **T3.4** Seeds : `channel_mapping.csv`, `room_category.csv`, `public_holidays.csv`, `currency_iso.csv`.
- [ ] **T3.5** `dim_date` : générée sur 2015–2035, avec `month_sin/cos` et `dow_sin/cos` pré-calculés. → §4.3
- [ ] **T3.6** Modèles staging : un par source (~12 modèles), `view`, renommage et typage uniquement, aucune jointure.
- [ ] **T3.7** Modèles intermediate : `int_bookings__deduplicated` (→ §2.3 pour le code), `int_room_types__conformed`, `int_competitor__daily_agg`, `int_events__hotel_daily`, `int_history__same_dow_last_year`.
- [ ] **T3.8** Snapshots SCD2 : `snap_hotel`, `snap_room_type`, `snap_rate_plan`, `snap_channel`, `snap_guest`, `snap_competitor`. Stratégie `check`, `invalidate_hard_deletes=True`. → §4.4
- [ ] **T3.9** Dimensions Gold depuis les snapshots, avec membres `-1` (Inconnu) et `-2` (Non applicable). → §4.2
- [ ] **T3.10** Faits Gold : `fct_reservation`, `fct_room_night`, `fct_inventory_daily` (écriture sur changement de `row_hash`), `fct_booking_curve` (**série complète, y compris les jours sans mouvement** — §3.2), `fct_competitor_rate`.
- [ ] **T3.11** `pipelines/quality/outliers.py` : médiane/MAD **par segment** (correction A1). Le code complet est en §2.3.
- [ ] **T3.12** `pipelines/quality/rules.py` + `gate.py` : les 6 règles pondérées, seuil bloquant 0,80, écriture dans `fct_data_quality_run`. → §6.5
- [ ] **T3.13** Tests dbt : `not_null`, `unique`, `relationships`, `accepted_values` sur tous les modèles de mart ; `dbt_expectations` pour les distributions ; tests singuliers dont **`revpar = adr × occupancy_rate`** et **`SUM(fct_room_night) = SUM(fct_reservation.amt_total)`**.
- [ ] **T3.14** Marts : `mart_revenue__daily` (→ §2.4 pour le code), `mart_pricing__segments`, `mart_ml_features` (→ §9.3, anti-fuite), `mart_quality__runs`.
- [ ] **T3.15** Vues matérialisées : `mv_kpi_daily_hotel`, `mv_pickup_14d`, `mv_comp_price_index`, `mv_segment_elasticity`, chacune avec index `UNIQUE` (prérequis de `REFRESH CONCURRENTLY`). → §3.5

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| `dbt build` vert sur DuckDB **et** PostgreSQL | CI multi-adaptateurs |
| 0 orphelin dans tous les tests `relationships` | `dbt test` |
| `revpar = adr × occupancy_rate` à 0,01 € près | Test singulier dbt |
| Deux versions SCD2 valides au même instant → insertion refusée par la base | Test d'intégration sur la contrainte `EXCLUDE` |
| Aucune feature de `mart_ml_features` ne dépend d'une date > `snapshot_date` | Test de fuite dédié (R4) |
| Détection d'atypiques : un prix de haute saison légitime n'est **pas** exclu | Test avec jeu saisonnier (A1) |
| Porte de qualité : score < 0,80 → exception, DAG arrêté | Test d'intégration |
| `mv_*` rafraîchies en `CONCURRENTLY` sans bloquer les lecteurs | Test d'intégration |
| Toute colonne de mart possède une `description` non vide | Test dbt personnalisé |

---

### Phase 4 — Intégration du moteur et corrections (P1)

**Objectif** : le moteur, corrigé, alimenté par l'entrepôt, produisant des recommandations versionnées et explicables.

- [ ] **T4.1** Corriger `engine/hotel_pricing_engine/ingestion/cleaning.py` : `record_batch` au lieu d'`iterrows` (A2), détection d'atypiques déléguée à `pipelines/quality/outliers.py` (A1).
- [ ] **T4.2** Corriger `models/forecast.py` : remplacer `pd.get_dummies` par un `OneHotEncoder(handle_unknown="ignore")` **persisté avec le modèle**, ou figer explicitement le schéma de colonnes (A9 — bug latent : les colonnes divergent entre entraînement et inférence si un type de chambre disparaît). Retirer l'import mort.
- [ ] **T4.3** Brancher `general_seasonal_pattern()` comme repli des segments non fiables (A7).
- [ ] **T4.4** Créer `engine/hotel_pricing_engine/pricing/optimizer.py` : `optimal_price_constrained()` — coût marginal (`+ c/2`), plafond de capacité, plancher/plafond, limite de variation journalière, cohérence de grille. Le code complet est en §9.4. Chaque contrainte activée doit être **tracée** dans la décision (A3, A4, A24).
- [ ] **T4.5** Compléter `stats/anova.py` : ajouter Kruskal–Wallis et Levene, signaler la violation d'hypothèses dans le rapport (A8).
- [ ] **T4.6** Remplacer `audit/log.py` (JSONL local) par une implémentation double : `audit.event_log` en base **et** Parquet dans le lac (A16). Conserver l'interface `AuditLog` pour ne rien casser.
- [ ] **T4.7** Externaliser `COLUMN_MAP` en configuration par établissement (`app.hotel_column_mapping`), avec les valeurs actuelles en défaut (A19).
- [ ] **T4.8** Passer les montants en `Decimal` aux frontières entrée/sortie du moteur ; garder `float` en interne pour scikit-learn (A23).
- [ ] **T4.9** `app/services/pricing.py` : orchestration — lire `mart_ml_features` → appeler le moteur → écrire `fct_price_recommendation` (append-only) + `dim_model_version` + artefact `.joblib` dans MinIO + carte de modèle Markdown.
- [ ] **T4.10** Porte de promotion de modèle : les 3 conditions cumulatives de §9.6, **sans promotion automatique**. Utiliser `pickup_baseline_mae()` (déjà présent dans `forecast.py`) comme référence secteur.
- [ ] **T4.11** `app/services/explain.py` : reconstituer l'explication complète d'une recommandation (courbe, points sources, importances, ANOVA, contraintes appliquées, `model_run_id`) — c'est ce qui rend l'objectif O5 vérifiable.
- [ ] **T4.12** Suite de tests du moteur, couverture ≥ 95 % (A22), dont les tests de propriétés de §14.2.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Couverture `engine/` ≥ 95 % | `pytest --cov=engine --cov-fail-under=95` |
| Le pipeline reproduit les résultats du TFM sur les données de démo (MAE test ≈ 3,17 ± 0,10 ; 48 segments) | Test de non-régression |
| `p*_marge == p*_revenu + c/2` | Test analytique |
| Le prix retenu n'implique jamais de vendre plus que la capacité | Test de propriétés Hypothesis |
| Un type de chambre absent à l'inférence ne provoque ni erreur ni décalage de colonnes | Test de régression A9 |
| `record_batch` de 300 000 exclusions : > 100× plus rapide que la boucle | Banc de performance |
| Toute recommandation permet de remonter aux lignes Bronze sources | Test E2E de traçabilité |
| Aucune promotion automatique : la porte bloque et alerte | Test d'intégration |

---

### Phase 5 — API (P1)

**Objectif** : la surface de service, sécurisée, rapide, documentée.

- [ ] **T5.1** `api/main.py` : application, middlewares dans le bon ordre (request_id → CORS → GZip → métriques → erreurs), `lifespan` pour les pools.
- [ ] **T5.2** `api/middleware/` : `request_id.py`, `errors.py` (RFC 9457, → §5.5), `metrics.py`, `tracing.py`.
- [ ] **T5.3** `app/core/security.py` : JWT RS256 (accès 15 min, rafraîchissement 30 j **à rotation unique** avec détection de rejeu), argon2id, liste de refus Redis. → §5.3
- [ ] **T5.4** `api/deps/` : `get_session`, `get_current_user`, `require_scopes`, `get_tenant_hotels`, `get_cache`.
- [ ] **T5.5** **RLS** : `SET LOCAL app.hotel_keys` au début de chaque transaction, politiques PostgreSQL sur toutes les tables `gold.*` contenant `hotel_key`. → §5.3, §11.2
- [ ] **T5.6** Routeurs : `auth`, `hotels`, `kpi`, `booking_curve`, `recommendations`, `competitors`, `analyze`, `pipelines`, `tasks`, `quality`, `models`, `audit`, `gdpr`, `webhooks`. → §5.2 pour la liste exhaustive
- [ ] **T5.7** Pagination par curseur (`CursorPage`), tri sur liste blanche, filtres validés. `OFFSET` interdit au-delà de 10 000 lignes. → §5.4
- [ ] **T5.8** Cache Redis avec `stale-while-revalidate` et verrou `SETNX` anti-*stampede*. Clé incluant `model_run_id`. → §10.4
- [ ] **T5.9** Rate limiting : `slowapi` en applicatif + `limit_req` Nginx. 5 req/min sur `/auth`, 100 req/min par défaut, quota par locataire.
- [ ] **T5.10** Corriger l'API du moteur existant : CORS en liste blanche (A11), authentification sur `/analyze` (A12), messages d'erreur génériques (A13), limite de taille d'upload (A14), traitement asynchrone `202 + task_id` (A15).
- [ ] **T5.11** Endpoints RGPD : `/gdpr/export/{guest_pseudo_id}` et `/gdpr/erase/{guest_pseudo_id}` (crypto-effacement), réservés au DPO, à double validation, intégralement tracés. → §11.7
- [ ] **T5.12** OpenAPI enrichi : descriptions, exemples, codes d'erreur documentés. Générer le client TypeScript pour le frontend.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| `GET /kpi` p95 < 200 ms sur 400 nuits | Test Locust |
| `GET /recommendations` p95 < 350 ms | Test Locust |
| Un locataire ne peut jamais lire les données d'un autre, même avec un identifiant valide deviné | Test d'isolation (→ §14.2) |
| `403` et `404` ont un corps identique | Test |
| Un jeton de rafraîchissement rejoué invalide toute la famille | Test |
| Toutes les erreurs sont en `application/problem+json` | Test paramétré sur tous les codes |
| Aucune trace d'exécution ni message d'exception source exposé | Test |
| `/analyze` sans jeton → `401` | Test |
| Fichier > 100 Mo → `413` | Test |
| Le crypto-effacement supprime la clé, conserve les faits, et est tracé | Test d'intégration |
| Le cache est invalidé automatiquement à la publication d'un nouveau modèle | Test |

---

### Phase 6 — Orchestration (P1)

**Objectif** : la plateforme tourne seule, alerte quand elle échoue, et refuse de publier des données fausses.

- [ ] **T6.1** `dags/common/` : `callbacks.py` (alerte Slack + PagerDuty), `sla.py`, `defaults.py`, `sensors.py`.
- [ ] **T6.2** Les 15 DAGs de §6.3. L'anatomie de référence est en §6.4 — reprends notamment `assert_freshness`, qui détecte l'ingestion silencieusement vide.
- [ ] **T6.3** Tâches mappées dynamiquement par source puis par établissement, `max_active_tis_per_dag` pour ne pas saturer les API tierces.
- [ ] **T6.4** Dépendances inter-DAGs par `Dataset` Airflow 2.9 (préférable aux `ExternalTaskSensor`).
- [ ] **T6.5** SLA et `sla_miss_callback` sur tous les DAGs du chemin critique.
- [ ] **T6.6** `dags/maintenance/partition_maintenance_monthly.py` : `pg_partman` crée les partitions à venir, **détache** les anciennes et les exporte en Parquet — jamais de `DROP`. → §3.5
- [ ] **T6.7** `dags/maintenance/backup_verify_weekly.py` : restauration **réelle** sur instance jetable, contrôles de cohérence, vérification de la chaîne d'audit, destruction. Échec = alerte critique. → §11.8
- [ ] **T6.8** `dags/reporting/reporting_daily.py` : PDF/XLSX par établissement, envoi aux destinataires.
- [ ] **T6.9** Backfill : script `scripts/backfill.py` avec bornes de dates, parallélisme contrôlé, reprise sur incident.
- [ ] **T6.10** Tests de DAGs : import, absence de cycle, propriétaire et SLA renseignés, callbacks branchés.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Chemin critique 02:00 → 06:00 complet en < 90 min sur données de démo | Exécution mesurée |
| Une source en échec ne bloque pas les autres | Test avec échec injecté |
| Porte de qualité en échec → DAG arrêté, données de la veille toujours servies | Test d'intégration |
| Ingestion à 0 ligne → `AirflowFailException` et alerte | Test |
| Backfill de 90 jours idempotent : relancé deux fois, même résultat | Test |
| `backup_verify_weekly` restaure réellement et échoue si la sauvegarde est corrompue | Test avec sauvegarde volontairement corrompue |
| Tous les DAGs ont propriétaire, SLA, tags et `doc_md` | Test automatisé |

---

### Phase 7 — Analytics (P2)

**Objectif** : les KPI, cohortes, segments et anomalies, calculés une seule fois et correctement.

- [ ] **T7.1** `analytics/kpi/` : ADR, occupation, RevPAR, TRevPAR, pickup, lead time, LOS, taux d'annulation, MPI/ARI/RGI. Respecter l'additivité de §3.3. → §7.2
- [ ] **T7.2** `analytics/descriptive/` : statistiques robustes (médiane, IQR, MAD, Spearman) en complément des classiques. → §7.3
- [ ] **T7.3** `analytics/timeseries/` : STL (period=7, `robust=True`), Theil–Sen, ACF/PACF, ruptures PELT, **comparaison annuelle à `days_before_stay` égal**. → §7.4
- [ ] **T7.4** `analytics/cohorts/` : trois axes (mois de réservation, canal d'acquisition, segment de prix initial). → §7.5
- [ ] **T7.5** `analytics/segmentation/` : segments du moteur + KMeans client avec choix de *k* par silhouette et nommage métier obligatoire. → §7.6
- [ ] **T7.6** `analytics/funnel/` : funnel direct complet, documentation explicite de la limite OTA. → §7.7
- [ ] **T7.7** `analytics/rfm/` : quintiles **par établissement**, fenêtre de récence 24 mois, 7 segments nommés. → §7.8
- [ ] **T7.8** `analytics/abc/` : ABC + Pareto sur types de chambre, canaux, segments de séjour. → §7.9
- [ ] **T7.9** `analytics/anomaly/` : les trois niveaux (règles dures, résidus STL robustes, IsolationForest). Une anomalie est **signalée, jamais exclue automatiquement**. → §7.10
- [ ] **T7.10** Matérialiser les résultats dans `mart_*` via dbt ou Airflow ; l'API ne recalcule jamais à la volée.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| `RGI = MPI × ARI / 100` à 0,1 près | Test unitaire |
| `AVG(adr)` ≠ `SUM(revenue)/SUM(nights)` sur un jeu déséquilibré : seule la seconde est implémentée | Test dédié |
| RFM : quintiles calculés par établissement, pas globalement | Test avec deux établissements de profils opposés |
| `qcut` ne lève pas d'exception quand > 20 % des valeurs sont identiques | Test avec 80 % de `frequency = 1` |
| Anomalies : aucune exclusion automatique | Test |
| Comparaison annuelle alignée sur `days_before_stay` et non sur la date calendaire | Test |
| Tous les modules `analytics/` sont des fonctions pures testables sans base | Revue + tests sans fixture DB |

---

### Phase 8 — Dashboards et frontend (P2)

**Objectif** : rendre la valeur visible et actionnable.

- [ ] **T8.1** Superset : datasets sur `mart_*`, **mesures calculées** pour ADR/occupation/RevPAR (jamais des colonnes agrégeables), RLS par locataire, exports YAML versionnés dans `dashboards/superset/`.
- [ ] **T8.2** Dashboard **D1 — Pilotage exécutif** : 5 KPI cards, courbes réalisé/N−1/budget, barres empilées par canal, carte, classement. → §8.2
- [ ] **T8.3** Dashboard **D2 — Opérationnel revenue manager** : heatmap 400 nuits × types, courbe de demande avec parabole et bandes, courbe de réservation vs N−1, pickup, compset, marqueurs d'événements, badges de fiabilité, bouton accepter/ajuster. **C'est l'écran le plus important de la plateforme.** → §8.2
- [ ] **T8.4** Dashboard **D3 — Qualité et santé du pipeline**.
- [ ] **T8.5** Dashboard **D4 — Performance des modèles**, dont MAE vs référence pickup et taux d'override.
- [ ] **T8.6** Power BI : template `.pbit` sans données, connecté à `mart_*` via `bi_reader`.
- [ ] **T8.7** Looker Studio : vues `public_*` agrégées, sans PII.
- [ ] **T8.8** Frontend Next.js : App Router, client API généré depuis OpenAPI, **Zod** validant chaque réponse, **Axios** avec intercepteurs (jeton, retry, `request_id`), TanStack Query (`staleTime` 60 s), Recharts, shadcn/ui, thème sombre/clair, accessibilité AA.
- [ ] **T8.9** Écran de révision tarifaire : drill-down complet heatmap → jour → type → courbe → **points de données sources**. Motif obligatoire à la saisie d'un override.
- [ ] **T8.10** Tests frontend : Vitest sur la logique, Playwright sur les parcours critiques.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Aucun KPI recalculé dans un outil BI | Revue des définitions de datasets |
| Chargement de D2 < 1,5 s sur 400 nuits × 8 types | Web vitals |
| Drill-down complet jusqu'aux lignes Bronze | Test E2E |
| Un override sans motif est refusé | Test |
| `curve_is_reliable = false` affiche une bande, jamais un prix ponctuel | Test |
| Superset RLS : un utilisateur ne voit que ses établissements | Test |
| Playwright : parcours « consulter → ajuster → vérifier l'audit » vert | CI |
| Accessibilité AA sur D1 et D2 | axe-core |

---

### Phase 9 — Durcissement, production, DR (P3)

**Objectif** : passer de « ça marche » à « ça tient ».

- [ ] **T9.1** Vault (ou secret manager cloud) + External Secrets Operator. Aucun secret en variable d'environnement en production. → §11.4
- [ ] **T9.2** Rotation automatisée : base 90 j, clés API 180 j, clés JWT 90 j avec chevauchement.
- [ ] **T9.3** Chiffrement : `pgcrypto` sur les colonnes PII résiduelles, SSE-S3 MinIO, TLS 1.3 partout, `sslmode=verify-full`.
- [ ] **T9.4** Nginx : TLS, HSTS, CSP, `X-Content-Type-Options`, rate limiting, limite de taille de corps.
- [ ] **T9.5** Kubernetes : Helm chart ou Kustomize, HPA sur l'API et les workers, `PodDisruptionBudget`, sondes `liveness`/`readiness`/`startup`, `NetworkPolicy` par défaut deny, `SecurityContext` non-root et `readOnlyRootFilesystem`.
- [ ] **T9.6** pgBackRest : complet hebdomadaire, incrémental quotidien, WAL continu, chiffré. RPO 5 min / RTO 1 h. → §11.8
- [ ] **T9.7** Runbooks : perte du primaire, corruption logique, perte de région, rançongiciel, violation de données, break-glass, effacement RGPD.
- [ ] **T9.8** Monitoring complet : règles Prometheus (dont `SilentDataLoss` et `AuditChainBroken`), 6 dashboards Grafana, routage Alertmanager. → §12.6
- [ ] **T9.9** Test de charge : 200 utilisateurs simultanés, p95 < 400 ms, aucune fuite de connexion.
- [ ] **T9.10** Exercice de reprise réel : restauration complète chronométrée, écart au RTO documenté.
- [ ] **T9.11** Conformité : registre des traitements, AIPD, liste des sous-traitants, procédure de notification sous 72 h.
- [ ] **T9.12** SBOM (CycloneDX) généré en CI, `pip-audit`/`npm audit`/`trivy` bloquants sur HIGH et CRITICAL.

**Critères d'acceptation**

| Critère | Vérification |
|---|---|
| Aucun secret dans une variable d'environnement de production | Audit de manifests |
| `trivy` : 0 CVE HIGH/CRITICAL sur toutes les images | CI |
| Restauration complète en < 1 h, chronométrée | Exercice documenté |
| 200 utilisateurs simultanés, p95 < 400 ms, 0 erreur 5xx | Rapport Locust |
| Toutes les alertes de §12.6 sont définies et testées | `promtool check rules` + déclenchement simulé |
| `NetworkPolicy` : un pod ne peut joindre que ses dépendances déclarées | Test |
| Registre des traitements et AIPD complets et datés | Revue DPO |

---

## 8. Interfaces entre modules

Les signatures ci-dessous sont **contractuelles** : un module amont peut être réécrit à condition de les respecter.

```python
# ─── pipelines/extract ────────────────────────────────────────────────
class IncrementalApiExtractor(ABC):
    contract: type[ContractBase]
    source_name: str
    async def fetch_page(self, cursor: str | None) -> tuple[list[dict], str | None]: ...
    async def run(self, run_id: str) -> ExtractStats: ...

@dataclass(frozen=True)
class ExtractStats:
    source: str; run_id: str
    n_valid: int = 0; n_quarantined: int = 0
    cursor_before: str | None = None; cursor_after: str | None = None
    duration_s: float = 0.0

# ─── pipelines/load ──────────────────────────────────────────────────
class LakeWriter(Protocol):
    def write_bronze(self, *, source: str, contract_version: str, rows: list[dict],
                     run_id: str, idempotency_key: str) -> BronzeWriteResult: ...
    def write_quarantine(self, source: str, rows: list[dict], run_id: str) -> None: ...
    def read_parquet(self, path: str, columns: list[str] | None = None) -> pl.DataFrame: ...

# ─── pipelines/quality ───────────────────────────────────────────────
class QualityRule(Protocol):
    name: str; weight: float; blocking: bool
    def evaluate(self, ctx: QualityContext) -> RuleResult: ...

@dataclass(frozen=True)
class QualityGateResult:
    score: float; passed: bool
    results: list[RuleResult]; blocking_failures: list[str]

# ─── engine (bibliothèque pure — AUCUN I/O) ──────────────────────────
def clean_bookings(df: pd.DataFrame, *, price_col: str, sold_col: str, date_col: str,
                   capacity: int | None = None, audit: AuditLog | None = None) -> pd.DataFrame: ...
def add_segment_columns(df: pd.DataFrame, date_col: str, room_type_col: str) -> pd.DataFrame: ...
def fit_all_segments(df: pd.DataFrame, price_col: str, sold_col: str) -> dict[str, DemandCurve]: ...
def build_features(df: pd.DataFrame, date_col: str, room_type_col: str, otb_col: str) -> pd.DataFrame: ...
def train_gradient_boosting(X: pd.DataFrame, y: pd.Series, *,
                            temporal_order: pd.Series | None = None, **hp) -> TrainResult: ...
def rank_factors(df: pd.DataFrame, factor_cols: list[str], target_col: str) -> pd.DataFrame: ...
def optimal_price_constrained(curve: DemandCurve, n_rooms_available: int,
                              marginal_cost: float = 0.0, price_floor: float | None = None,
                              price_ceiling: float | None = None,
                              prev_day_price: float | None = None,
                              max_daily_change_pct: float = 0.15) -> PriceDecision: ...

# ─── app/services ────────────────────────────────────────────────────
class PricingService:
    async def recompute(self, hotel_key: int, horizon_days: int = 400) -> ModelRunResult: ...
    async def get_recommendations(self, hotel_key: int, stay_from: date, stay_to: date,
                                  model_run_id: str | None = None) -> list[Recommendation]: ...
    async def explain(self, recommendation_key: int) -> Explanation: ...
    async def apply_override(self, recommendation_key: int, user_key: int,
                             price: Decimal, reason_code: str, comment: str) -> Override: ...

class AuditSink(Protocol):
    def record(self, *, action: str, reason: str, row_ref: str,
               extra: dict | None = None) -> None: ...
    def record_batch(self, *, action: str, frame: pd.DataFrame | pl.DataFrame,
                     run_id: str) -> int: ...
```

**Contrats du graphe de dépendances** (`.importlinter`) :

```ini
[importlinter]
root_packages = app api pipelines analytics engine

[importlinter:contract:engine-purity]
name = Le moteur reste une bibliothèque pure
type = forbidden
source_modules = engine
forbidden_modules = app api pipelines sqlalchemy fastapi boto3 redis celery

[importlinter:contract:api-no-pipelines]
name = L'API ne déclenche jamais un pipeline en direct
type = forbidden
source_modules = api
forbidden_modules = pipelines dags

[importlinter:contract:layers]
name = Couches respectées
type = layers
layers =
    api
    app
    analytics
    pipelines
    engine
```

---

## 9. Schémas de données

Le modèle complet (ERD, colonnes, types, contraintes, cardinalités) est en **§3.3 et §4 de `ARCHITECTURE.md`**. Résumé pour référence rapide :

**Dimensions** : `dim_date` (conformée, avec `month_sin/cos` pré-calculés), `dim_hotel` (SCD2), `dim_room_type` (SCD2+SCD3, porte `marginal_cost_eur`), `dim_rate_plan` (SCD2), `dim_channel` (SCD1 + SCD2 sur la commission), `dim_guest` (SCD2, pseudonymisée, `is_crypto_erased`), `dim_competitor`, `dim_event`, `dim_model_version`, `dim_room_category`, `dim_city`, `dim_country`.

**Faits** : `fct_reservation` (transactionnel), `fct_room_night` (atomique), `fct_inventory_daily` (snapshot), `fct_booking_curve` (snapshot — **le volume dominant**), `fct_competitor_rate` (snapshot), `fct_price_recommendation` (**append-only**), `fct_pricing_override`, `fct_data_quality_run`, `fct_suspected_duplicate`.

**Ponts** : `bridge_hotel_competitor`, `bridge_hotel_event`.

Trois points à ne pas rater :

1. **Additivité** (→ §3.3). `n_rooms_available` et `n_rooms_on_the_books` sont semi-additives : sommables entre types de chambre, **jamais** dans le temps. ADR, occupation et RevPAR ne sont pas additifs : toujours `SUM(numérateur)/SUM(dénominateur)`.
2. **Partitionnement** (→ §3.5). `fct_room_night` par `stay_date` mensuel ; `fct_booking_curve` par `snapshot_date` mensuel × hash(`hotel_key`) sur 8. Rétention par **détachement + export Parquet**, jamais `DROP`.
3. **Répartition du stockage** (→ §3.6). PostgreSQL garde 90 jours des faits de snapshot ; le lac garde l'intégralité. Les seuils de migration vers un warehouse colonnaire sont chiffrés.

---

## 10. Endpoints API

La table exhaustive est en **§5.2 de `ARCHITECTURE.md`** (23 endpoints). Points d'implémentation :

| Sujet | Règle |
|---|---|
| Pagination | Curseur par défaut ; `OFFSET` refusé au-delà de 10 000 lignes (`422`) |
| Filtres | Fenêtre de séjour bornée à 400 jours ; paramètres répétés, pas de CSV |
| Tri | Liste blanche `SORTABLE_FIELDS`, jamais d'interpolation de nom de colonne |
| Erreurs | RFC 9457 `application/problem+json` ; `403` et `404` avec corps identique |
| Idempotence | `Idempotency-Key` obligatoire sur `POST`/`PATCH` ; rejeu avec corps différent → `409` |
| Cache | `Cache-Control: private, max-age=60` sur les KPI ; clé Redis incluant `model_run_id` |
| Asynchrone | Toute opération > 2 s → `202 Accepted` + `task_id` + `Location: /api/v1/tasks/{id}` |
| Timeout | `statement_timeout = 30s` pour l'API, `504` avec suggestion de réduire la fenêtre |
| Traçage | `X-Request-ID` accepté ou généré, propagé dans logs et traces, renvoyé dans la réponse |

---

## 11. Workflows ETL / ELT

Le cycle quotidien détaillé (diagramme de séquence, budgets et seuils d'alerte par étape) est en **§1.5 de `ARCHITECTURE.md`**. Ordre canonique du nettoyage en **§2.3** — il n'est pas arbitraire :

```
1 typage → 2 standardisation → 3 déduplication → 4 validation structurelle
→ 5 validation métier → 6 valeurs manquantes → 7 atypiques (par segment, robuste)
→ 8 marquage is_excluded + audit
```

**Ordre de chargement imposé** : `dim_date` → autres `dim_*` → `fct_*` → `mart_*` → vues matérialisées → invalidation du cache.

**Stratégies de valeurs manquantes** : une décision par colonne (table complète en §2.3). Jamais de stratégie globale. Toute colonne imputée est accompagnée d'un booléen `<col>_was_imputed`.

---

## 12. Dashboards à construire

Les quatre dashboards, bloc par bloc, sont spécifiés en **§8.2 de `ARCHITECTURE.md`** : D1 pilotage exécutif, D2 opérationnel revenue manager (le plus important), D3 qualité et santé du pipeline, D4 performance des modèles.

Règle sans exception : **aucun outil BI ne contient de logique métier**. Un KPI se définit une fois, dans dbt.

---

## 13. Tests à écrire

Pyramide et outillage en **§14.2 de `ARCHITECTURE.md`**. Tests obligatoires, dans l'ordre de valeur :

| # | Test | Niveau | Pourquoi il est indispensable |
|---|---|---|---|
| 1 | Isolation de locataire (RLS + applicatif) | Intégration | La fuite inter-locataires est le risque commercial le plus grave |
| 2 | Absence de fuite de données dans `mart_ml_features` | Intégration | Une fuite produit un MAE excellent en test et catastrophique en production |
| 3 | Append-only garanti par privilège | Intégration | Vérifie la règle R1 au niveau de la base, pas du code |
| 4 | Chaîne d'audit détecte une altération | Intégration | Sans cela, le journal d'audit n'a aucune valeur probante |
| 5 | Prix optimal ≤ capacité (propriétés) | Unitaire | Une violation produit des surventes |
| 6 | `p*_marge = p*_revenu + c/2` | Unitaire | Vérifie la dérivation analytique de §9.4a |
| 7 | Idempotence de l'ingestion | Intégration | Un doublon fausse tous les KPI |
| 8 | Colonnes d'inférence stables si un type de chambre disparaît | Unitaire | Régression du bug latent A9 |
| 9 | `revpar = adr × occupancy_rate` | dbt | Attrape la quasi-totalité des erreurs de jointure d'inventaire |
| 10 | Non-régression du moteur sur les données de démo | Unitaire | Garantit qu'on ne casse pas le résultat validé du TFM |
| 11 | Atypiques : un prix légitime de haute saison n'est pas exclu | Unitaire | Régression de A1 |
| 12 | Porte de qualité bloque sous 0,80 | Intégration | C'est la seule protection contre la publication de données fausses |
| 13 | Ingestion à 0 ligne → échec explicite | DAG | Mode de défaillance le plus long à détecter |
| 14 | `record_batch` > 100× plus rapide que la boucle | Performance | Régression de A2 |
| 15 | Restauration de sauvegarde réellement fonctionnelle | Intégration | Une sauvegarde non testée est une hypothèse |
| 16 | Parcours E2E : fichier → Bronze → Gold → recommandation → API → écran | E2E | Preuve que les couches s'assemblent |
| 17 | Traçabilité : d'une recommandation aux lignes Bronze | E2E | Vérifie l'objectif O5 |
| 18 | Charge 200 utilisateurs simultanés | Performance | Valide les SLO |

Seuils de couverture : **85 % global**, **95 % sur `engine/`**, **100 % sur `app/core/security.py`**.

---

## 14. Règles de sécurité

Détail complet en **§11 de `ARCHITECTURE.md`**. Checklist opérationnelle :

- [ ] JWT RS256, accès 15 min, rafraîchissement 30 j à rotation unique avec détection de rejeu
- [ ] argon2id (`m=64 Mio, t=3, p=4`) pour les mots de passe
- [ ] OAuth2 Authorization Code + PKCE pour le web, Client Credentials pour les machines
- [ ] Jeton d'accès en mémoire côté client ; rafraîchissement en cookie `HttpOnly; Secure; SameSite=Strict`
- [ ] RBAC 5 rôles, 8 permissions, moindre privilège
- [ ] **RLS PostgreSQL** en défense en profondeur du filtrage applicatif
- [ ] `REVOKE UPDATE, DELETE` sur `fct_price_recommendation` et `audit.event_log`
- [ ] Journal d'audit chaîné par hash, vérifié chaque semaine
- [ ] Requêtes paramétrées uniquement ; tri sur liste blanche
- [ ] XML : `resolve_entities=False`, `no_network=True`, taille bornée
- [ ] Upload : limite 100 Mo, extension et type MIME contrôlés, traitement serveur uniquement (R8)
- [ ] Rate limiting Nginx + applicatif ; quota par locataire
- [ ] TLS 1.3, HSTS, CSP, `sslmode=verify-full`
- [ ] Secrets dans Vault, montés en `tmpfs`, jamais en variable d'environnement en production
- [ ] `gitleaks` en pre-commit **et** en CI
- [ ] Dépendances épinglées avec hash ; `pip-audit`, `npm audit`, `trivy` bloquants
- [ ] PII pseudonymisées à l'ingestion (HMAC-SHA256 + sel par locataire) ; jamais de clair dans le lac
- [ ] Crypto-effacement RGPD art. 17 : clé détruite, faits conservés, effacement tracé
- [ ] `403` et `404` avec corps identique
- [ ] Aucun message d'exception source renvoyé au client

---

## 15. Optimisations de performance

Détail en **§10 de `ARCHITECTURE.md`**. Les huit gains les plus rentables, par ordre de rapport valeur/effort :

| # | Optimisation | Gain typique | Effort |
|---|---|---|---|
| 1 | Pousser l'agrégation dans SQL au lieu de rapatrier en Python | 50–100× | Faible |
| 2 | Vues matérialisées pour les agrégats de dashboard | 50–150× | Faible |
| 3 | `COPY` binaire au lieu d'`INSERT` par lots | 50–100× | Faible |
| 4 | Élagage de partitions (filtrer sur la clé de partition) | 10–50× | Faible |
| 5 | Éliminer `iterrows` / `apply(axis=1)` (correction A2) | 100–1 000× | Faible |
| 6 | Cache Redis avec clé incluant `model_run_id` | 10–50× sur les lectures répétées | Moyen |
| 7 | Index couvrants + partiels | 3–8× | Moyen |
| 8 | Polars/DuckDB au lieu de Pandas hors moteur | 5–30× | Moyen |

Anti-patrons interdits : `iterrows`, `apply(axis=1)`, `pd.concat` en boucle, `SELECT *`, `OFFSET` profond, `COUNT(*)` exact quand une estimation suffit, `float` pour des montants, `object` dtype pour du texte, `INSERT` ligne à ligne, `CREATE INDEX` sans `CONCURRENTLY` en production.

---

## 16. Bonnes pratiques de code

| Règle | Détail |
|---|---|
| Typage complet | `mypy --strict` sans `# type: ignore` non justifié par un commentaire |
| Fonctions courtes | ≤ 50 lignes, ≤ 5 paramètres positionnels, complexité ≤ 10 |
| Immuabilité par défaut | `@dataclass(frozen=True)`, `ConfigDict(frozen=True)` |
| Injection de dépendances | Aucun singleton global ; les I/O sont injectées (c'est ce qui rend les tests rapides) |
| Fonctions pures dans `analytics/` et `engine/` | `DataFrame → DataFrame`, aucun effet de bord |
| Exceptions métier explicites | Jamais de `except Exception: pass` |
| Pas de nombre magique | Constante nommée avec commentaire de justification |
| Commentaires = pourquoi | Le *quoi* se lit dans le code ; le *pourquoi* se perd |
| Docstrings Google | Sur tout élément public, avec `Args`, `Returns`, `Raises` |
| Aucun `print` | `structlog` uniquement |
| `pathlib` | Jamais `os.path` |
| Dates *aware* | Jamais `datetime.now()` nu |
| `Decimal` pour l'argent | Aux frontières et en base |
| Requêtes paramétrées | Jamais de f-string SQL |
| Une PR = une tâche | Revue possible en moins de 30 minutes |

---

## 17. Règles de documentation

| Règle | Détail |
|---|---|
| La documentation vit avec le code | Même dépôt, même PR |
| Un ADR par décision structurante | `docs/adr/NNNN-titre.md`, format en §15.3 de `ARCHITECTURE.md`. Jamais modifié : on le remplace par un ADR *supersedes* |
| Toute colonne de mart est décrite | Test dbt bloquant si `description` vide |
| Diagrammes en Mermaid dans Markdown | Versionnable et *diffable*, jamais une image opaque |
| Runbooks issus d'incidents réels | Après chaque incident, un runbook ou une mise à jour |
| Guides testés en CI | `make docs-test` exécute les commandes des guides |
| Limites connues documentées | Exemple de référence : §9.5 sur l'endogénéité de l'élasticité |
| Carte de modèle à chaque promotion | Usage prévu, limites, populations où le modèle est moins fiable |

Documents à produire au fil des phases : `README.md` (P0), guides installation/déploiement/développeur (P0–P1), `data-analyst.md` et `data-engineer.md` (P2), maintenance/sécurité/scalabilité (P3), runbooks (P3), registre des traitements et AIPD (P3).

---

## 18. Commandes

### 18.1 Docker

```bash
# Démarrage complet (dev)
docker compose -f docker/docker-compose.yml --env-file .env up -d
docker compose -f docker/docker-compose.yml ps                 # tous doivent être healthy
docker compose -f docker/docker-compose.yml logs -f api worker
docker compose -f docker/docker-compose.yml down                # arrêt (volumes conservés)
docker compose -f docker/docker-compose.yml down -v             # arrêt + purge des volumes

# Images
docker build -f docker/api.Dockerfile       -t dataplatform/api:local .
docker build -f docker/worker.Dockerfile    -t dataplatform/worker:local .
docker build -f docker/airflow.Dockerfile   -t dataplatform/airflow:local .
docker compose -f docker/docker-compose.yml config              # valider la composition
trivy image --severity HIGH,CRITICAL --exit-code 1 dataplatform/api:local
```

### 18.2 Démarrage

```bash
make bootstrap        # installe les dépendances, pre-commit, crée .env depuis .env.example
make up               # démarre tous les services
make seed             # génère les données de démo et charge le référentiel
make api              # uvicorn api.main:app --reload --port 8000
make worker           # celery -A app.worker worker -Q default,heavy -l INFO
make beat             # celery -A app.worker beat -l INFO
make airflow          # webserver + scheduler
make superset         # http://localhost:8088
make frontend         # cd frontend && npm run dev
make ps               # état des services
make logs SERVICE=api
make down
```

### 18.3 Migrations

```bash
make migrate                                   # alembic upgrade head
make migrate-down                              # alembic downgrade -1
alembic revision --autogenerate -m "ajout fct_booking_curve"
alembic upgrade head --sql > /tmp/migration.sql # dry-run : inspecter avant d'appliquer
alembic history --verbose
alembic current
make warehouse-ddl                             # applique sql/warehouse/*.sql (idempotent)
make partitions                                # crée les partitions à venir via pg_partman
```

### 18.4 dbt

```bash
make dbt-deps                                  # dbt deps
make dbt-seed                                  # dbt seed
make dbt-build                                 # dbt build --target duckdb_dev
make dbt-build-pg                              # dbt build --target postgres_local
make dbt-test                                  # dbt test
make dbt-docs                                  # dbt docs generate && dbt docs serve
dbt build --select state:modified+ --defer --state ./target-prod   # build incrémental en CI
dbt snapshot                                    # SCD2
dbt run-operation verify_audit_chain            # vérification de la chaîne d'audit
```

### 18.5 Tests

```bash
make test                # toute la suite
make test-unit           # pytest -m unit -n auto           (< 30 s)
make test-integration    # pytest -m integration            (< 5 min, testcontainers)
make test-e2e            # pytest -m e2e
make test-dags           # pytest tests/dags
make test-cov            # pytest --cov --cov-report=html --cov-fail-under=85
make test-engine         # pytest tests/unit/engine --cov=engine --cov-fail-under=95
make test-load           # locust -f tests/load/locustfile.py --headless -u 200 -r 20 -t 5m
make test-frontend       # cd frontend && npm run test && npx playwright test
pytest tests/unit/test_pricing_invariants.py -v --hypothesis-show-statistics
pytest -k "tenant_isolation or leakage or append_only" -v      # les tests critiques
```

### 18.6 Qualité et sécurité

```bash
make lint             # ruff check . && ruff format --check . && mypy . && sqlfluff lint
make format           # ruff format . && ruff check --fix . && sqlfluff fix
make typecheck        # mypy --strict .
make arch             # lint-imports (contrats du graphe de dépendances)
make security         # bandit -r app api pipelines && pip-audit && gitleaks detect
make sbom             # cyclonedx-py -o sbom.json
make contracts-check   # régénère les JSON Schema et échoue si diff
make sql-lint         # sqlfluff lint sql/ dbt/models/
```

### 18.7 Opérations et données

```bash
make backfill FROM=2026-01-01 TO=2026-03-31 SOURCE=mews
make quality-report DATE=2026-07-30
make recompute-prices HOTEL=H1 HORIZON=400
make model-promote RUN_ID=run_2026-07-30T04:00Z    # exige une confirmation interactive
make backup                                         # pgBackRest --type=full
make restore-verify                                 # restauration réelle sur instance jetable
make gdpr-export GUEST=pseudo_abc123
make gdpr-erase  GUEST=pseudo_abc123                # double validation requise
make audit-verify                                   # vérifie la chaîne de hash complète
```

### 18.8 Déploiement

```bash
# Staging (automatique sur main)
kubectl apply -k kubernetes/overlays/staging
kubectl -n dataplatform-staging rollout status deploy/api --timeout=300s

# Production (validation manuelle)
helm upgrade --install dataplatform kubernetes/helm/dataplatform \
  -f kubernetes/helm/values.production.yaml \
  --namespace dataplatform-prod --atomic --timeout 10m
kubectl -n dataplatform-prod rollout status deploy/api --timeout=600s
make smoke-test ENV=production
kubectl -n dataplatform-prod rollout undo deploy/api      # rollback
helm history dataplatform -n dataplatform-prod
helm rollback dataplatform <REVISION> -n dataplatform-prod
```

---

## 19. Définition de terminé

Une tâche n'est terminée que si **tous** les points suivants sont vrais :

- [ ] Le code est écrit, typé (`mypy --strict`), formaté et lint-clean
- [ ] Les tests correspondants existent et passent, seuils de couverture respectés
- [ ] Les critères d'acceptation de la phase concernée sont vérifiés par une commande
- [ ] La documentation touchée est à jour (docstrings, guide, ADR si décision structurante)
- [ ] Aucune régression : la suite complète est verte
- [ ] Aucun secret, aucune CVE HIGH/CRITICAL introduite
- [ ] Les règles absolues R1 à R10 sont respectées
- [ ] La PR est relue et les 9 portes de CI sont vertes

Le **projet** est terminé quand les 10 phases sont livrées, les 7 objectifs métier sont mesurables dans un dashboard, et un exercice de reprise d'activité réel a été réalisé et chronométré.

---

*Document de référence architecturale : `ARCHITECTURE.md`. En cas de contradiction entre les deux, `ARCHITECTURE.md` fait foi et ce document doit être corrigé.*
