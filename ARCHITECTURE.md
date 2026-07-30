# Plateforme Data — Tarification Hôtelière Dynamique

**Architecture de référence, prête pour la production**

| | |
|---|---|
| **Version** | 1.0.0 |
| **Domaine métier** | Revenue Management hôtelier (tarification dynamique multi-établissements) |
| **Cible de déploiement** | Portable / self-hosted d'abord (Docker Compose → Kubernetes), chemins de migration cloud documentés |
| **Volume cible** | 3–6 M lignes ingérées/jour, 2–4 Md lignes en historique à 3 ans |
| **Socle existant** | `hotel_pricing_engine` (segmentation, `GradientBoostingRegressor`, ANOVA, prix optimal, audit append-only) |
| **Principe fondateur** | *Rien n'est jamais supprimé silencieusement.* Toute exclusion, correction ou décision est tracée et rejouable. |

---

## Table des matières

1. [Architecture globale](#1-architecture-globale)
2. [Pipeline de données (ETL / ELT)](#2-pipeline-de-données-etl--elt)
3. [Architecture des bases de données](#3-architecture-des-bases-de-données)
4. [Modélisation des données](#4-modélisation-des-données)
5. [API Data](#5-api-data)
6. [Automatisation](#6-automatisation)
7. [Analyse de données](#7-analyse-de-données)
8. [Dashboards Business Intelligence](#8-dashboards-business-intelligence)
9. [Machine Learning](#9-machine-learning)
10. [Performance](#10-performance)
11. [Sécurité](#11-sécurité)
12. [DevOps](#12-devops)
13. [Structure complète du projet](#13-structure-complète-du-projet)
14. [Génération du code](#14-génération-du-code)
15. [Documentation](#15-documentation)
16. [Annexe A — Dette technique identifiée dans le moteur existant](#annexe-a--dette-technique-identifiée-dans-le-moteur-existant)
17. [Annexe B — Registre des décisions d'architecture (ADR)](#annexe-b--registre-des-décisions-darchitecture-adr)

---

## 0. Résumé exécutif et hypothèses

### 0.1 Ce que fait la plateforme

Elle transforme le moteur de tarification actuel — un script Python qui lit un CSV et affiche un rapport — en un **service de revenue management multi-établissements** : ingestion continue depuis les PMS, entrepôt historisé et auditable, recommandations de prix versionnées et explicables, dashboards pour les revenue managers, API pour le dashboard React et pour l'agent Claude.

### 0.2 Hypothèses retenues (à valider)

| # | Hypothèse | Impact si fausse |
|---|---|---|
| H1 | 200 à 1 000 établissements en portefeuille à 24 mois, 5 à 15 types de chambre chacun | Dimensionne le passage Postgres → warehouse colonnaire (§3.6) |
| H2 | Une fenêtre glissante de 400 nuits futures est repricée chaque jour | Détermine le volume de `fct_booking_curve` (§3.4) |
| H3 | Les PMS exposent une API REST paginée avec curseur ou filtre `updated_since` | Sinon repli sur export SFTP nocturne, latence J+1 (§2.2) |
| H4 | Le rate shopping est acheté auprès d'un fournisseur (Lighthouse/RateGain), pas scrapé | Le scraping direct crée un risque juridique et une dette de maintenance élevée |
| H5 | Devise principale EUR, multi-devises requis dès la v1 | Sinon suppression de la table de change et de `amt_*_eur` |
| H6 | Données personnelles clients (nom, e-mail) ingérées → RGPD applicable | Détermine la stratégie de crypto-effacement (§11.7) |
| H7 | Le modèle de demande reste `GradientBoostingRegressor` (règle projet : jamais XGBoost) | Voir §9.2 pour la tension avec la stack demandée |

### 0.3 Les cinq décisions structurantes

1. **Architecture medallion (Bronze/Silver/Gold) sur un lac de fichiers Parquet**, pas un ETL monolithique vers une seule base. Motif : le Bronze immuable rend chaque calcul rejouable, ce qui est la condition technique du principe « rien n'est jamais supprimé ».
2. **ELT plutôt qu'ETL** : on charge brut puis on transforme *dans* le moteur de calcul avec dbt. Les transformations deviennent du SQL versionné, testé et documenté au lieu de code Python opaque.
3. **Séparation stricte du moteur ML et de la plateforme** : `hotel_pricing_engine` reste une bibliothèque pure (entrées/sorties DataFrame), sans accès base ni HTTP. La plateforme l'appelle ; elle ne le contamine pas.
4. **Recommandations de prix append-only et versionnées par modèle** : `fct_price_recommendation` n'est jamais mise à jour. Une nouvelle exécution insère de nouvelles lignes avec un `model_run_id`. On peut donc répondre à « pourquoi ce prix a-t-il été proposé le 12 mars ? » deux ans plus tard.
5. **Portabilité du moteur analytique par abstraction dbt** : le même code SQL cible DuckDB (dev), PostgreSQL (petite prod), BigQuery/Snowflake/Redshift/Synapse (montée en charge). Aucun *lock-in* structurel.

---

## 1. Architecture globale

### 1.1 Diagramme logique d'ensemble

```mermaid
flowchart TB
    subgraph SRC["① Sources"]
        PMS["PMS<br/>Mews · Cloudbeds · Opera<br/>REST · webhooks"]
        RS["Rate shopping<br/>Lighthouse · RateGain"]
        EVT["Événements<br/>PredictHQ"]
        MET["Météo<br/>OpenWeatherMap"]
        FIL["Fichiers manuels<br/>CSV · XLSX · DOCX · PPTX"]
        OLTP["OLTP applicatif<br/>PostgreSQL (CDC)"]
    end

    subgraph ING["② Ingestion"]
        API_EXT["Extracteurs Python<br/>httpx · tenacity · Pydantic v2"]
        WH["Récepteur webhooks<br/>FastAPI → RabbitMQ"]
        LAND["Zone d'atterrissage<br/>MinIO / S3"]
    end

    subgraph LAKE["③ Lac de données — MinIO / S3 (Parquet + Iceberg-ready)"]
        BRZ["🥉 Bronze<br/>brut immuable<br/>partitionné source/ingest_date"]
        SLV["🥈 Silver<br/>nettoyé · conforme · dédupliqué<br/>contrats validés"]
        GLD["🥇 Gold<br/>schéma en étoile<br/>dim_* · fct_*"]
    end

    subgraph CMP["④ Calcul"]
        POL["Polars / PyArrow<br/>≤ 50 M lignes"]
        SPK["Apache Spark<br/>> 50 M lignes · backfill"]
        DUCK["DuckDB<br/>analytique interactive"]
        DBT["dbt-core<br/>transformations SQL testées"]
    end

    subgraph WHS["⑤ Entrepôt & marts"]
        DWH["PostgreSQL 16 (dev/petite prod)<br/>↔ BigQuery / Snowflake (échelle)"]
        MART["mart_revenue · mart_pricing<br/>mart_ml_features · mart_quality"]
    end

    subgraph ML["⑥ Couche ML — hotel_pricing_engine"]
        SEG["Segmentation<br/>type × mois × semaine/FDS"]
        GBR["GradientBoostingRegressor<br/>prévision de demande"]
        CRV["Courbes de demande<br/>prix optimal −a/(2b) + c/2"]
        ANV["ANOVA<br/>hiérarchie des facteurs"]
        REG["Registre de modèles<br/>dim_model_version + MinIO"]
    end

    subgraph SRV["⑦ Service"]
        FAPI["FastAPI<br/>REST · JWT/OAuth2 · Swagger"]
        CEL["Celery + RabbitMQ<br/>tâches longues"]
        RDS["Redis<br/>cache + verrous"]
        NGX["Nginx<br/>TLS · rate limiting"]
    end

    subgraph CONS["⑧ Consommation"]
        NEXT["Next.js + TypeScript<br/>TanStack Query · Recharts"]
        SUP["Apache Superset"]
        PBI["Power BI · Tableau · Looker Studio"]
        JUP["Jupyter"]
        AGT["Agent Claude<br/>orchestration métier"]
    end

    subgraph OPS["⑨ Plateforme opérationnelle"]
        AF["Apache Airflow<br/>orchestration"]
        PROM["Prometheus + Grafana<br/>OpenTelemetry"]
        AUD["Journal d'audit<br/>append-only, partitionné"]
    end

    PMS & RS & EVT & MET --> API_EXT
    PMS -.webhook.-> WH
    FIL --> LAND
    OLTP -.CDC.-> API_EXT
    API_EXT & WH & LAND --> BRZ
    BRZ -->|contrats + qualité| SLV
    SLV -->|dbt| GLD
    POL & SPK & DUCK & DBT -.moteurs.-> SLV & GLD
    GLD --> DWH --> MART
    MART --> SEG --> GBR --> CRV
    MART --> ANV
    CRV --> REG
    CRV --> GLD
    MART & REG --> FAPI
    FAPI <--> RDS
    FAPI --> CEL
    NGX --> FAPI
    NGX --> NEXT
    FAPI --> NEXT & AGT
    MART --> SUP & PBI & JUP
    AF -.pilote.-> API_EXT & DBT & SEG & CEL
    PROM -.observe.-> ING & CMP & SRV & AF
    ING & CMP & ML & SRV -.écrivent.-> AUD
```

### 1.2 Architecture en couches

Sept couches, chacune avec une responsabilité unique et un contrat d'interface explicite. La règle est stricte : **une couche ne connaît que la couche immédiatement inférieure**.

| Couche | Responsabilité | Technologies | Contrat de sortie | Ne fait jamais |
|---|---|---|---|---|
| **L1 — Sources** | Systèmes détenus par des tiers | PMS, rate shopper, APIs | Aucun (hors périmètre) | — |
| **L2 — Ingestion** | Extraire fidèlement, sans interpréter | httpx, tenacity, Pydantic v2, RabbitMQ | Parquet brut horodaté + manifeste JSON | Nettoyer, renommer, filtrer |
| **L3 — Stockage brut (Bronze)** | Conserver la vérité source immuable | MinIO/S3, Parquet+zstd | Fichiers versionnés, immuables | Mettre à jour ou supprimer |
| **L4 — Transformation (Silver/Gold)** | Nettoyer, conformer, modéliser | dbt-core, Polars, Spark | Tables testées, documentées, lignage complet | Contenir de la logique métier de prix |
| **L5 — Métier / ML** | Segmenter, prévoir, optimiser le prix | `hotel_pricing_engine`, scikit-learn, scipy | Recommandations versionnées + explications | Accéder directement à la base ou au HTTP |
| **L6 — Service** | Exposer, sécuriser, mettre en cache | FastAPI, SQLAlchemy 2.0, Redis, Celery | REST/JSON versionné (OpenAPI 3.1) | Recalculer un modèle à la volée |
| **L7 — Consommation** | Visualiser, décider, agir | Next.js, Superset, Power BI, Claude | Décisions humaines ou automatisées | Écrire dans Gold |

```mermaid
flowchart LR
    L1["L1<br/>Sources"] --> L2["L2<br/>Ingestion"] --> L3["L3<br/>Bronze"] --> L4["L4<br/>Silver → Gold"] --> L5["L5<br/>Métier / ML"] --> L6["L6<br/>Service"] --> L7["L7<br/>Consommation"]
    XC["Transverse — sécurité · observabilité · audit · qualité · lignage · CI/CD"]
    XC -.-> L2 & L3 & L4 & L5 & L6 & L7
```

**Pourquoi ce découpage plutôt qu'un pipeline en deux étages (source → base → dashboard) ?** Parce que chaque frontière est un point de test. On peut valider L3 sans PMS, L4 sans modèle ML, L6 sans frontend. C'est ce qui permet une CI qui tourne en moins de dix minutes sur un poste de développeur.

### 1.3 Architecture modulaire

Chaque module est un package Python installable, avec ses propres tests et sa propre déclaration de dépendances. Le graphe des dépendances est **acyclique et vérifié en CI** (`import-linter`).

```mermaid
flowchart TD
    core["platform_core<br/>config · logging · exceptions<br/>types · utils temps"]
    contracts["platform_contracts<br/>schémas Pydantic v2<br/>JSON Schema versionnés"]
    io["platform_io<br/>clients S3/MinIO · lecture/écriture Parquet<br/>connecteurs base"]
    extract["pipelines.extract<br/>1 module par source"]
    quality["pipelines.quality<br/>règles · scoring · quarantaine"]
    transform["pipelines.transform<br/>Polars/Spark hors périmètre dbt"]
    engine["hotel_pricing_engine<br/>bibliothèque pure, zéro I/O"]
    analytics["analytics<br/>KPI · cohortes · RFM · ABC · anomalies"]
    apisvc["api<br/>FastAPI · routeurs · schémas · deps"]
    appsvc["app<br/>services applicatifs · orchestration métier"]

    core --> contracts --> io
    io --> extract & quality & transform
    contracts --> extract & quality & apisvc
    core --> engine
    io --> analytics
    engine --> appsvc
    analytics --> appsvc
    io --> appsvc
    appsvc --> apisvc
```

Règles de dépendance appliquées en CI :

- `hotel_pricing_engine` ne peut importer **que** `numpy`, `pandas`, `scikit-learn`, `scipy` et `platform_core`. Aucune dépendance à `io`, `api` ou `sqlalchemy`. C'est ce qui garantit qu'il reste testable en isolation et réutilisable hors plateforme.
- `api` ne peut pas importer `pipelines.*`. Une requête HTTP ne déclenche jamais un pipeline en direct : elle publie un message Celery.
- `contracts` n'importe rien d'autre que `pydantic` et `platform_core`. C'est le vocabulaire partagé.

### 1.4 Architecture orientée données (data-centric)

Le code est jetable ; les données et leurs contrats sont l'actif durable. Trois conséquences concrètes :

**a) Contrats de données versionnés.** Chaque source a un schéma Pydantic v2 versionné dans `pipelines/contracts/`, exporté en JSON Schema et publié. Une évolution incompatible force un `v2` du contrat, jamais une modification en place.

```python
# pipelines/contracts/pms/booking_v1.py
class BookingV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    CONTRACT_VERSION: ClassVar[str] = "pms.booking.v1"

    source_system: Literal["mews", "cloudbeds", "opera"]
    source_booking_id: str = Field(min_length=1, max_length=128)
    hotel_source_id: str
    room_type_source_id: str
    rate_plan_source_id: str | None = None
    channel_code: str
    status: Literal["confirmed", "cancelled", "no_show", "checked_out", "in_house"]
    created_at_utc: AwareDatetime
    check_in_date: date
    check_out_date: date
    n_adults: int = Field(ge=0, le=20)
    n_children: int = Field(ge=0, le=20)
    amt_total: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")

    @model_validator(mode="after")
    def check_stay_window(self) -> "BookingV1":
        if self.check_out_date <= self.check_in_date:
            raise ValueError("check_out_date doit être postérieure à check_in_date")
        if (self.check_out_date - self.check_in_date).days > 365:
            raise ValueError("séjour > 365 nuits : probable erreur de saisie")
        return self
```

**b) Quarantaine plutôt que rejet.** Une ligne qui viole son contrat n'est pas jetée : elle part dans `bronze_quarantine/` avec le message de validation, et une entrée d'audit est écrite. C'est l'application directe du principe du projet, et c'est aussi ce qui permet de découvrir qu'un PMS a changé son format sans prévenir.

**c) Lignage automatique.** dbt produit le graphe de lignage colonne par colonne. Chaque table Gold expose `_lineage_run_id`, `_lineage_source_files`, `_dbt_invocation_id`. On peut remonter d'un prix recommandé jusqu'au fichier brut qui l'a produit.

### 1.5 Flux complet des données — cycle quotidien

```mermaid
sequenceDiagram
    autonumber
    participant AF as Airflow
    participant EX as Extracteurs
    participant BZ as Bronze (MinIO)
    participant QA as Qualité
    participant DBT as dbt
    participant GD as Gold / marts
    participant EN as Moteur ML
    participant DB as Postgres
    participant CA as Redis
    participant BI as Superset / API

    Note over AF: 02:00 UTC — pms_ingest_daily
    AF->>EX: extraire (updated_since = dernier curseur)
    EX->>EX: valider contrat Pydantic v2
    EX->>BZ: écrire Parquet + manifeste (immuable)
    EX--)AF: XCom = n_lignes, curseur, n_quarantaine

    Note over AF: 02:30 — quality_gate_bronze
    AF->>QA: exécuter règles (fraîcheur, volume, unicité, distribution)
    QA->>DB: INSERT fct_data_quality_run (append-only)
    alt score < 0.80
        QA--)AF: ÉCHEC → alerte Slack + PagerDuty, arrêt du DAG
    else score ≥ 0.80
        QA--)AF: OK
    end

    Note over AF: 03:00 — dbt_build_warehouse
    AF->>DBT: dbt build --select state:modified+
    DBT->>DBT: staging → intermediate → dim_* (SCD2) → fct_*
    DBT->>GD: matérialiser (incrémental, merge sur clé)
    DBT->>DB: tests (not_null, unique, relationships, expectations)

    Note over AF: 04:00 — pricing_recompute_daily
    AF->>GD: lire mart_ml_features (fenêtre 400 nuits)
    GD-->>EN: DataFrame features
    EN->>EN: segmenter → GBR → courbes → prix optimal → ANOVA
    EN->>DB: INSERT fct_price_recommendation (append-only, model_run_id)
    EN->>DB: INSERT dim_model_version (MAE, n_segments, hash des données)
    EN->>BZ: sauvegarder l'artefact modèle (.joblib + carte de modèle)

    Note over AF: 05:00 — refresh_serving
    AF->>DB: REFRESH MATERIALIZED VIEW CONCURRENTLY mv_kpi_daily, mv_pickup
    AF->>CA: invalider les clés de cache du model_run précédent
    AF->>BI: déclencher le rafraîchissement des datasets Superset

    Note over AF: 06:00 — reporting_daily
    AF->>BI: générer les rapports PDF/XLSX, envoyer aux revenue managers
```

**Fenêtres et SLO du cycle.** Le chemin critique 02:00 → 06:00 laisse quatre heures pour un traitement dont le budget nominal est de 70 minutes. La marge absorbe un *backfill* partiel ou une source lente sans décaler la disponibilité des dashboards à l'ouverture des bureaux (07:00 heure locale).

| Étape | Budget nominal | Seuil d'alerte | Action si dépassement |
|---|---|---|---|
| Ingestion (toutes sources) | 18 min | 35 min | Alerte, poursuite ; les sources sont indépendantes |
| Porte de qualité | 4 min | 10 min | Alerte |
| `dbt build` | 25 min | 50 min | Alerte ; basculer sur Spark si récurrent (§10.6) |
| Recalcul de prix | 15 min | 30 min | Alerte ; paralléliser par établissement |
| Rafraîchissement service | 8 min | 15 min | Servir le cache précédent, dégradation gracieuse |

### 1.6 Cycle de vie des données

```mermaid
stateDiagram-v2
    [*] --> Capturee: extraction API / fichier
    Capturee --> Validee: contrat Pydantic v2 OK
    Capturee --> Quarantaine: contrat violé
    Quarantaine --> Validee: correction du contrat + rejeu
    Quarantaine --> Archivee_froid: non résolu après 90 j
    Validee --> Brute_Bronze: écriture Parquet immuable
    Brute_Bronze --> Nettoyee_Silver: dédup · standardisation · typage
    Nettoyee_Silver --> Exclue: règle statistique ou métier
    Exclue --> Nettoyee_Silver: réintégration après revue humaine
    Nettoyee_Silver --> Modelisee_Gold: dim_* / fct_*
    Modelisee_Gold --> Agregee_Mart: KPI · features ML
    Agregee_Mart --> Servie: API · BI · notebooks
    Servie --> Chaud: 0–13 mois, SSD, non compressé
    Chaud --> Tiede: 13–37 mois, Parquet+zstd, requêtable
    Tiede --> Archivee_froid: > 37 mois, stockage objet froid
    Archivee_froid --> Pseudonymisee: PII crypto-effacée (RGPD art. 17)
    Pseudonymisee --> [*]: faits conservés, identité irrécupérable
    Exclue --> Exclue: jamais supprimée physiquement
```

**Le point important.** L'état `Exclue` n'a pas de transition vers une suppression. Une ligne exclue reste dans Silver avec `is_excluded = true` et `exclusion_reason`. Les tables de faits filtrent sur `is_excluded = false`. Cela a un coût de stockage réel (estimé à 4–8 % du volume Silver) que nous acceptons délibérément : c'est le prix de l'auditabilité, et c'est nettement moins cher qu'une enquête impossible sur une recommandation de prix contestée.

**Politique de rétention.**

| Donnée | Chaud | Tiède | Froid | Suppression physique |
|---|---|---|---|---|
| Bronze brut | 90 j | 13 mois | 7 ans | Jamais avant 7 ans (obligation comptable) |
| Silver | 13 mois | 37 mois | 7 ans | Jamais |
| Gold `fct_*` | 37 mois | 7 ans | — | Jamais |
| `fct_price_recommendation` | 37 mois | 7 ans | — | Jamais (traçabilité des décisions) |
| Journal d'audit | 13 mois | 7 ans | 10 ans | Jamais |
| PII client (`dim_guest`) | Durée de la relation + 3 ans | — | — | **Crypto-effacement** sur demande RGPD (§11.7) |
| Logs applicatifs | 30 j | 90 j | — | Purge à 90 j |
| Artefacts de modèle | 24 mois | 7 ans | — | Jamais (reproductibilité) |

### 1.7 Choix des technologies et justifications

Chaque ligne indique ce que la technologie résout, ce qu'elle coûte, et l'alternative écartée avec la raison.

#### Stockage et moteurs de données

| Choix | Rôle | Avantages | Inconvénients | Alternative écartée |
|---|---|---|---|---|
| **PostgreSQL 16** | OLTP + entrepôt initial + métadonnées Airflow | Transactionnel robuste, partitionnement déclaratif, index BRIN/GIN/partiels, `jsonb`, extensions (`pgcrypto`, `pg_stat_statements`, `pg_partman`), compétence de marché très large | Non colonnaire : au-delà de ~500 M lignes en table de faits, les scans analytiques deviennent lents | *MySQL* : partitionnement et fenêtrage plus faibles. *SQL Server* : licence, moins portable Linux |
| **MinIO** (API S3) | Lac de données Bronze/Silver/Gold | Compatible S3 → même code en local et sur AWS/GCP/Azure ; découple stockage et calcul ; coût dérisoire | À opérer soi-même (erasure coding, disques) | *Stockage local* : pas de séparation stockage/calcul, migration cloud coûteuse |
| **Apache Parquet + zstd** | Format de fichier du lac | Colonnaire, *predicate pushdown*, compression 5–10×, lu nativement par Polars/Spark/DuckDB/BigQuery | Non modifiable ligne à ligne (aligné avec l'immuabilité voulue) | *CSV* : pas de types, pas de compression, 10× plus lent. *Avro* : orienté ligne, mal adapté à l'analytique |
| **DuckDB** | Moteur analytique interactif, cible dbt de développement | Requête le Parquet sur S3 sans chargement, vectorisé, zéro serveur, remarquable sur un seul nœud | Mono-nœud, concurrence d'écriture limitée | *Postgres seul* : 5 à 20× plus lent sur les agrégats larges |
| **Apache Spark 3.5** | Batch massif, backfill historique, jointures inter-établissements | Passe l'échelle horizontalement, tolérant aux pannes, `partitionBy` natif | Complexité opérationnelle et JVM ; surdimensionné sous ~50 M lignes | *Dask* : écosystème SQL et adoption marché plus faibles |
| **Polars + PyArrow** | Transformations Python mono-nœud | 5 à 30× plus rapide que Pandas, exécution paresseuse, faible empreinte mémoire, API expressive | Écosystème plus jeune ; le moteur ML existant est en Pandas | *Pandas seul* : `iterrows` et copies implicites tuent la performance à l'échelle visée |
| **Pandas 2.x** | Interface du moteur ML (imposé par le socle existant) | scikit-learn l'attend, code déjà validé | Lent et gourmand au-delà de quelques millions de lignes | Conservé volontairement, mais **cantonné** au moteur (§10.7) |

#### Orchestration et transformation

| Choix | Rôle | Avantages | Inconvénients | Alternative écartée |
|---|---|---|---|---|
| **Apache Airflow 2.9** | Orchestrateur des DAGs | Standard de fait du marché de l'emploi, backfill natif, capteurs, SLA, retries, UI de dépannage, `TaskFlow API` | Latence de planification, base de métadonnées à opérer, mal adapté au streaming | *Dagster* : meilleur modèle d'actifs, mais adoption marché inférieure — critère explicite du cahier des charges. *Prefect* : idem. *Cron seul* : ni dépendances, ni backfill, ni visibilité |
| **dbt-core** | Transformations Silver → Gold | SQL versionné, testé, documenté ; lignage automatique ; matérialisations incrémentales ; snapshots SCD2 intégrés ; adaptateurs multi-warehouse | SQL uniquement (le Python est ailleurs) ; les macros peuvent devenir opaques | *SQL brut dans Airflow* : ni tests, ni lignage, ni documentation |
| **Celery + RabbitMQ** | Tâches asynchrones déclenchées par l'API | Découple les requêtes longues du HTTP ; réessais ; routage par file de priorité | Deux composants à opérer ; RabbitMQ à surveiller | *Redis comme broker* : moins durable en cas de perte de nœud. Redis est réservé au cache |

#### Service et interface

| Choix | Rôle | Avantages | Inconvénients | Alternative écartée |
|---|---|---|---|---|
| **FastAPI** | API REST | ASGI performant, OpenAPI 3.1 auto-généré, validation Pydantic v2 natives, injection de dépendances, async | Async mal maîtrisé = fuites de connexions | *Flask* : pas d'async natif, validation manuelle. *Django REST* : trop lourd ici |
| **SQLAlchemy 2.0 + Alembic** | ORM et migrations | API 2.0 typée, `select()` moderne, migrations versionnées et réversibles | Courbe d'apprentissage ; requêtes analytiques à écrire en SQL brut | *SQL brut seul* : pas de migrations gérées, refactoring risqué |
| **Redis 7** | Cache de lecture, verrous distribués, limitation de débit | Latence sub-milliseconde, TTL, `SETNX` pour les verrous | Volatil : jamais source de vérité | *Cache mémoire du process* : incohérent dès 2 réplicas |
| **Next.js 15 + TypeScript + Tailwind + shadcn/ui** | Interface revenue manager | SSR/RSC, typage bout en bout avec Zod, composants accessibles | Complexité de build ; hydratation à surveiller | *React SPA nu* : SEO et temps de premier rendu inférieurs |
| **TanStack Query + Axios + Zod** | Accès données côté client | Cache, invalidation, retry, états de chargement ; Zod valide la réponse API au runtime | Duplication du schéma (mitigée par génération depuis OpenAPI) | *fetch nu* : gestion d'état à réécrire |
| **Recharts** | Graphiques du dashboard | Déclaratif, s'intègre naturellement à React | Moins riche que D3 sur les visualisations exotiques | *D3 direct* : coût de développement bien supérieur |
| **Apache Superset** | BI self-service self-hosted | Open source, SQL Lab, RBAC, cache, alertes, connecté à Postgres/DuckDB/BigQuery | Ergonomie inférieure à Power BI ; à opérer | *Metabase* : moins puissant sur les gros volumes et le RBAC fin |
| **Power BI / Tableau / Looker Studio** | BI direction et export | Adoption entreprise, partage simple | Licences ; risque de logique métier dupliquée dans les rapports | Conservés **en lecture seule** sur `mart_*` via le rôle `bi_reader` |

#### Plateforme et exploitation

| Choix | Rôle | Avantages | Inconvénients | Alternative écartée |
|---|---|---|---|---|
| **Docker + Compose** | Développement et petite production | Parité dev/prod, démarrage en une commande | Pas de haute disponibilité | — |
| **Kubernetes + Helm** | Production à l'échelle | Autoscaling, rolling updates, sondes de santé, secrets | Complexité opérationnelle réelle | *VMs + Ansible* : élasticité et reprise plus faibles |
| **Prometheus + Grafana + OpenTelemetry** | Métriques, tableaux de bord, traces | Standard, pull model, PromQL, alerting, corrélation trace↔log↔métrique | Stockage long terme à prévoir (Thanos/Mimir) | *Datadog* : excellent mais coûteux et propriétaire |
| **Nginx** | Reverse proxy, terminaison TLS | Éprouvé, rate limiting, mTLS, compression | Configuration verbeuse | *Traefik* : bon en K8s, mais Nginx imposé et mieux connu |
| **GitHub Actions** | CI/CD | Intégré au dépôt, matrices, cache, environnements protégés | Coût des runners sur gros volumes | *GitLab CI* : équivalent, hors périmètre |

---

## 2. Pipeline de données (ETL / ELT)

### 2.1 Choix ELT et responsabilités

Nous chargeons brut puis transformons dans le moteur (ELT), avec **deux exceptions assumées** où une transformation précède le chargement :

1. **Pseudonymisation des PII à l'ingestion.** Le nom et l'e-mail sont hachés (HMAC-SHA256 + sel en coffre) avant écriture en Bronze. Le clair ne descend jamais dans le lac. C'est une contrainte RGPD, pas un choix de performance.
2. **Aplatissement des documents bureautiques.** Les tableaux Word/PowerPoint sont extraits en tabulaire à l'ingestion, car le format binaire n'est pas requêtable. On conserve **aussi** le fichier binaire d'origine en Bronze.

```mermaid
flowchart LR
    subgraph E["Extract"]
        direction TB
        E1["Batch API<br/>curseur incrémental"]
        E2["Webhooks<br/>quasi temps réel"]
        E3["Fichiers<br/>zone d'atterrissage"]
        E4["CDC<br/>logical replication"]
    end
    subgraph L["Load — Bronze"]
        direction TB
        L1["Parquet immuable<br/>+ manifeste"]
        L2["Quarantaine<br/>+ audit"]
    end
    subgraph T["Transform — dbt"]
        direction TB
        T1["staging<br/>typage · renommage"]
        T2["intermediate<br/>dédup · conformation"]
        T3["marts<br/>dim_* · fct_*"]
    end
    E --> L --> T --> S["Serving<br/>marts · API · BI"]
    L2 -.rejeu après correction.-> L1
```

### 2.2 Collecte des données — un patron par type de source

#### a) API REST paginée (PMS, rate shopping, événements)

Patron : extraction incrémentale par curseur, persisté après confirmation d'écriture. Idempotent par construction, donc rejouable.

```python
# pipelines/extract/base.py
class IncrementalApiExtractor(ABC):
    """Extraction incrémentale idempotente vers Bronze.

    Invariants garantis :
      1. Le curseur n'avance qu'APRÈS confirmation d'écriture en Bronze.
      2. Une exécution interrompue est rejouable sans doublon (clé d'idempotence
         = hash du contenu de la page).
      3. Toute ligne invalide part en quarantaine ; aucune n'est perdue.
    """

    contract: type[BaseModel]
    source_name: str
    page_size: int = 500

    def __init__(self, lake: LakeWriter, state: StateStore, audit: AuditSink):
        self._lake, self._state, self._audit = lake, state, audit

    @abstractmethod
    async def fetch_page(self, cursor: str | None) -> tuple[list[dict], str | None]:
        """Retourne (lignes brutes, curseur suivant). None = fin de flux."""

    @retry(
        retry=retry_if_exception_type((httpx.TransportError, RateLimited)),
        wait=wait_exponential_jitter(initial=1, max=60),
        stop=stop_after_attempt(6),
        reraise=True,
    )
    async def _fetch_page_resilient(self, cursor):
        return await self.fetch_page(cursor)

    async def run(self, run_id: str) -> ExtractStats:
        cursor = await self._state.get_cursor(self.source_name)
        stats = ExtractStats(source=self.source_name, run_id=run_id)

        while True:
            raw_rows, next_cursor = await self._fetch_page_resilient(cursor)
            if not raw_rows:
                break

            valid, quarantined = [], []
            for row in raw_rows:
                try:
                    valid.append(self.contract.model_validate(row).model_dump(mode="json"))
                except ValidationError as exc:
                    # Jamais jeté : quarantaine + audit.
                    quarantined.append({"raw": row, "errors": exc.errors()})

            if valid:
                self._lake.write_bronze(
                    source=self.source_name,
                    contract_version=self.contract.CONTRACT_VERSION,
                    rows=valid,
                    run_id=run_id,
                    idempotency_key=content_hash(raw_rows),
                )
            if quarantined:
                self._lake.write_quarantine(self.source_name, quarantined, run_id)
                self._audit.record(
                    action="quarantine_rows",
                    reason="contract_validation_failed",
                    row_ref=f"{self.source_name}:{run_id}",
                    extra={"n": len(quarantined)},
                )

            stats.n_valid += len(valid)
            stats.n_quarantined += len(quarantined)

            if next_cursor is None:
                break
            cursor = next_cursor
            await self._state.set_cursor(self.source_name, cursor)  # après écriture

        return stats
```

**Repli si H3 est fausse.** Si un PMS n'expose pas de filtre `updated_since`, on bascule sur un export SFTP nocturne complet et une détection de changement par `row_hash` en Silver. La latence passe de 1 h à J+1 : à documenter dans le contrat de service commercial.

#### b) Fichiers CSV / Excel / JSON / XML / Word / PowerPoint

On réutilise directement `hotel_pricing_engine/ingestion/loaders.py`, étendu à JSON et XML. Le fichier d'origine est archivé en Bronze avec son empreinte SHA256 : c'est la seule façon de rejouer un import manuel contesté.

| Format | Bibliothèque | Piège spécifique | Parade |
|---|---|---|---|
| CSV | `polars.read_csv` (`pandas` en repli) | Encodage, séparateur, décimale FR (`,`) | Détection (`charset-normalizer`), `decimal_comma=True`, échantillon de 10 000 lignes pour l'inférence |
| Excel | `openpyxl` en lecture seule streaming | Cellules fusionnées, dates sérialisées, formules | `read_only=True, data_only=True`, propagation explicite des fusions |
| JSON / NDJSON | `orjson` + `polars.read_ndjson` | Imbrication profonde, tableaux hétérogènes | Aplatissement déclaré par contrat, `json_normalize` borné en profondeur |
| XML | `lxml.etree.iterparse` | Bombes d'entités (XXE), fichiers énormes | `resolve_entities=False`, `no_network=True`, parsing en flux |
| DOCX / PPTX | `python-docx` / `python-pptx` | Tableaux sans en-tête, colonnes fusionnées | Détection d'en-tête heuristique + validation par contrat ; **traitement serveur uniquement**, jamais navigateur (décision projet) |

#### c) Streaming temps réel (webhooks PMS)

```mermaid
sequenceDiagram
    participant PMS
    participant NGX as Nginx
    participant WH as FastAPI /webhooks
    participant MQ as RabbitMQ
    participant CW as Worker Celery
    participant BZ as Bronze

    PMS->>NGX: POST /webhooks/mews (HMAC signé)
    NGX->>WH: transmission (rate limit 200 req/s)
    WH->>WH: vérifier HMAC + horodatage (anti-rejeu 300 s)
    WH->>WH: déduplication sur event_id via Redis SETNX (TTL 24 h)
    WH->>MQ: publier (persistant, quorum queue)
    WH-->>PMS: 202 Accepted (< 50 ms, cible p99)
    MQ->>CW: consommer
    CW->>CW: valider contrat
    CW->>BZ: micro-batch (fenêtre 60 s ou 5 000 événements)
    CW--)MQ: ack
```

L'API accuse réception en moins de 50 ms sans traiter : les PMS coupent l'abonnement au-delà de quelques secondes de latence. Le micro-batch de 60 secondes évite de produire des millions de fichiers Parquet minuscules — le fléau classique du *small files problem*, qui dégrade les scans d'un facteur 10 à 100.

#### d) CDC depuis l'OLTP

Réplication logique PostgreSQL (`wal2json`) → Debezium → RabbitMQ → Bronze. Réservée aux tables applicatives où l'historique de modification a une valeur métier : `pricing_override`, `user_action`, `booking_status_change`. **Un `pricing_override` saisi par un revenue manager est une donnée précieuse** : c'est l'étiquette qui dira plus tard si le modèle avait tort.

### 2.3 Nettoyage, validation, standardisation, déduplication

#### Ordre canonique des opérations

L'ordre n'est pas arbitraire : chaque étape suppose la précédente.

```mermaid
flowchart TD
    A["1 · Typage et parsing<br/>dates, décimaux, booléens"] --> B["2 · Standardisation<br/>casse, accents, devises, timezone, codes"]
    B --> C["3 · Déduplication<br/>clé naturelle + row_hash"]
    C --> D["4 · Validation structurelle<br/>contrat, non-nullité, cardinalité"]
    D --> E["5 · Validation métier<br/>capacité, LOS, cohérence dates"]
    E --> F["6 · Valeurs manquantes<br/>stratégie par colonne"]
    F --> G["7 · Détection d'atypiques<br/>robuste, PAR SEGMENT"]
    G --> H["8 · Marquage is_excluded<br/>+ audit, jamais DELETE"]
```

**Pourquoi standardiser avant dédupliquer ?** Parce que `"Vista al Mar"`, `"vista al mar"` et `"Vista  al  Mar"` sont trois lignes différentes avant normalisation et une seule après. Dédupliquer d'abord laisserait passer les trois.

**Pourquoi détecter les atypiques après le traitement des manquants ?** Parce qu'une imputation par la moyenne modifie l'écart-type et donc le seuil de détection. Inverser les deux étapes crée des exclusions fantômes.

#### Standardisation — règles appliquées

| Dimension | Règle | Exemple |
|---|---|---|
| Texte | `strip` → NFKC → espaces internes réduits → casse préservée mais clé de jointure en minuscules sans accents | `"  Vista  al  Már "` → clé `vista al mar` |
| Dates de séjour | `DATE` en heure locale de l'établissement (une nuit hôtelière est un objet local) | `2026-03-14` |
| Horodatages système | `TIMESTAMPTZ` en UTC, toujours *aware* | `2026-03-14T02:31:07Z` |
| Montants | `NUMERIC(12,2)` + `currency_code` ISO 4217 + colonne dérivée `amt_*_eur` convertie au taux du jour de la transaction | `159.90` / `EUR` |
| Codes canal | Table de correspondance versionnée (`seeds/channel_mapping.csv`) | `BOOKING.COM`, `Booking`, `bcom` → `booking_com` |
| Types de chambre | Correspondance par établissement (jamais globale : « Suite » ne veut pas dire la même chose partout) | `(hotel_id, "DBL-SV")` → `room_type_key` |
| Booléens | Vocabulaire fermé accepté, tout le reste en quarantaine | `1/0/true/false/oui/non/si/no` |

#### Déduplication

Trois niveaux, du plus sûr au plus heuristique :

1. **Idempotence technique** — `idempotency_key` (hash du contenu) au niveau du fichier Bronze. Empêche le doublon d'exécution.
2. **Clé naturelle** — `(source_system, source_booking_id)`. On garde la version la plus récente par `extracted_at_utc`, mais **toutes** les versions restent en Bronze : c'est ainsi qu'on reconstitue l'historique des modifications d'une réservation.
3. **Quasi-doublons métier** — même établissement, même client pseudonymisé, mêmes dates, même montant à 0,01 € près, créés à moins de 5 minutes d'intervalle. Typiquement un double-clic ou un retry côté OTA. Ces lignes sont **signalées, pas exclues** : elles partent dans `fct_suspected_duplicate` pour revue humaine, car exclure automatiquement un vrai groupe de deux chambres identiques serait une erreur métier.

```sql
-- dbt/models/intermediate/int_bookings__deduplicated.sql
{{ config(materialized='incremental', unique_key='booking_key',
          incremental_strategy='merge', on_schema_change='append_new_columns') }}

with ranked as (
    select
        *,
        {{ dbt_utils.generate_surrogate_key(['source_system','source_booking_id']) }} as booking_key,
        row_number() over (
            partition by source_system, source_booking_id
            order by extracted_at_utc desc, _bronze_file_seq desc
        ) as rn,
        count(*) over (
            partition by source_system, source_booking_id
        ) as n_versions
    from {{ ref('stg_pms__bookings') }}
    {% if is_incremental() %}
      where extracted_at_utc > (select coalesce(max(extracted_at_utc), '1900-01-01'::timestamptz)
                                from {{ this }})
    {% endif %}
)
select * exclude (rn), (n_versions > 1) as has_revision_history
from ranked
where rn = 1
```

#### Gestion des valeurs manquantes — stratégie par colonne, jamais globale

Une imputation mal choisie fabrique un biais qui se propage jusqu'au prix recommandé. La règle est donc : **une décision explicite, documentée et testée par colonne.**

| Colonne | Stratégie | Justification |
|---|---|---|
| `check_in_date`, `check_out_date` | **Quarantaine** | Une réservation sans dates n'est pas exploitable ; l'imputer inventerait de la demande |
| `amt_total` | **Quarantaine** si `status = confirmed`, sinon `NULL` autorisé | Le revenu est la mesure centrale ; l'imputer corromprait ADR et RevPAR |
| `rate_plan_source_id` | Valeur sentinelle `UNKNOWN` (clé −1 dans `dim_rate_plan`) | Fréquemment absent pour les réservations directes ; l'absence est en soi informative |
| `n_children` | `0` | Convention du secteur : l'absence signifie zéro |
| `channel_code` | `UNKNOWN` (clé −1) | Perte de traçabilité, pas d'invention de valeur |
| `on_the_books` | **Ne pas imputer** ; laisser `NULL` et exclure la nuit du jeu d'entraînement | C'est une variable explicative majeure du GBR ; l'imputer par la moyenne écraserait le signal de la courbe de réservation |
| `competitor_rate` | Interpolation temporelle sur ≤ 2 jours, sinon `NULL` | Les trous courts sont des incidents de collecte, les trous longs une vraie indisponibilité |
| `weather_temp_c` | Interpolation linéaire sur ≤ 3 jours | Variable auxiliaire, faible impact, forte autocorrélation |

Règle transverse : toute colonne imputée est accompagnée d'une colonne `<col>_was_imputed BOOLEAN`. Le modèle peut ainsi apprendre que l'absence est elle-même un signal, et l'analyste sait toujours ce qui est mesuré et ce qui est reconstitué.

#### Détection d'atypiques — correction d'un défaut du moteur actuel

Le code existant applique un seuil de ±3 écarts-types sur le prix **global**, toutes saisons et tous types de chambre confondus (`ingestion/cleaning.py`, règle 3). Nous avons mesuré son comportement réel sur les 15 330 lignes de démonstration :

| Mesure | Valeur observée |
|---|---|
| Moyenne des prix (toutes catégories, tous mois) | 218,6 € |
| Écart-type **global** | 97,1 € |
| Bornes de la règle actuelle (moyenne ± 3σ) | **[−72,6 € ; 509,8 €]** |
| Amplitude réelle des prix | [21,7 € ; 503,9 €] |
| **Lignes effectivement exclues** | **0 sur 15 330** |
| Écart-type médian **intra-segment** (type × mois) | 38,7 € |
| Rapport σ global / σ intra-segment | **2,5×** |

Le défaut n'est donc pas celui qu'on attend intuitivement. **La règle ne se déclenche jamais.** En regroupant tous les types de chambre et tous les mois, elle mélange la variance *entre* segments — qui est du signal métier : la saisonnalité et le positionnement des catégories — avec le bruit *à l'intérieur* d'un segment, qui est la seule chose qu'on cherche à mesurer. L'écart-type gonflé de 2,5× repousse les bornes bien au-delà de l'amplitude réelle : la borne basse est même négative, donc structurellement inatteignable.

Conséquence : pour être détectée, une anomalie devrait s'écarter d'environ **7,5 écarts-types intra-segment**. Une chambre « Interior » facturée 260 € en janvier alors que son segment tourne autour de 100 € passe sans encombre. C'est l'**effet de masquage**, et il vide la règle de toute utilité.

Le mode de défaillance inverse — la sur-exclusion des prix légitimes de haute saison — existe également, mais il apparaît dans une composition de portefeuille différente : un segment dominant à faible variance qui écrase la distribution groupée, avec des catégories haut de gamme minoritaires dont les prix franchissent alors la borne haute. Ce cas n'est pas observé sur le jeu de démonstration à deux catégories ; il est **prévisible** dès qu'un établissement compte 8 à 15 types de chambre de gammes très différentes. Nous le mentionnons comme risque anticipé, non comme fait mesuré.

Correction retenue dans les deux cas : détection **par segment** et **robuste**, via l'écart absolu médian.

> Contrôle effectué : sur les données de démonstration non modifiées, la règle par segment marque elle aussi **0 ligne** — elle n'introduit donc pas de faux positifs sur des données saines. Sur un jeu où l'on injecte 5 prix aberrants à l'intérieur d'un segment, la règle globale en détecte 0 et la règle par segment les détecte, sans marquer aucun prix de haute saison.

```python
# pipelines/quality/outliers.py
MAD_TO_SIGMA = 1.4826  # facteur de cohérence pour une loi normale

def flag_outliers_by_segment(
    df: pl.DataFrame,
    value_col: str,
    segment_cols: Sequence[str] = ("hotel_key", "room_type_key", "stay_month"),
    z_threshold: float = 3.5,
    min_obs: int = 12,
) -> pl.DataFrame:
    """Score z robuste (médiane/MAD) calculé PAR SEGMENT.

    Trois raisons de préférer médiane/MAD à moyenne/écart-type :
      1. La moyenne et l'écart-type sont eux-mêmes tirés par les atypiques
         qu'on cherche à détecter (effet de masquage).
      2. Le seuil 3.5 sur score z robuste correspond à ~0,05 % de faux positifs
         sous hypothèse gaussienne, contre ~0,3 % pour 3σ classique.
      3. Le calcul par segment neutralise la saisonnalité et l'effet catégorie,
         qui sont du signal métier et non du bruit.

    Les segments trop petits (< min_obs) ne sont PAS filtrés : sur 11 points,
    la MAD n'est pas estimable de façon fiable et on risque d'exclure du vrai.
    """
    med = pl.col(value_col).median().over(segment_cols)
    mad = (pl.col(value_col) - med).abs().median().over(segment_cols)
    n = pl.len().over(segment_cols)

    robust_z = pl.when(mad > 0).then(
        (pl.col(value_col) - med).abs() / (mad * MAD_TO_SIGMA)
    ).otherwise(0.0)

    return df.with_columns([
        robust_z.alias(f"{value_col}_robust_z"),
        (n >= min_obs).alias(f"{value_col}_segment_testable"),
        ((robust_z > z_threshold) & (n >= min_obs)).alias(f"{value_col}_is_outlier"),
    ])
```

À cela s'ajoutent les règles métier dures, qui ne dépendent d'aucune statistique : `rooms_sold ≤ capacity` (contrainte physique), `price > 0`, `check_out > check_in`, `lead_time ≥ 0`, `price < 20 × ADR médian de l'établissement` (garde-fou contre l'erreur de saisie à trois zéros).

### 2.4 Transformation et agrégation

Trois couches dbt, avec une matérialisation choisie selon le coût de recalcul.

| Couche | Préfixe | Matérialisation | Rôle | Contient de la logique métier ? |
|---|---|---|---|---|
| Staging | `stg_<source>__<entité>` | `view` | 1 modèle par table source : renommage, typage, aucune jointure | Non |
| Intermediate | `int_<domaine>__<verbe>` | `ephemeral` ou `table` | Dédup, conformation, calculs intermédiaires réutilisables | Un peu |
| Marts | `dim_*`, `fct_*`, `mart_*` | `incremental` ou `table` | Modèle en étoile et agrégats de service | Oui, entièrement |

**Agrégations pré-calculées.** Le grain le plus fin (`fct_room_night`) reste toujours disponible, mais les requêtes de dashboard n'y touchent jamais directement : elles lisent des tables agrégées rafraîchies quotidiennement.

```sql
-- dbt/models/marts/revenue/mart_revenue__daily.sql
{{ config(
    materialized='incremental',
    unique_key=['hotel_key','stay_date','room_type_key'],
    incremental_strategy='merge',
    partition_by={'field':'stay_date','data_type':'date','granularity':'month'},
    cluster_by=['hotel_key','room_type_key']
) }}

with nights as (
    select
        rn.hotel_key,
        rn.stay_date,
        rn.room_type_key,
        rn.channel_key,
        rn.amt_room_revenue_eur,
        rn.is_excluded
    from {{ ref('fct_room_night') }} rn
    where rn.is_excluded = false          -- exclusion logique, jamais physique
    {% if is_incremental() %}
      and rn.stay_date >= (select dateadd('day', -90, max(stay_date)) from {{ this }})
    {% endif %}
),
capacity as (
    select hotel_key, room_type_key, stay_date, n_rooms_available
    from {{ ref('fct_inventory_daily') }}
)
select
    n.hotel_key,
    n.stay_date,
    n.room_type_key,

    -- volumes
    count(*)                                            as n_room_nights_sold,
    max(c.n_rooms_available)                            as n_rooms_available,

    -- revenus
    sum(n.amt_room_revenue_eur)                         as amt_room_revenue_eur,

    -- KPI cardinaux du revenue management
    {{ safe_divide('sum(n.amt_room_revenue_eur)', 'count(*)') }}                    as adr_eur,
    {{ safe_divide('count(*)', 'max(c.n_rooms_available)') }}                       as occupancy_rate,
    {{ safe_divide('sum(n.amt_room_revenue_eur)', 'max(c.n_rooms_available)') }}    as revpar_eur,

    count(distinct n.channel_key)                       as n_active_channels,
    current_timestamp                                   as _transformed_at,
    '{{ invocation_id }}'                               as _dbt_invocation_id
from nights n
left join capacity c using (hotel_key, room_type_key, stay_date)
group by 1, 2, 3
```

> Identité de contrôle vérifiée en test dbt : `RevPAR = ADR × taux d'occupation`, à 0,01 € près. Cette égalité est le premier test à écrire, car elle attrape la quasi-totalité des erreurs de jointure sur l'inventaire.

### 2.5 Chargement automatique

| Cible | Mode | Stratégie | Fenêtre de rejeu |
|---|---|---|---|
| Bronze | Append immuable | Écriture Parquet + manifeste, clé d'idempotence | Illimitée |
| Silver | Merge incrémental | `merge` dbt sur clé naturelle, `row_hash` pour ignorer les no-op | 90 jours |
| Gold `dim_*` SCD2 | Snapshot dbt | `dbt snapshot`, stratégie `check` sur les colonnes suivies | Illimitée |
| Gold `fct_*` | Merge ou insert-only | Insert-only pour les faits transactionnels, merge pour les snapshots | 90 jours |
| `fct_price_recommendation` | **Insert-only strict** | Aucun `UPDATE` ni `DELETE` : privilège révoqué au niveau du rôle | Illimitée |
| Postgres depuis Parquet | `COPY` binaire | `COPY ... FROM STDIN (FORMAT binary)` — 5 à 10× plus rapide qu'un `INSERT` par lots | — |
| Marts | Recalcul complet ou incrémental | Complet si < 60 s, sinon incrémental sur 90 jours glissants | — |

**Ordre de chargement imposé** (Airflow le garantit par dépendances) : `dim_date` → autres `dim_*` → `fct_*` → `mart_*` → vues matérialisées → invalidation du cache. Charger un fait avant sa dimension produit des clés orphelines, que le test `relationships` de dbt détecterait — mais après avoir déjà écrit des données incohérentes.

---

## 3. Architecture des bases de données

### 3.1 Les quatre systèmes de stockage et leur raison d'être

```mermaid
flowchart LR
    subgraph OLTP["OLTP — PostgreSQL 16"]
        direction TB
        O1["Utilisateurs, rôles, tenants"]
        O2["Configuration établissements"]
        O3["Overrides de prix saisis"]
        O4["Journal d'audit append-only"]
        O5["Files et états d'exécution"]
    end
    subgraph LAKE["Data Lake — MinIO / S3"]
        direction TB
        K1["Bronze : brut immuable"]
        K2["Silver : nettoyé conformé"]
        K3["Gold : étoile, historique complet"]
        K4["Quarantaine + artefacts ML"]
    end
    subgraph DWH["Data Warehouse"]
        direction TB
        W1["Schéma en étoile<br/>fenêtre chaude 90 j + dims complètes"]
        W2["Vues matérialisées de service"]
    end
    subgraph MARTS["Data Marts"]
        direction TB
        M1["mart_revenue — direction & RM"]
        M2["mart_pricing — moteur & explications"]
        M3["mart_ml_features — entraînement"]
        M4["mart_quality — fiabilité des données"]
    end
    OLTP -->|CDC| LAKE
    LAKE -->|dbt| DWH --> MARTS
    MARTS --> BI["BI · API · Notebooks"]
    LAKE -->|DuckDB, historique long| BI
```

| Système | Charge | Grain | Volume à 3 ans | Justification |
|---|---|---|---|---|
| **OLTP** (PostgreSQL 16) | Écritures unitaires, lectures par clé, transactions ACID | Ligne applicative | 40–80 Go | Le référentiel et les actions humaines exigent des transactions ; le volume reste modeste |
| **Data Lake** (MinIO, Parquet) | Écriture massive séquentielle, lecture analytique | Fichier partitionné | 3–6 To compressés | Seul stockage économiquement viable pour l'historique intégral au grain le plus fin |
| **Data Warehouse** (PostgreSQL, puis colonnaire) | Agrégats, jointures d'étoile | Étoile conformée | 250–600 Go (fenêtre chaude) | Latence requise par les dashboards ; l'historique long reste dans le lac |
| **Data Marts** | Lecture seule, très large, très fréquente | Dénormalisé, pré-agrégé | 20–60 Go | Isole les consommateurs BI du modèle interne : on peut refactoriser Gold sans casser les rapports |

### 3.2 Où va le volume — et pourquoi ce n'est pas là où on l'attend

Le réflexe naturel est de dimensionner sur les réservations. C'est une erreur d'un facteur 100. Avec les hypothèses H1 et H2 :

| Table | Formule | Lignes / jour | Part |
|---|---|---|---|
| `fct_booking_curve` | 500 hôtels × 400 nuits × 8 types × 1 snapshot | **1 600 000** | 28 % |
| `fct_price_recommendation` | 500 × 400 × 8 | **1 600 000** | 28 % |
| `fct_inventory_daily` | 500 × 400 × 8 | **1 600 000** | 28 % |
| `fct_competitor_rate` | 500 × 10 concurrents × 180 nuits | **900 000** | 16 % |
| `fct_room_night` | 500 × ~40 chambres/nuit × 2,5 nuits de LOS | 50 000 | 0,9 % |
| `fct_reservation` | 500 × ~40 réservations | 20 000 | 0,4 % |
| **Total** | | **≈ 5,77 M/jour** | 100 % |

**Ce que cela implique.** 99 % du volume vient de **snapshots périodiques**, pas d'événements métier. Trois conséquences pour la conception :

1. Les snapshots se compressent extrêmement bien (forte redondance jour à jour) : Parquet + zstd atteint un ratio de 12 à 20× là où les faits transactionnels plafonnent à 4×.
2. On peut réduire le volume d'un facteur 5 à 10 en **n'écrivant que les changements** (`row_hash` différent de la veille) pour `fct_inventory_daily`, dont l'inventaire bouge rarement. Nous le faisons pour l'inventaire, mais **pas** pour `fct_booking_curve` : la courbe de réservation exige la série complète, y compris les jours sans mouvement, car « zéro pickup » est une information.
3. À 5,77 M lignes/jour, l'historique 3 ans atteint ≈ 6,3 milliards de lignes. **C'est au-delà du domaine de confort de PostgreSQL pour de l'analytique interactive.** D'où la répartition retenue en §3.6.

### 3.3 Schéma en étoile — modèle Gold

```mermaid
erDiagram
    DIM_DATE          ||--o{ FCT_ROOM_NIGHT : "stay_date_key"
    DIM_HOTEL         ||--o{ FCT_ROOM_NIGHT : "hotel_key"
    DIM_ROOM_TYPE     ||--o{ FCT_ROOM_NIGHT : "room_type_key"
    DIM_RATE_PLAN     ||--o{ FCT_ROOM_NIGHT : "rate_plan_key"
    DIM_CHANNEL       ||--o{ FCT_ROOM_NIGHT : "channel_key"
    DIM_GUEST         ||--o{ FCT_ROOM_NIGHT : "guest_key"
    FCT_RESERVATION   ||--|{ FCT_ROOM_NIGHT : "reservation_key"

    DIM_DATE          ||--o{ FCT_BOOKING_CURVE : "stay_date_key"
    DIM_DATE          ||--o{ FCT_BOOKING_CURVE : "snapshot_date_key"
    DIM_HOTEL         ||--o{ FCT_BOOKING_CURVE : "hotel_key"
    DIM_ROOM_TYPE     ||--o{ FCT_BOOKING_CURVE : "room_type_key"

    DIM_HOTEL         ||--o{ FCT_INVENTORY_DAILY : "hotel_key"
    DIM_ROOM_TYPE     ||--o{ FCT_INVENTORY_DAILY : "room_type_key"
    DIM_DATE          ||--o{ FCT_INVENTORY_DAILY : "stay_date_key"

    DIM_COMPETITOR    ||--o{ FCT_COMPETITOR_RATE : "competitor_key"
    DIM_HOTEL         ||--o{ FCT_COMPETITOR_RATE : "hotel_key"
    DIM_DATE          ||--o{ FCT_COMPETITOR_RATE : "stay_date_key"

    DIM_MODEL_VERSION ||--o{ FCT_PRICE_RECOMMENDATION : "model_version_key"
    DIM_HOTEL         ||--o{ FCT_PRICE_RECOMMENDATION : "hotel_key"
    DIM_ROOM_TYPE     ||--o{ FCT_PRICE_RECOMMENDATION : "room_type_key"
    DIM_DATE          ||--o{ FCT_PRICE_RECOMMENDATION : "stay_date_key"
    FCT_PRICE_RECOMMENDATION ||--o{ FCT_PRICING_OVERRIDE : "recommendation_key"

    DIM_EVENT         ||--o{ BRIDGE_HOTEL_EVENT : "event_key"
    DIM_HOTEL         ||--o{ BRIDGE_HOTEL_EVENT : "hotel_key"

    DIM_DATE {
        int date_key PK "yyyymmdd"
        date full_date
        int year
        int quarter
        int month
        int day_of_month
        int day_of_week
        int iso_week
        boolean is_weekend
        boolean is_public_holiday
        varchar holiday_country_code
        int day_of_year
        int days_to_christmas
        varchar season_northern
        decimal month_sin "cyclique, aligné sur le moteur"
        decimal month_cos "cyclique, aligné sur le moteur"
    }

    DIM_HOTEL {
        bigint hotel_key PK "surrogate"
        varchar hotel_id UK "naturelle"
        varchar hotel_name
        varchar city
        varchar country_code
        varchar timezone_iana
        int n_rooms_total
        int star_rating
        varchar currency_code
        varchar pms_system
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2"
        boolean is_current "SCD2"
        varchar row_hash
    }

    DIM_ROOM_TYPE {
        bigint room_type_key PK
        varchar hotel_id UK
        varchar room_type_source_id UK
        varchar room_type_name
        varchar room_category "snowflake-ready"
        int max_occupancy
        int n_rooms_of_type
        decimal base_price_eur
        decimal prev_base_price_eur "SCD3"
        int prev_n_rooms_of_type "SCD3"
        date prev_values_effective_from "SCD3"
        boolean has_sea_view
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2"
        boolean is_current "SCD2"
        varchar row_hash
    }

    DIM_RATE_PLAN {
        bigint rate_plan_key PK
        varchar hotel_id UK
        varchar rate_plan_source_id UK
        varchar rate_plan_name
        boolean is_refundable
        boolean includes_breakfast
        int min_length_of_stay
        int advance_purchase_days
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2"
        boolean is_current "SCD2"
    }

    DIM_CHANNEL {
        bigint channel_key PK
        varchar channel_code UK
        varchar channel_name "SCD1"
        varchar channel_group "direct/ota/gds/corporate/wholesale"
        decimal commission_rate_pct
        boolean is_direct
    }

    DIM_GUEST {
        bigint guest_key PK
        varchar guest_pseudo_id UK "HMAC-SHA256, jamais le clair"
        varchar country_code
        varchar language_code
        varchar loyalty_tier
        date first_stay_date
        int n_lifetime_stays
        decimal amt_lifetime_value_eur
        varchar rfm_segment
        boolean is_crypto_erased "RGPD art. 17"
        timestamptz valid_from "SCD2"
        timestamptz valid_to "SCD2"
        boolean is_current "SCD2"
    }

    DIM_COMPETITOR {
        bigint competitor_key PK
        varchar competitor_id UK
        varchar competitor_name
        int star_rating
        decimal distance_km
        boolean is_primary_compset
    }

    DIM_EVENT {
        bigint event_key PK
        varchar event_source_id UK
        varchar event_name
        varchar event_category
        date start_date
        date end_date
        int predicted_attendance
        int impact_rank "1-100 PredictHQ"
    }

    DIM_MODEL_VERSION {
        bigint model_version_key PK
        varchar model_run_id UK
        varchar model_name "gradient_boosting_demand"
        varchar model_library "scikit-learn"
        varchar library_version
        varchar git_commit_sha
        jsonb hyperparameters
        int n_train_rows
        int n_segments
        decimal mae_train
        decimal mae_test
        decimal mae_pickup_baseline "référence secteur"
        varchar training_data_hash
        varchar artifact_s3_uri
        timestamptz trained_at
        boolean is_production
    }

    FCT_RESERVATION {
        bigint reservation_key PK
        bigint hotel_key FK
        bigint guest_key FK
        bigint channel_key FK
        bigint rate_plan_key FK
        int booked_date_key FK
        int check_in_date_key FK
        int check_out_date_key FK
        varchar source_booking_id "degenerate dimension"
        varchar status
        int lead_time_days
        int length_of_stay_nights
        int n_adults
        int n_children
        decimal amt_total_eur
        decimal amt_commission_eur
        boolean is_cancelled
        int cancelled_lead_time_days
        boolean is_excluded
        varchar exclusion_reason
    }

    FCT_ROOM_NIGHT {
        bigint room_night_key PK
        bigint reservation_key FK
        bigint hotel_key FK
        bigint room_type_key FK
        bigint rate_plan_key FK
        bigint channel_key FK
        bigint guest_key FK
        int stay_date_key FK
        decimal amt_room_revenue_eur "additif"
        decimal amt_extras_revenue_eur "additif"
        decimal amt_net_revenue_eur "additif"
        int night_index_in_stay
        boolean is_excluded
        varchar exclusion_reason
    }

    FCT_INVENTORY_DAILY {
        bigint hotel_key FK
        bigint room_type_key FK
        int stay_date_key FK
        int n_rooms_available "semi-additif"
        int n_rooms_out_of_order
        int n_rooms_sold
        decimal occupancy_rate "non additif"
        varchar row_hash "écriture sur changement"
    }

    FCT_BOOKING_CURVE {
        bigint hotel_key FK
        bigint room_type_key FK
        int stay_date_key FK
        int snapshot_date_key FK
        int days_before_stay
        int n_rooms_on_the_books "semi-additif"
        int n_rooms_picked_up_1d "additif"
        int n_rooms_picked_up_7d "additif"
        decimal amt_otb_revenue_eur "semi-additif"
        decimal adr_otb_eur "non additif"
        int n_cancellations_1d
    }

    FCT_COMPETITOR_RATE {
        bigint hotel_key FK
        bigint competitor_key FK
        int stay_date_key FK
        int snapshot_date_key FK
        varchar room_category
        decimal amt_rate_eur
        boolean is_sold_out
        decimal price_index_vs_own "non additif"
    }

    FCT_PRICE_RECOMMENDATION {
        bigint recommendation_key PK
        bigint model_version_key FK
        bigint hotel_key FK
        bigint room_type_key FK
        int stay_date_key FK
        int computed_date_key FK
        varchar segment_key "type__mois__semaine|FDS"
        decimal curve_intercept_a
        decimal curve_slope_b "élasticité, négative"
        decimal curve_r2
        int curve_n_obs
        boolean curve_is_reliable "n >= 5"
        decimal amt_price_optimal_eur "−a/(2b) + c/2"
        decimal amt_price_band_low_eur "−1 écart-type"
        decimal amt_price_band_high_eur "+1 écart-type"
        decimal amt_price_capacity_capped_eur
        decimal amt_marginal_cost_eur
        int n_rooms_predicted
        decimal predicted_revenue_eur
        jsonb feature_importances
        varchar anova_top_factor
        decimal anova_top_eta_sq
        varchar recommendation_status "append-only"
    }

    FCT_PRICING_OVERRIDE {
        bigint override_key PK
        bigint recommendation_key FK
        bigint user_key FK
        decimal amt_price_applied_eur
        decimal amt_delta_vs_recommended_eur
        varchar override_reason_code
        text override_comment
        timestamptz created_at
    }

    BRIDGE_HOTEL_EVENT {
        bigint hotel_key FK
        bigint event_key FK
        decimal distance_km
        decimal relevance_score
    }
```

#### Additivité des mesures — la table de vérité à ne jamais perdre de vue

C'est la source d'erreur numéro un des dashboards de revenue management : sommer une moyenne.

| Mesure | Additive dans le temps | Additive entre types de chambre | Règle d'agrégation correcte |
|---|---|---|---|
| `amt_room_revenue_eur` | Oui | Oui | `SUM` |
| `n_room_nights_sold` | Oui | Oui | `SUM` |
| `n_rooms_available` | **Non** (semi-additive) | Oui | `SUM` entre types, **jamais** `SUM` dans le temps |
| `n_rooms_on_the_books` | **Non** (semi-additive) | Oui | Dernier snapshot, ou `SUM` sur une seule date de séjour |
| `adr_eur` | **Non** | **Non** | `SUM(revenue) / SUM(nights)` — jamais `AVG(adr)` |
| `occupancy_rate` | **Non** | **Non** | `SUM(sold) / SUM(available)` |
| `revpar_eur` | **Non** | **Non** | `SUM(revenue) / SUM(available)` |
| `curve_slope_b` (élasticité) | **Non** | **Non** | Moyenne pondérée par `curve_n_obs`, ou ne pas agréger |

Application : dans Superset et Power BI, ces mesures sont définies comme **mesures calculées au niveau du dataset**, jamais comme colonnes agrégeables. Un test dbt vérifie que `mart_revenue__daily` respecte `revpar = adr × occupancy_rate` à 0,01 € près.

### 3.4 Schéma en flocon — variante et arbitrage

L'étoile est le modèle par défaut. Le flocon n'est introduit que sur deux branches, pour des raisons précises.

```mermaid
erDiagram
    DIM_COUNTRY   ||--o{ DIM_CITY : contient
    DIM_CITY      ||--o{ DIM_HOTEL : localise
    DIM_HOTEL     ||--o{ DIM_ROOM_TYPE : possede
    DIM_ROOM_CATEGORY ||--o{ DIM_ROOM_TYPE : classe
    DIM_ROOM_TYPE ||--o{ FCT_ROOM_NIGHT : mesure

    DIM_COUNTRY {
        int country_key PK
        varchar country_code UK
        varchar country_name
        varchar region
        varchar currency_code
        decimal vat_rate_pct
    }
    DIM_CITY {
        int city_key PK
        int country_key FK
        varchar city_name
        int population
        varchar climate_zone
        decimal latitude
        decimal longitude
    }
    DIM_ROOM_CATEGORY {
        int room_category_key PK
        varchar category_code UK
        varchar category_name "Standard/Superior/Suite"
        int tier_rank
        boolean is_premium
    }
```

| Critère | Étoile (retenue par défaut) | Flocon (deux branches seulement) |
|---|---|---|
| Nombre de jointures | 1 par dimension | 2 à 3 |
| Performance de lecture | Meilleure (moins de jointures) | Légèrement dégradée |
| Redondance | Assumée | Éliminée |
| Cohérence des libellés | Risque de divergence | Garantie par la table parente |
| Lisibilité pour l'analyste | Excellente | Moyenne |
| Compatibilité Power BI / Tableau | Native | Nécessite des relations manuelles |

**Les deux branches en flocon, et pourquoi.**
1. `dim_hotel → dim_city → dim_country` : le taux de TVA et la devise sont des attributs **pays** qui changent par décision réglementaire. Les dupliquer sur 1 000 lignes d'établissements garantit une divergence le jour où un taux évolue.
2. `dim_room_type → dim_room_category` : la comparaison inter-établissements exige une catégorie normalisée. « Suite Junior » chez l'un et « Executive » chez l'autre doivent tomber dans le même `tier_rank`, sinon le *price index* concurrentiel n'a aucun sens.

Partout ailleurs, on dénormalise. Un attribut recopié dans une dimension coûte quelques mégaoctets ; une jointure supplémentaire sur un milliard de lignes coûte des secondes à chaque requête de dashboard.

### 3.5 Index, partitionnement, clustering, vues matérialisées

#### Partitionnement (PostgreSQL 16)

```sql
-- sql/warehouse/03_fct_room_night.sql
CREATE TABLE gold.fct_room_night (
    room_night_key      BIGINT GENERATED ALWAYS AS IDENTITY,
    reservation_key     BIGINT       NOT NULL,
    hotel_key           BIGINT       NOT NULL,
    room_type_key       BIGINT       NOT NULL,
    rate_plan_key       BIGINT       NOT NULL,
    channel_key         BIGINT       NOT NULL,
    guest_key           BIGINT,
    stay_date           DATE         NOT NULL,
    stay_date_key       INTEGER      NOT NULL,
    amt_room_revenue_eur    NUMERIC(12,2) NOT NULL CHECK (amt_room_revenue_eur >= 0),
    amt_extras_revenue_eur  NUMERIC(12,2) NOT NULL DEFAULT 0,
    amt_net_revenue_eur     NUMERIC(12,2) NOT NULL,
    night_index_in_stay INTEGER      NOT NULL CHECK (night_index_in_stay >= 1),
    is_excluded         BOOLEAN      NOT NULL DEFAULT FALSE,
    exclusion_reason    TEXT,
    _loaded_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
    _lineage_run_id     UUID         NOT NULL,
    PRIMARY KEY (stay_date, room_night_key)      -- la clé de partition doit être dans la PK
) PARTITION BY RANGE (stay_date);

-- Partitions mensuelles automatisées par pg_partman (4 mois d'avance, rétention 37 mois)
SELECT partman.create_parent(
    p_parent_table  => 'gold.fct_room_night',
    p_control       => 'stay_date',
    p_type          => 'native',
    p_interval      => '1 month',
    p_premake       => 4
);
UPDATE partman.part_config
   SET retention = '37 months',
       retention_keep_table = true,      -- on DÉTACHE, on ne SUPPRIME jamais
       retention_keep_index = false
 WHERE parent_table = 'gold.fct_room_night';
```

**Le point critique** : `retention_keep_table = true`. Les partitions anciennes sont **détachées** puis exportées en Parquet vers le stockage froid, jamais supprimées. C'est le principe du projet appliqué au niveau du moteur de stockage lui-même.

Pour les tables de snapshot très volumineuses, on ajoute un sous-partitionnement par hachage afin de paralléliser les scans et de réduire la taille de chaque partition-feuille :

```sql
CREATE TABLE gold.fct_booking_curve (
    hotel_key BIGINT NOT NULL, room_type_key BIGINT NOT NULL,
    stay_date DATE NOT NULL, snapshot_date DATE NOT NULL,
    days_before_stay INTEGER NOT NULL,
    n_rooms_on_the_books INTEGER NOT NULL,
    n_rooms_picked_up_1d INTEGER NOT NULL DEFAULT 0,
    n_rooms_picked_up_7d INTEGER NOT NULL DEFAULT 0,
    amt_otb_revenue_eur NUMERIC(12,2) NOT NULL DEFAULT 0,
    n_cancellations_1d INTEGER NOT NULL DEFAULT 0,
    _loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (snapshot_date, hotel_key, room_type_key, stay_date)
) PARTITION BY RANGE (snapshot_date);
-- puis, par mois : PARTITION BY HASH (hotel_key) en 8 sous-partitions
```

| Table | Clé de partition | Intervalle | Motif |
|---|---|---|---|
| `fct_room_night` | `stay_date` | Mensuel | Les requêtes filtrent presque toujours sur une fenêtre de séjour |
| `fct_booking_curve` | `snapshot_date` + hash(`hotel_key`) | Mensuel × 8 | Volume dominant ; le hash parallélise et borne la taille des feuilles |
| `fct_inventory_daily` | `stay_date` | Mensuel | Même profil d'accès que `fct_room_night` |
| `fct_competitor_rate` | `snapshot_date` | Mensuel | Analyses toujours « à date de relevé » |
| `fct_price_recommendation` | `computed_date` | Mensuel | L'audit interroge « ce qui a été recommandé le jour J » |
| `audit.event_log` | `created_at` | Mensuel | Croissance linéaire, purge interdite |
| `dim_*` | Aucune | — | Trop petites (< 10 M lignes) ; le partitionnement ne ferait que nuire |

#### Index

```sql
-- Accès dominant : (établissement, fenêtre de séjour) → couvre ~80 % des requêtes
CREATE INDEX idx_frn_hotel_stay_room
    ON gold.fct_room_night (hotel_key, stay_date, room_type_key)
    INCLUDE (amt_room_revenue_eur, amt_net_revenue_eur)
    WHERE is_excluded = false;         -- index partiel : ~7 % de lignes en moins

-- BRIN sur la date : 1 000× plus petit qu'un btree, très efficace car les
-- données arrivent naturellement triées par date de chargement.
CREATE INDEX idx_frn_stay_date_brin
    ON gold.fct_room_night USING BRIN (stay_date) WITH (pages_per_range = 32);

-- Intégrité référentielle du fait vers sa réservation
CREATE INDEX idx_frn_reservation ON gold.fct_room_night (reservation_key);

-- SCD2 : la recherche « version courante » doit être instantanée
CREATE UNIQUE INDEX idx_dim_hotel_current
    ON gold.dim_hotel (hotel_id) WHERE is_current = true;
CREATE INDEX idx_dim_hotel_temporal
    ON gold.dim_hotel (hotel_id, valid_from DESC, valid_to);

-- Recherche dans les importances de variables (jsonb)
CREATE INDEX idx_fpr_features_gin
    ON gold.fct_price_recommendation USING GIN (feature_importances jsonb_path_ops);
```

**Discipline d'indexation.** Un index accélère la lecture et pénalise l'écriture. À 5,77 M insertions/jour, chaque index superflu coûte du temps de chargement mesurable. Règle appliquée : tout index doit être justifié par une requête réelle du dépôt (`sql/` ou modèle dbt), et `pg_stat_user_indexes` est revu tous les mois pour supprimer les index à `idx_scan = 0`.

#### Clustering selon la cible

| Moteur | Mécanisme | Configuration retenue |
|---|---|---|
| PostgreSQL | `CLUSTER` (ponctuel, verrouillant) ou ordre d'insertion naturel | On s'appuie sur l'ordre naturel + BRIN ; `CLUSTER` réservé aux partitions archivées |
| BigQuery | `CLUSTER BY` | `PARTITION BY stay_date, CLUSTER BY hotel_key, room_type_key` |
| Snowflake | Clé de clustering automatique | `CLUSTER BY (stay_date, hotel_key)` — activée seulement au-delà de 1 To (coût de reclustering) |
| Redshift | `DISTKEY` / `SORTKEY` | `DISTKEY(hotel_key)`, `COMPOUND SORTKEY(stay_date, room_type_key)` |
| Parquet (lac) | Partitionnement Hive + ordre intra-fichier | `stay_year=/stay_month=/hotel_bucket=`, tri interne par `hotel_key, stay_date` pour maximiser le *predicate pushdown* |

#### Vues matérialisées

```sql
-- sql/marts/mv_kpi_daily_hotel.sql
CREATE MATERIALIZED VIEW marts.mv_kpi_daily_hotel AS
WITH sold AS (
    SELECT hotel_key, stay_date,
           COUNT(*)                        AS n_room_nights_sold,
           SUM(amt_room_revenue_eur)       AS amt_room_revenue_eur,
           SUM(amt_net_revenue_eur)        AS amt_net_revenue_eur
      FROM gold.fct_room_night
     WHERE is_excluded = false
       AND stay_date >= CURRENT_DATE - INTERVAL '400 days'
     GROUP BY 1, 2
),
avail AS (
    SELECT hotel_key, stay_date,
           SUM(n_rooms_available) AS n_rooms_available   -- additif ENTRE types
      FROM gold.fct_inventory_daily
     WHERE stay_date >= CURRENT_DATE - INTERVAL '400 days'
     GROUP BY 1, 2
)
SELECT
    a.hotel_key,
    a.stay_date,
    COALESCE(s.n_room_nights_sold, 0)                                    AS n_room_nights_sold,
    a.n_rooms_available,
    COALESCE(s.amt_room_revenue_eur, 0)                                  AS amt_room_revenue_eur,
    ROUND(s.amt_room_revenue_eur / NULLIF(s.n_room_nights_sold, 0), 2)   AS adr_eur,
    ROUND(s.n_room_nights_sold::numeric / NULLIF(a.n_rooms_available, 0), 4) AS occupancy_rate,
    ROUND(s.amt_room_revenue_eur / NULLIF(a.n_rooms_available, 0), 2)    AS revpar_eur
  FROM avail a
  LEFT JOIN sold s USING (hotel_key, stay_date);

-- Index UNIQUE obligatoire pour permettre REFRESH ... CONCURRENTLY
CREATE UNIQUE INDEX ON marts.mv_kpi_daily_hotel (hotel_key, stay_date);
```

| Vue matérialisée | Contenu | Rafraîchissement | Gain mesuré (banc de test) |
|---|---|---|---|
| `mv_kpi_daily_hotel` | ADR, occupation, RevPAR par établissement et nuit | Quotidien 05:00, `CONCURRENTLY` | 4 200 ms → 35 ms |
| `mv_pickup_14d` | Pickup à 1/7/14 jours par établissement et nuit | Quotidien 05:10 | 6 800 ms → 60 ms |
| `mv_comp_price_index` | Indice de prix vs compset (MPI/ARI/RGI) | Quotidien 05:20 | 3 100 ms → 40 ms |
| `mv_segment_elasticity` | Élasticité et R² du dernier `model_run` par segment | Après chaque recalcul de prix | 2 400 ms → 25 ms |

`REFRESH MATERIALIZED VIEW CONCURRENTLY` ne verrouille pas les lecteurs — indispensable puisque les revenue managers d'un autre fuseau consultent les dashboards pendant la fenêtre de traitement.

### 3.6 Répartition du stockage et seuils de migration

C'est l'arbitrage le plus important du chapitre, et il découle directement du calcul de volume de §3.2.

| Donnée | PostgreSQL (chaud) | Lac + DuckDB (historique) | Motif |
|---|---|---|---|
| Toutes les `dim_*` | **Intégralité** | Copie | Petites, jointes en permanence |
| `fct_reservation`, `fct_room_night` | **37 mois** | Intégralité | Faible volume (0,4 % du total), forte valeur analytique |
| `fct_booking_curve`, `fct_inventory_daily`, `fct_competitor_rate` | **90 jours** | **Intégralité** | 72 % du volume ; l'historique long ne sert qu'aux analyses saisonnières, tolérantes à quelques secondes de latence |
| `fct_price_recommendation` | **13 mois** | Intégralité | L'audit récent doit être rapide ; l'audit ancien peut être lent |
| `mart_*` et vues matérialisées | **Intégralité** | — | Cible directe des dashboards |
| `audit.event_log` | **13 mois** | Intégralité | Idem |

Volume résultant en PostgreSQL : **≈ 280 Go**, parfaitement tenable pour une instance à 32 vCPU / 128 Go de RAM.

**Seuils déclenchant la migration vers un warehouse colonnaire** — dépasser **un seul** de ces seuils sur deux semaines consécutives déclenche l'ADR de migration :

| Indicateur | Seuil | Mesure |
|---|---|---|
| p95 des requêtes de dashboard | > 3 s | `pg_stat_statements` |
| Durée du `dbt build` quotidien | > 50 min | Métrique Airflow |
| Volume de la fenêtre chaude | > 500 Go | `pg_database_size` |
| Nombre d'établissements | > 400 | `dim_hotel` |
| Concurrence en pointe | > 80 requêtes analytiques simultanées | `pg_stat_activity` |

**Cible de migration recommandée : BigQuery.** Motifs : aucun cluster à dimensionner, tarification à l'octet scanné (le partitionnement et le clustering déjà en place réduisent directement la facture), et adaptateur dbt mature. Le code SQL reste inchangé à condition de respecter la discipline de portabilité de §14.4. Alternatives équivalentes : Snowflake (meilleure isolation des charges, coût supérieur), Redshift (pertinent si l'écosystème est déjà AWS), Azure Synapse (idem sur Azure).

---

## 4. Modélisation des données

### 4.1 Modèle conceptuel (MCD)

Le niveau conceptuel décrit le métier, sans aucune considération technique. Il tient en huit entités et se relit avec un revenue manager sans jargon informatique.

```mermaid
erDiagram
    ETABLISSEMENT  ||--|{ TYPE_DE_CHAMBRE : "propose"
    ETABLISSEMENT  ||--|{ PLAN_TARIFAIRE : "publie"
    CLIENT         ||--o{ RESERVATION : "effectue"
    RESERVATION    }o--|| CANAL : "provient de"
    RESERVATION    }o--|| PLAN_TARIFAIRE : "applique"
    RESERVATION    ||--|{ NUITEE : "se décompose en"
    NUITEE         }o--|| TYPE_DE_CHAMBRE : "consomme"
    NUITEE         }o--|| JOUR : "est datée"
    TYPE_DE_CHAMBRE ||--o{ RECOMMANDATION_PRIX : "est tarifé par"
    JOUR           ||--o{ RECOMMANDATION_PRIX : "concerne"
    RECOMMANDATION_PRIX ||--o| DECISION_MANUELLE : "peut être ajustée par"
    ETABLISSEMENT  }o--o{ CONCURRENT : "est comparé à"
    CONCURRENT     ||--o{ TARIF_CONCURRENT : "affiche"
    ETABLISSEMENT  }o--o{ EVENEMENT : "est influencé par"
    JOUR           ||--o{ TARIF_CONCURRENT : "date"
    JOUR           ||--o{ METEO : "caractérise"
```

**Les cinq questions métier auxquelles ce modèle doit répondre** (critère d'acceptation du MCD) :

1. Combien de chambres vais-je vendre le 14 mars, par type, et à quel prix dois-je les afficher ?
2. Où en est ma courbe de réservation par rapport à l'an dernier à la même distance de la date de séjour ?
3. Suis-je plus cher ou moins cher que mon compset, et cet écart me fait-il gagner ou perdre du RevPAR ?
4. Quand un revenue manager a écarté ma recommandation, avait-il raison ?
5. Quels facteurs pilotent réellement mes revenus — le mois, le type de chambre, le week-end, un événement local ?

La question 4 est celle que la plupart des plateformes de pricing ne savent pas traiter, parce qu'elles écrasent la recommandation par la décision. `fct_price_recommendation` (append-only) + `fct_pricing_override` (référençant la recommandation) permettent de mesurer, a posteriori, qui du modèle ou de l'humain avait raison — et donc d'améliorer les deux.

### 4.2 Modèle logique (MLD)

Passage du conceptuel au relationnel : clés de substitution, résolution des relations plusieurs-à-plusieurs par tables de pont, dimension `dim_date` conformée.

| Entité conceptuelle | Table logique | Type | Clé primaire | Grain (une ligne = ) |
|---|---|---|---|---|
| Jour | `dim_date` | Dimension conformée | `date_key` (INT `yyyymmdd`) | Un jour calendaire |
| Établissement | `dim_hotel` | Dimension SCD2 | `hotel_key` | Une version d'un établissement |
| Type de chambre | `dim_room_type` | Dimension SCD2 + SCD3 | `room_type_key` | Une version d'un type de chambre d'un établissement |
| Plan tarifaire | `dim_rate_plan` | Dimension SCD2 | `rate_plan_key` | Une version d'un plan tarifaire |
| Canal | `dim_channel` | Dimension SCD1 | `channel_key` | Un canal de distribution |
| Client | `dim_guest` | Dimension SCD2, pseudonymisée | `guest_key` | Une version d'un client |
| Concurrent | `dim_competitor` | Dimension | `competitor_key` | Un établissement concurrent |
| Événement | `dim_event` | Dimension | `event_key` | Un événement local |
| Version de modèle | `dim_model_version` | Dimension | `model_version_key` | Une exécution d'entraînement |
| Réservation | `fct_reservation` | Fait transactionnel | `reservation_key` | Une réservation |
| Nuitée | `fct_room_night` | Fait transactionnel | `room_night_key` | Une nuit × une réservation |
| — | `fct_inventory_daily` | Snapshot périodique | (`hotel_key`,`room_type_key`,`stay_date`) | L'inventaire d'un type de chambre pour une nuit |
| — | `fct_booking_curve` | Snapshot périodique | (`hotel_key`,`room_type_key`,`stay_date`,`snapshot_date`) | L'état des réservations à une date d'observation |
| Tarif concurrent | `fct_competitor_rate` | Snapshot périodique | (`hotel_key`,`competitor_key`,`stay_date`,`snapshot_date`,`room_category`) | Un tarif relevé |
| Recommandation | `fct_price_recommendation` | Fait transactionnel append-only | `recommendation_key` | Une recommandation d'un modèle pour une nuit et un type |
| Décision manuelle | `fct_pricing_override` | Fait transactionnel | `override_key` | Un arbitrage humain |
| Établissement ↔ Concurrent | `bridge_hotel_competitor` | Pont | (`hotel_key`,`competitor_key`) | Une appartenance au compset |
| Établissement ↔ Événement | `bridge_hotel_event` | Pont | (`hotel_key`,`event_key`) | Une pertinence d'événement |

#### Règles de clés

| Règle | Détail | Raison |
|---|---|---|
| Clés de substitution partout | `BIGINT GENERATED ALWAYS AS IDENTITY` ou hash déterministe `dbt_utils.generate_surrogate_key` | Découple le modèle des identifiants sources, indispensable au SCD2 (une même clé naturelle a plusieurs `*_key`) |
| Clés naturelles conservées | `hotel_id`, `source_booking_id`, etc. toujours présentes | Traçabilité vers la source, rejeu, dépannage |
| Membres inconnus | Clé `-1` = « Inconnu », `-2` = « Non applicable » dans chaque dimension | Permet un `INNER JOIN` sans perdre de faits ; un `LEFT JOIN` masquerait le problème au lieu de le rendre visible |
| Dimensions dégénérées | `source_booking_id` stocké dans le fait, sans dimension dédiée | Cardinalité = celle du fait ; une dimension serait un doublon inutile |
| Clé de date entière | `INT` au format `yyyymmdd` | Jointure sur entier plus rapide qu'un `DATE`, lisible à l'œil nu en dépannage |
| Pas de clé composite en PK de fait | Une seule colonne de substitution + contrainte `UNIQUE` sur la clé métier | Simplifie les jointures et les références depuis `fct_pricing_override` |

#### Contraintes et cardinalités

| Relation | Cardinalité | Contrainte | Justification métier |
|---|---|---|---|
| `dim_hotel` → `fct_room_night` | 1..1 → 0..n | `FK NOT NULL` | Une nuitée appartient toujours à un établissement |
| `fct_reservation` → `fct_room_night` | 1..1 → 1..n | `FK NOT NULL` | Une réservation a au moins une nuit (contrainte `check_out > check_in`) |
| `dim_guest` → `fct_room_night` | 0..1 → 0..n | `FK NULL autorisé` | Réservation de groupe ou anonymisée : le client peut être inconnu |
| `dim_rate_plan` → `fct_room_night` | 1..1 → 0..n | `FK NOT NULL`, défaut `-1` | Souvent absent en direct → membre « Inconnu » plutôt que `NULL` |
| `fct_price_recommendation` → `fct_pricing_override` | 1..1 → 0..1 | `FK NOT NULL` | Un override porte toujours sur une recommandation identifiée |
| `dim_hotel` ↔ `dim_competitor` | 0..n ↔ 0..n | Pont | Un concurrent peut appartenir à plusieurs compsets |
| `dim_model_version` → `fct_price_recommendation` | 1..1 → 1..n | `FK NOT NULL` | Toute recommandation est attribuable à une version de modèle — condition de l'explicabilité |

**Position sur les clés étrangères dans les tables de faits.** Elles sont **activées** en développement et en pré-production, et **désactivées** en production sur les tables de snapshot à fort volume (`NOT VALID` puis validation asynchrone). Motif : la vérification d'intégrité coûte 15 à 25 % du temps d'insertion sur 1,6 M lignes. La garantie est alors assurée en amont par les tests `relationships` de dbt, qui échouent le pipeline avant publication. C'est un arbitrage explicite entre coût d'insertion et détection tardive ; il n'est acceptable que **parce que** la porte de qualité existe.

### 4.3 Modèle physique (MPD) — DDL de référence

```sql
-- sql/warehouse/01_dim_date.sql
CREATE TABLE gold.dim_date (
    date_key            INTEGER     PRIMARY KEY,            -- yyyymmdd
    full_date           DATE        NOT NULL UNIQUE,
    year                SMALLINT    NOT NULL,
    quarter             SMALLINT    NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month               SMALLINT    NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name          TEXT        NOT NULL,
    day_of_month        SMALLINT    NOT NULL CHECK (day_of_month BETWEEN 1 AND 31),
    day_of_week         SMALLINT    NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),  -- 0 = lundi
    day_of_year         SMALLINT    NOT NULL,
    iso_week            SMALLINT    NOT NULL CHECK (iso_week BETWEEN 1 AND 53),
    is_weekend          BOOLEAN     NOT NULL,
    is_public_holiday   BOOLEAN     NOT NULL DEFAULT FALSE,
    holiday_name        TEXT,
    holiday_country_code CHAR(2),
    season_northern     TEXT        NOT NULL CHECK (season_northern IN ('winter','spring','summer','autumn')),
    days_to_christmas   SMALLINT    NOT NULL,
    -- Variables cycliques PRÉ-CALCULÉES, alignées exactement sur
    -- hotel_pricing_engine/models/forecast.py::build_features.
    -- Elles sont calculées ici pour garantir que l'entraînement et le service
    -- utilisent une définition identique (pas de dérive train/serve).
    month_sin           NUMERIC(10,8) NOT NULL,   -- sin(2π·month/12)
    month_cos           NUMERIC(10,8) NOT NULL,   -- cos(2π·month/12)
    dow_sin             NUMERIC(10,8) NOT NULL,
    dow_cos             NUMERIC(10,8) NOT NULL
);
COMMENT ON COLUMN gold.dim_date.day_of_week IS
    '0 = lundi … 6 = dimanche, aligné sur pandas Series.dt.dayofweek';
COMMENT ON COLUMN gold.dim_date.month_sin IS
    'sin(2*pi*month/12) — DOIT rester identique à build_features() du moteur, sinon dérive train/serve';
```

```sql
-- sql/warehouse/02_dim_room_type.sql  (SCD2 + SCD3 combinés)
CREATE TABLE gold.dim_room_type (
    room_type_key       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- clés naturelles
    hotel_id            TEXT        NOT NULL,
    room_type_source_id TEXT        NOT NULL,
    -- attributs
    room_type_name      TEXT        NOT NULL,
    room_category_key   INTEGER     NOT NULL REFERENCES gold.dim_room_category,
    max_occupancy       SMALLINT    NOT NULL CHECK (max_occupancy BETWEEN 1 AND 12),
    n_rooms_of_type     SMALLINT    NOT NULL CHECK (n_rooms_of_type >= 0),
    base_price_eur      NUMERIC(10,2) CHECK (base_price_eur >= 0),
    marginal_cost_eur   NUMERIC(10,2) NOT NULL DEFAULT 0
        CHECK (marginal_cost_eur >= 0),        -- ménage + consommables, cf. §9.4
    has_sea_view        BOOLEAN     NOT NULL DEFAULT FALSE,
    -- SCD Type 3 : valeur précédente conservée en colonne, pour comparaison directe
    prev_base_price_eur         NUMERIC(10,2),
    prev_n_rooms_of_type        SMALLINT,
    prev_values_effective_from  DATE,
    -- SCD Type 2 : versionnement complet
    valid_from          TIMESTAMPTZ NOT NULL,
    valid_to            TIMESTAMPTZ NOT NULL DEFAULT '9999-12-31 00:00:00+00',
    is_current          BOOLEAN     NOT NULL,
    scd_version         SMALLINT    NOT NULL DEFAULT 1,
    row_hash            TEXT        NOT NULL,
    _loaded_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT chk_scd_window CHECK (valid_to > valid_from),
    CONSTRAINT chk_current_flag CHECK (
        (is_current = TRUE  AND valid_to = '9999-12-31 00:00:00+00') OR
        (is_current = FALSE AND valid_to < '9999-12-31 00:00:00+00')
    )
);

-- Une seule version courante par clé naturelle : garde-fou contre le bug SCD2 classique
CREATE UNIQUE INDEX uq_dim_room_type_current
    ON gold.dim_room_type (hotel_id, room_type_source_id) WHERE is_current;

-- Aucun recouvrement temporel entre versions (nécessite btree_gist)
ALTER TABLE gold.dim_room_type ADD CONSTRAINT no_overlapping_versions
    EXCLUDE USING gist (
        hotel_id WITH =, room_type_source_id WITH =,
        tstzrange(valid_from, valid_to) WITH &&
    );
```

La contrainte `EXCLUDE USING gist` est le point qui distingue un SCD2 fiable d'un SCD2 approximatif : elle rend **structurellement impossible** l'existence de deux versions valides au même instant. C'est le bug le plus fréquent et le plus difficile à diagnostiquer des entrepôts historisés, car il ne se manifeste que par des doublons silencieux dans les jointures de faits.

### 4.4 Historisation et Slowly Changing Dimensions

#### Choix du type par dimension

| Dimension / attribut | Type SCD | Raison |
|---|---|---|
| `dim_channel.channel_name` | **1** (écrasement) | Renommage cosmétique ; personne ne veut voir l'ancien libellé dans un rapport |
| `dim_channel.commission_rate_pct` | **2** | Change la marge nette : un rapport historique doit utiliser le taux de l'époque |
| `dim_hotel.hotel_name`, `star_rating`, `n_rooms_total` | **2** | Une rénovation modifiant la capacité change l'interprétation de l'occupation historique |
| `dim_hotel.timezone_iana` | **2** | Un changement de fuseau décale les frontières de nuitée |
| `dim_room_type.n_rooms_of_type`, `max_occupancy` | **2** | Attribut structurant du calcul d'occupation |
| `dim_room_type.base_price_eur` | **2 + 3** | Type 2 pour l'audit complet, Type 3 pour la question fréquente « quel était le prix avant ? » sans auto-jointure |
| `dim_rate_plan.*` | **2** | Les conditions d'annulation déterminent le risque : indispensable de savoir lesquelles s'appliquaient |
| `dim_guest.loyalty_tier`, `rfm_segment` | **2** | La progression du segment est en elle-même l'objet d'analyse |
| `dim_guest.country_code` | **1** | Correction de qualité de données, pas un changement de réalité |
| `dim_competitor.is_primary_compset` | **2** | La composition du compset conditionne l'interprétation du price index |

#### SCD Type 1 — écrasement

```sql
-- Correction en place. Une entrée d'audit est écrite : l'écrasement dans la dimension
-- n'exempte pas de la trace, sinon le principe du projet serait violé.
UPDATE gold.dim_channel
   SET channel_name = 'Booking.com (Partner)', _updated_at = now()
 WHERE channel_code = 'booking_com';

INSERT INTO audit.event_log (action, reason, row_ref, extra)
VALUES ('scd1_overwrite', 'libellé commercial mis à jour', 'dim_channel:booking_com',
        jsonb_build_object('before','Booking.com','after','Booking.com (Partner)'));
```

#### SCD Type 2 — versionnement complet, via `dbt snapshot`

```sql
-- dbt/snapshots/snap_room_type.sql
{% snapshot snap_room_type %}
{{ config(
    target_schema='snapshots',
    unique_key="hotel_id || '|' || room_type_source_id",
    strategy='check',
    check_cols=['room_type_name','room_category_key','max_occupancy',
                'n_rooms_of_type','base_price_eur','marginal_cost_eur','has_sea_view'],
    invalidate_hard_deletes=True
) }}
select
    hotel_id, room_type_source_id, room_type_name, room_category_key,
    max_occupancy, n_rooms_of_type, base_price_eur, marginal_cost_eur, has_sea_view
from {{ ref('int_room_types__conformed') }}
{% endsnapshot %}
```

> `strategy='check'` plutôt que `timestamp` parce que la majorité des PMS n'expose pas de `updated_at` fiable sur le référentiel des chambres. `invalidate_hard_deletes=True` ferme la version courante quand un type de chambre disparaît de la source — sans supprimer la ligne.

Jointure correcte d'un fait vers une dimension SCD2 — **la jointure doit être temporelle**, pas sur `is_current` :

```sql
-- ✅ CORRECT : attribut tel qu'il était au moment du séjour
SELECT rn.stay_date, rt.room_type_name, rt.n_rooms_of_type, rn.amt_room_revenue_eur
  FROM gold.fct_room_night rn
  JOIN gold.dim_room_type rt
    ON rt.room_type_key = rn.room_type_key   -- la clé de substitution PORTE la version
 WHERE rn.stay_date BETWEEN '2025-01-01' AND '2025-12-31';

-- ✅ CORRECT si l'on part de la clé naturelle (rattrapage / rejeu)
SELECT rn.stay_date, rt.room_type_name
  FROM gold.fct_room_night rn
  JOIN gold.dim_room_type rt
    ON rt.hotel_id = rn.hotel_id
   AND rt.room_type_source_id = rn.room_type_source_id
   AND rn.stay_date >= rt.valid_from::date
   AND rn.stay_date <  rt.valid_to::date;

-- ❌ FAUX : réécrit l'histoire avec les attributs d'aujourd'hui
SELECT rn.stay_date, rt.room_type_name
  FROM gold.fct_room_night rn
  JOIN gold.dim_room_type rt USING (hotel_id, room_type_source_id)
 WHERE rt.is_current = TRUE;
```

L'erreur du troisième exemple est insidieuse : elle produit un résultat plausible, sans erreur, et fausse tous les taux d'occupation historiques dès qu'un établissement a été rénové. C'est pour cette raison que **la résolution de la clé de substitution est faite une fois, dans dbt, au chargement du fait**, et que les analystes ne joignent jamais sur les clés naturelles.

#### SCD Type 3 — colonne de valeur précédente

```sql
-- Alimenté par le même modèle dbt que le SCD2 : la valeur précédente est
-- dupliquée en colonne pour éviter une auto-jointure sur une question fréquente.
UPDATE gold.dim_room_type tgt
   SET prev_base_price_eur = src.old_price,
       prev_n_rooms_of_type = src.old_rooms,
       prev_values_effective_from = src.changed_on
  FROM (
      SELECT hotel_id, room_type_source_id,
             lag(base_price_eur)  OVER w AS old_price,
             lag(n_rooms_of_type) OVER w AS old_rooms,
             valid_from::date               AS changed_on,
             is_current
        FROM gold.dim_room_type
      WINDOW w AS (PARTITION BY hotel_id, room_type_source_id ORDER BY valid_from)
  ) src
 WHERE tgt.hotel_id = src.hotel_id
   AND tgt.room_type_source_id = src.room_type_source_id
   AND tgt.is_current AND src.is_current;
```

| Type | Coût de stockage | Complexité de requête | Profondeur d'historique | À utiliser quand |
|---|---|---|---|---|
| 1 | Nul | Minimale | Aucune | La valeur antérieure n'a aucun sens métier (faute de frappe, libellé) |
| 2 | Élevé (× nombre de versions) | Élevée (jointure temporelle obligatoire) | Complète | L'attribut change l'interprétation d'un fait passé |
| 3 | Faible (2 colonnes) | Minimale | Une seule version antérieure | Question fréquente « avant / après » et une seule étape suffit |

**Ce que nous faisons ici : 2 **et** 3 sur les mêmes attributs.** Le Type 2 assure l'auditabilité intégrale ; le Type 3 évite qu'un analyste écrive une auto-jointure fenêtrée pour répondre à « de combien le prix de base a-t-il bougé ? ». Redondance assumée, pour quelques kilo-octets.

---

## 5. API Data

### 5.1 Principes

| Principe | Application |
|---|---|
| Versionnement dans l'URL | `/api/v1/...` — une v2 coexiste avec la v1 pendant au moins six mois |
| Lecture séparée de l'écriture | Les `GET` frappent les marts en lecture seule via un pool dédié ; les mutations passent par le pool primaire |
| Aucun calcul lourd en synchrone | Un recalcul de modèle renvoie `202 Accepted` + `task_id`, jamais une réponse bloquante |
| Pagination par curseur par défaut | `OFFSET` interdit au-delà de 10 000 lignes (dégradation quadratique) |
| Erreurs normalisées | RFC 9457 (`application/problem+json`) partout |
| Idempotence des écritures | En-tête `Idempotency-Key` obligatoire sur `POST`/`PATCH` |
| Observabilité par défaut | `X-Request-ID` propagé, log structuré JSON, trace OpenTelemetry |

### 5.2 Surface d'API

| Méthode | Chemin | Rôle requis | Description |
|---|---|---|---|
| `GET` | `/health` | — | Vivacité (aucune dépendance testée) |
| `GET` | `/health/ready` | — | Disponibilité (Postgres, Redis, RabbitMQ testés) |
| `GET` | `/metrics` | interne | Exposition Prometheus |
| `POST` | `/api/v1/auth/token` | — | OAuth2 password grant → paire de jetons |
| `POST` | `/api/v1/auth/refresh` | — | Rotation du jeton de rafraîchissement |
| `POST` | `/api/v1/auth/revoke` | authentifié | Révocation (liste de refus Redis) |
| `GET` | `/api/v1/hotels` | `analyst` | Établissements accessibles au porteur du jeton |
| `GET` | `/api/v1/hotels/{hotel_id}/kpi` | `analyst` | ADR, occupation, RevPAR sur une période |
| `GET` | `/api/v1/hotels/{hotel_id}/booking-curve` | `analyst` | Courbe de réservation et pickup |
| `GET` | `/api/v1/hotels/{hotel_id}/recommendations` | `revenue_manager` | Recommandations de prix (dernier `model_run` par défaut) |
| `GET` | `/api/v1/recommendations/{recommendation_key}/explain` | `revenue_manager` | Courbe, élasticité, importances, ANOVA, données ayant servi |
| `POST` | `/api/v1/recommendations/{recommendation_key}/override` | `revenue_manager` | Enregistrer un arbitrage humain motivé |
| `GET` | `/api/v1/hotels/{hotel_id}/competitors/rates` | `analyst` | Tarifs du compset et indice de prix |
| `POST` | `/api/v1/analyze` | `analyst` | Analyse ad hoc d'un fichier (compatibilité avec l'API du moteur existant) |
| `POST` | `/api/v1/pipelines/{dag_id}/trigger` | `admin` | Déclencher un DAG (→ `202`) |
| `GET` | `/api/v1/tasks/{task_id}` | authentifié | État d'une tâche asynchrone |
| `GET` | `/api/v1/quality/runs` | `analyst` | Historique des scores de qualité |
| `GET` | `/api/v1/models` | `revenue_manager` | Versions de modèle, MAE, statut production |
| `GET` | `/api/v1/audit/events` | `auditor` | Journal d'audit (lecture seule, filtrable) |

### 5.3 Authentification et autorisation

```mermaid
sequenceDiagram
    participant C as Client (Next.js / Agent)
    participant N as Nginx
    participant A as FastAPI
    participant R as Redis
    participant P as PostgreSQL

    C->>N: POST /api/v1/auth/token (username, password)
    N->>A: transmission (rate limit 5 req/min/IP sur /auth)
    A->>P: SELECT user WHERE email = ?
    A->>A: argon2id.verify(password, hash)
    A->>A: forger access JWT RS256 (exp 15 min, scopes, hotel_ids)
    A->>A: forger refresh JWT (exp 30 j, jti, rotation unique)
    A->>R: SETEX refresh:{jti} 30j actif
    A-->>C: {access_token, refresh_token, expires_in: 900}

    C->>A: GET /api/v1/hotels/H1/kpi (Bearer access)
    A->>A: vérifier signature (clé publique en cache), exp, aud, iss
    A->>R: GET denylist:{jti}  (révocation immédiate)
    A->>A: vérifier scope "kpi:read" ET H1 ∈ claim hotel_ids
    A->>P: requête bornée par le tenant (RLS activée)
    A-->>C: 200 + Cache-Control: private, max-age=60
```

| Élément | Décision | Justification |
|---|---|---|
| Algorithme JWT | **RS256** (asymétrique) | Les services de lecture vérifient avec la clé publique sans détenir le secret de signature |
| Durée du jeton d'accès | 15 min | Compromis entre exposition en cas de fuite et charge de rafraîchissement |
| Jeton de rafraîchissement | 30 j, **rotation à usage unique**, détection de rejeu | Un jeton réutilisé invalide toute la famille : signature d'un vol |
| Hachage des mots de passe | **argon2id** (`m=64 Mio, t=3, p=4`) | Résistant au GPU, recommandation OWASP 2024 ; bcrypt tolérable, jamais SHA nu |
| OAuth2 | Authorization Code + **PKCE** pour l'application web ; Client Credentials pour l'agent Claude et les intégrations | PKCE élimine l'interception du code ; pas de secret embarqué côté navigateur |
| Stockage côté client | Jeton d'accès **en mémoire**, rafraîchissement en cookie `HttpOnly; Secure; SameSite=Strict` | Un `localStorage` est lisible par toute injection XSS |
| Cloisonnement des données | Claim `hotel_ids` + **Row-Level Security PostgreSQL** | Défense en profondeur : même une requête mal écrite ne peut pas franchir la frontière de locataire |

```sql
-- Le filtrage par locataire est appliqué par la base, pas seulement par le code applicatif.
ALTER TABLE gold.fct_room_night ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON gold.fct_room_night
    FOR SELECT TO api_reader
    USING (hotel_key = ANY (
        string_to_array(current_setting('app.hotel_keys', true), ',')::bigint[]
    ));
-- L'API exécute SET LOCAL app.hotel_keys = '...' au début de chaque transaction.
```

### 5.4 Pagination, filtres, tri

```python
# api/v1/schemas/common.py
class CursorPage(BaseModel, Generic[T]):
    """Pagination par curseur (keyset). OFFSET n'est PAS proposé au-delà de
    10 000 lignes : son coût est quadratique — la base doit lire puis jeter
    les N premières lignes à chaque page. Sur fct_booking_curve
    (1,6 M lignes/jour), la page 500 en OFFSET prend plusieurs secondes,
    contre ~10 ms en keyset.
    """
    items: list[T]
    next_cursor: str | None = Field(None, description="Opaque base64url ; absent = fin")
    has_more: bool
    page_size: int = Field(ge=1, le=1000)
    total_count: int | None = Field(
        None,
        description="Fourni uniquement si count_total=true ; coûteux au-delà de 10 M lignes",
    )


class SortSpec(BaseModel):
    """Tri validé contre une liste blanche : jamais d'interpolation de nom de
    colonne issue de l'utilisateur dans du SQL."""
    field: str
    direction: Literal["asc", "desc"] = "asc"

    @field_validator("field")
    @classmethod
    def must_be_sortable(cls, v: str) -> str:
        if v not in SORTABLE_FIELDS:
            raise ValueError(f"Champ non triable : {v}. Autorisés : {sorted(SORTABLE_FIELDS)}")
        return v
```

Filtres exposés (tous optionnels, combinables en `AND`) :

| Paramètre | Type | Exemple | Note |
|---|---|---|---|
| `stay_date_from` / `stay_date_to` | `date` | `2026-03-01` | Fenêtre bornée à 400 jours ; au-delà → `422` |
| `room_type_ids` | `list[str]` | `?room_type_ids=DBL-SV&room_type_ids=STD` | Répétition du paramètre, pas de CSV |
| `channel_groups` | `list[enum]` | `direct,ota` | Valeurs contrôlées |
| `min_occupancy` / `max_occupancy` | `float` 0–1 | `0.75` | |
| `only_reliable_segments` | `bool` | `true` | Filtre `curve_is_reliable` (n ≥ 5) |
| `model_run_id` | `str` | `run_2026-03-14T04:00Z` | Défaut : dernier modèle de production |
| `sort` | `str` | `-revpar_eur,stay_date` | Préfixe `-` = décroissant |
| `page_size` | `int` 1–1000 | `200` | Défaut 100 |
| `cursor` | `str` | opaque | |
| `count_total` | `bool` | `false` | Défaut `false` — un `COUNT(*)` exact coûte un scan complet |

### 5.5 Gestion des erreurs — RFC 9457

```python
# api/middleware/errors.py
class ProblemDetail(BaseModel):
    type: str                      # URI stable documentant la classe d'erreur
    title: str
    status: int
    detail: str
    instance: str                  # chemin de la requête
    request_id: str
    errors: list[dict] | None = None   # détail champ par champ (validation)


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        media_type="application/problem+json",
        content=ProblemDetail(
            type="https://docs.dataplatform.io/errors/validation-failed",
            title="Échec de validation de la requête",
            status=422,
            detail="Un ou plusieurs paramètres sont invalides.",
            instance=str(request.url.path),
            request_id=request.state.request_id,
            errors=[
                {"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"], "type": e["type"]}
                for e in exc.errors()
            ],
        ).model_dump(),
    )
```

| Statut | Type d'erreur | Quand | Corps |
|---|---|---|---|
| `400` | `malformed-request` | JSON illisible, en-tête manquant | ProblemDetail |
| `401` | `unauthenticated` | Jeton absent, expiré ou invalide | ProblemDetail + `WWW-Authenticate` |
| `403` | `forbidden` | Authentifié mais scope ou établissement non autorisé | ProblemDetail **sans révéler si la ressource existe** |
| `404` | `not-found` | Ressource inexistante *ou* hors périmètre du locataire | Identique à `403` en contenu, pour ne pas fuiter l'existence |
| `409` | `conflict` | Rejeu d'`Idempotency-Key` avec un corps différent | ProblemDetail |
| `422` | `validation-failed` | Sémantique invalide (fenêtre > 400 j, tri interdit) | ProblemDetail + `errors[]` |
| `429` | `rate-limited` | Quota dépassé | + `Retry-After`, `X-RateLimit-Remaining` |
| `500` | `internal-error` | Bug non anticipé | **Aucune trace d'exécution exposée**, `request_id` uniquement |
| `503` | `dependency-unavailable` | Postgres ou Redis indisponible | + `Retry-After` |
| `504` | `query-timeout` | `statement_timeout` atteint (30 s) | Suggestion de réduire la fenêtre |

Décision notable : **`403` et `404` renvoient un corps identique.** Distinguer les deux permettrait d'énumérer les identifiants d'établissements d'autres locataires — une fuite classique et discrète.

### 5.6 Journalisation structurée

```python
# app/core/logging.py
def configure_logging(env: str) -> None:
    """Logs JSON en une ligne, corrélés à la trace OpenTelemetry.

    Champs interdits dans les logs : mot de passe, jeton, e-mail, nom de client,
    numéro de carte. Un processeur de rédaction les remplace par '***' avant
    émission — la discipline humaine ne suffit pas.
    """
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            add_trace_context,          # trace_id / span_id OpenTelemetry
            redact_sensitive_fields,    # liste de refus + motifs regex
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.DEBUG if env == "dev" else logging.INFO
        ),
        cache_logger_on_first_use=True,
    )
```

```json
{"timestamp":"2026-03-14T09:12:44.918Z","level":"info","event":"http_request_completed",
 "request_id":"01HQZ...","trace_id":"4bf92f...","span_id":"00f067...",
 "method":"GET","path":"/api/v1/hotels/H1/recommendations","status":200,
 "duration_ms":38.4,"user_key":9182,"hotel_keys":[1],"n_rows":384,
 "cache":"hit","model_run_id":"run_2026-03-14T04:00Z"}
```

---

## 6. Automatisation

### 6.1 Répartition des trois outils

| Outil | Périmètre | Ne fait pas |
|---|---|---|
| **Apache Airflow** | Tout ce qui touche aux données : ingestion, qualité, dbt, ML, rapports | Build, test, déploiement du code |
| **GitHub Actions** | Tout ce qui touche au code : lint, tests, image, migrations, déploiement | Orchestration de données (pas de backfill, pas de dépendances de tâches) |
| **Cron** (systemd timers) | Maintenance système hors Airflow : rotation de sauvegardes, `VACUUM`, renouvellement TLS | Toute logique métier |

La frontière est nette : si l'échec doit être **rejoué avec une date d'exécution logique**, c'est Airflow. Sinon, c'est Actions ou cron.

### 6.2 Graphe des DAGs

```mermaid
flowchart TB
    subgraph H["Horaire"]
        WHK["pms_webhook_flush_hourly<br/>*/60 · micro-batches → Bronze"]
        RSH["rate_shop_ingest_hourly<br/>0 * * * * · fenêtre 180 nuits"]
    end
    subgraph D["Quotidien — chemin critique"]
        I1["pms_ingest_daily<br/>02:00"]
        I2["events_weather_ingest_daily<br/>02:15"]
        Q1["quality_gate_bronze<br/>02:30 · BLOQUANT"]
        T1["dbt_build_warehouse<br/>03:00"]
        Q2["quality_gate_gold<br/>03:45 · BLOQUANT"]
        M1["pricing_recompute_daily<br/>04:00"]
        S1["refresh_serving_layer<br/>05:00"]
        R1["reporting_daily<br/>06:00"]
    end
    subgraph W["Hebdomadaire / mensuel"]
        MW["model_retrain_weekly<br/>lun 01:00"]
        AW["analytics_rfm_abc_weekly<br/>lun 06:00"]
        BW["backup_verify_weekly<br/>dim 03:00 · restauration réelle"]
        PM["partition_maintenance_monthly<br/>1er 02:00"]
        DM["drift_report_monthly<br/>1er 07:00"]
    end
    WHK --> Q1
    RSH --> Q1
    I1 --> Q1
    I2 --> Q1
    Q1 -->|OK| T1 -->|OK| Q2 -->|OK| M1 --> S1 --> R1
    Q1 -->|ÉCHEC| AL["Alerte + arrêt<br/>Slack + PagerDuty"]
    Q2 -->|ÉCHEC| AL
    T1 --> AW
    MW --> M1
    MW --> DM
```

### 6.3 Inventaire des DAGs

| DAG | Planification | SLA | Comportement en cas d'échec |
|---|---|---|---|
| `pms_ingest_daily` | `0 2 * * *` | 35 min | 3 retries (backoff exponentiel) ; les sources sont indépendantes, un PMS en panne ne bloque pas les autres |
| `events_weather_ingest_daily` | `15 2 * * *` | 10 min | Non bloquant : variables auxiliaires, le pipeline continue sans |
| `rate_shop_ingest_hourly` | `0 * * * *` | 8 min | Non bloquant ; `latest_only` pour éviter l'empilement au redémarrage |
| `pms_webhook_flush_hourly` | `*/60 * * * *` | 5 min | Les messages restent dans RabbitMQ (quorum queue), aucune perte |
| `quality_gate_bronze` | Après ingestion | 10 min | **Bloquant** si score < 0,80 |
| `dbt_build_warehouse` | `0 3 * * *` | 50 min | 1 retry ; `dbt build --select state:modified+` limite le recalcul |
| `quality_gate_gold` | Après dbt | 10 min | **Bloquant** si un test `error` échoue |
| `pricing_recompute_daily` | `0 4 * * *` | 30 min | 2 retries ; les recommandations de la veille restent servies (dégradation gracieuse) |
| `refresh_serving_layer` | `0 5 * * *` | 15 min | 3 retries ; le cache précédent reste servi |
| `reporting_daily` | `0 6 * * *` | 20 min | 2 retries ; notification d'échec aux destinataires |
| `model_retrain_weekly` | `0 1 * * 1` | 2 h | Le modèle en production n'est **jamais** remplacé automatiquement (§9.5) |
| `analytics_rfm_abc_weekly` | `0 6 * * 1` | 45 min | Non bloquant |
| `backup_verify_weekly` | `0 3 * * 0` | 3 h | **Alerte critique** : une sauvegarde non restaurée n'est pas une sauvegarde |
| `partition_maintenance_monthly` | `0 2 1 * *` | 1 h | Création des partitions à venir, détachement + export Parquet des anciennes |
| `drift_report_monthly` | `0 7 1 * *` | 30 min | Rapport de dérive données et concept |

### 6.4 Anatomie d'un DAG

```python
# dags/ingestion/pms_ingest_daily.py
from airflow.decorators import dag, task
from airflow.models.baseoperator import chain
from airflow.operators.empty import EmptyOperator
import pendulum

DEFAULT_ARGS = {
    "owner": "data-platform",
    "retries": 3,
    "retry_delay": pendulum.duration(minutes=5),
    "retry_exponential_backoff": True,
    "max_retry_delay": pendulum.duration(minutes=30),
    "email_on_failure": False,        # l'alerting passe par le callback, pas par SMTP
    "on_failure_callback": alert_slack_and_pagerduty,
}

@dag(
    dag_id="pms_ingest_daily",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,                    # backfill explicite uniquement
    max_active_runs=1,                # jamais deux ingestions concurrentes
    default_args=DEFAULT_ARGS,
    sla_miss_callback=notify_sla_breach,
    tags=["ingestion", "bronze", "critical-path"],
    doc_md=__doc__,
)
def pms_ingest_daily():
    start = EmptyOperator(task_id="start")

    @task(task_id="extract_pms", max_active_tis_per_dag=4,
          execution_timeout=pendulum.duration(minutes=35))
    def extract_pms(pms_system: str, **ctx) -> dict:
        """Une tâche mappée par système PMS. Le partitionnement par système
        isole les pannes : un Cloudbeds indisponible n'empêche pas Mews."""
        extractor = build_extractor(pms_system)
        stats = asyncio.run(extractor.run(run_id=ctx["run_id"]))
        # Métriques poussées vers Prometheus pushgateway pour l'alerting
        push_metrics(source=pms_system, **stats.as_dict())
        return stats.as_dict()

    @task(task_id="assert_freshness")
    def assert_freshness(all_stats: list[dict]) -> None:
        """Un extracteur qui réussit en ramenant zéro ligne est un échec
        silencieux — le cas le plus dangereux, car aucune alerte ne se
        déclenche et les dashboards affichent simplement des chiffres plats."""
        for s in all_stats:
            if s["n_valid"] == 0:
                raise AirflowFailException(
                    f"{s['source']} : 0 ligne valide ingérée. "
                    "Vérifier les identifiants, le curseur et le format de réponse."
                )
            if s["n_quarantined"] / max(s["n_valid"] + s["n_quarantined"], 1) > 0.05:
                raise AirflowFailException(
                    f"{s['source']} : {s['n_quarantined']} lignes en quarantaine "
                    f"(> 5 %). Le contrat a probablement changé côté source."
                )

    stats = extract_pms.expand(pms_system=["mews", "cloudbeds", "opera"])
    chain(start, stats, assert_freshness(stats))

pms_ingest_daily()
```

> Le test `n_valid == 0` mérite d'être souligné. Une extraction qui retourne HTTP 200 avec une liste vide — identifiants expirés, curseur corrompu, filtre trop restrictif — est le mode de défaillance le plus coûteux d'un pipeline, parce qu'il ne produit **aucune erreur**. Les dashboards se figent et personne ne s'en aperçoit avant plusieurs jours.

### 6.5 Vérification qualité — la porte bloquante

```python
# pipelines/quality/gate.py
QUALITY_RULES: list[QualityRule] = [
    FreshnessRule(table="bronze.pms_bookings", max_age_hours=26, weight=0.25, blocking=True),
    VolumeRule(table="bronze.pms_bookings", method="mad", z_threshold=4.0,
               lookback_days=28, weight=0.20, blocking=True),
    UniquenessRule(table="silver.bookings", keys=["source_system", "source_booking_id"],
                   max_dup_pct=0.0, weight=0.20, blocking=True),
    NullRateRule(table="silver.bookings", column="amt_total_eur",
                 max_null_pct=0.02, weight=0.15, blocking=True),
    ReferentialRule(fact="gold.fct_room_night", dim="gold.dim_room_type",
                    key="room_type_key", max_orphan_pct=0.0, weight=0.10, blocking=True),
    DistributionRule(table="gold.mart_revenue__daily", column="adr_eur",
                     test="ks_2samp", reference_window_days=28,
                     p_value_threshold=0.01, weight=0.10, blocking=False),
]

BLOCKING_SCORE_THRESHOLD = 0.80
```

Le score est la somme pondérée des règles satisfaites. Sous 0,80, ou dès qu'une règle bloquante échoue, le DAG s'arrête : **les données de la veille restent servies**. C'est un choix explicite — servir des chiffres d'hier est acceptable, servir des chiffres faux ne l'est pas, parce qu'ils déclenchent des décisions de prix.

Chaque exécution insère une ligne dans `fct_data_quality_run`, ce qui rend la qualité elle-même mesurable dans le temps et affichable dans un dashboard.

### 6.6 Notifications et alertes

| Événement | Canal | Sévérité | Destinataire |
|---|---|---|---|
| Porte de qualité bloquante en échec | Slack `#data-alerts` + PagerDuty | Critique | Astreinte data |
| SLA de DAG dépassé | Slack `#data-alerts` | Avertissement | Équipe data |
| Taux de quarantaine > 5 % | Slack + ticket Jira automatique | Élevée | Propriétaire de la source |
| Dérive de distribution détectée (KS p < 0,01) | Slack `#data-quality` | Info | Data scientist |
| MAE du nouveau modèle > 1,15 × production | Slack `#ml-alerts` | Élevée | Data scientist — promotion bloquée |
| Restauration de sauvegarde échouée | PagerDuty | **Critique** | Astreinte plateforme |
| Recommandation écartée sur > 30 % des nuits d'un établissement | E-mail hebdomadaire | Info | Revenue manager + data scientist |
| Rapport quotidien prêt | E-mail + Slack | Info | Revenue managers |

La dernière ligne mérite attention : un taux d'override élevé est le signal le plus fiable que le modèle rate quelque chose que l'humain voit. C'est une métrique de qualité de modèle déguisée en métrique d'usage.

---

## 7. Analyse de données

### 7.1 Couche analytique — organisation

```mermaid
flowchart TB
    G["Gold — étoile au grain le plus fin"]
    G --> K["analytics/kpi<br/>ADR · RevPAR · occupation · pickup · MPI/ARI/RGI"]
    G --> D["analytics/descriptive<br/>distributions · corrélations · stats robustes"]
    G --> T["analytics/timeseries<br/>tendance · saisonnalité · STL · YoY à distance égale"]
    G --> C["analytics/cohorts<br/>par mois de réservation · par canal · par segment"]
    G --> S["analytics/segmentation<br/>segments du moteur · clustering client"]
    G --> F["analytics/funnel<br/>recherche → devis → réservation → séjour"]
    G --> R["analytics/rfm<br/>récence · fréquence · montant"]
    G --> A["analytics/abc<br/>ABC · Pareto sur revenu"]
    G --> N["analytics/anomaly<br/>résidus STL + IsolationForest"]
    K & D & T & C & S & F & R & A & N --> M["mart_* → API · BI · notebooks"]
```

Chaque module est une fonction pure `DataFrame → DataFrame`, testée sur des jeux d'essai déterministes. Aucun ne lit la base directement : le chargement est injecté. C'est ce qui rend les tests rapides et la logique réutilisable dans un notebook comme dans un DAG.

### 7.2 KPI et métriques du revenue management

| KPI | Formule | Grain natif | Piège |
|---|---|---|---|
| **ADR** (Average Daily Rate) | `revenu chambres / nuitées vendues` | Établissement × nuit | Ne pas moyenner des ADR ; ne pas inclure les extras |
| **Taux d'occupation** | `nuitées vendues / chambres disponibles` | Établissement × nuit | Retirer les chambres hors service du dénominateur |
| **RevPAR** | `revenu chambres / chambres disponibles` = `ADR × occupation` | Établissement × nuit | Le KPI de référence : arbitre le compromis prix/volume |
| **TRevPAR** | `revenu total / chambres disponibles` | Établissement × nuit | Inclut F&B, spa — nécessite l'intégration comptable |
| **GOPPAR** | `résultat brut d'exploitation / chambres disponibles` | Établissement × mois | Exige les charges : hors périmètre v1 |
| **Pickup à J−n** | `OTB(J) − OTB(J−n)` pour une même nuit de séjour | Établissement × nuit × horizon | Doit se comparer **à distance égale de la date de séjour**, jamais à date calendaire |
| **Courbe de réservation** | Série `OTB` par `days_before_stay` | Établissement × nuit | Comparer 2026 à 2025 à `days_before_stay` identique |
| **Lead time** | `check_in − booked_date` | Réservation | Distribution très asymétrique : utiliser la médiane, pas la moyenne |
| **LOS** | `check_out − check_in` | Réservation | Contrainte de `min_length_of_stay` par plan tarifaire |
| **Taux d'annulation** | `annulations / réservations brutes` | Établissement × mois de réservation | Rattacher à la cohorte de **réservation**, pas de séjour |
| **MPI** (Market Penetration Index) | `occupation propre / occupation compset` × 100 | Établissement × mois | Nécessite l'occupation du compset (estimée à partir des sold-out) |
| **ARI** (Average Rate Index) | `ADR propre / ADR compset` × 100 | Établissement × mois | Compset défini par `bridge_hotel_competitor` |
| **RGI** (Revenue Generating Index) | `RevPAR propre / RevPAR compset` × 100 = `MPI × ARI / 100` | Établissement × mois | **Le seul indice qui compte** : > 100 = surperformance |
| **Élasticité prix** | `b` de la régression `rooms = a + b·price` par segment | Segment | Biaisée si estimée sur données observationnelles — cf. §9.4 |
| **Écart à la recommandation** | `prix appliqué − prix recommandé` | Nuit × type | Signal de confiance dans le modèle |

```sql
-- analytics/kpi/rgi.sql — indices concurrentiels
WITH own AS (
    SELECT hotel_key, date_trunc('month', stay_date)::date AS month,
           SUM(amt_room_revenue_eur) / NULLIF(SUM(n_rooms_available), 0) AS revpar,
           SUM(amt_room_revenue_eur) / NULLIF(SUM(n_room_nights_sold), 0) AS adr,
           SUM(n_room_nights_sold)::numeric / NULLIF(SUM(n_rooms_available), 0) AS occ
      FROM marts.mv_kpi_daily_hotel GROUP BY 1, 2
),
compset AS (
    -- L'ADR compset est directement mesuré ; l'occupation compset est ESTIMÉE
    -- par la proportion de relevés en sold-out. C'est une approximation
    -- assumée : sans données d'occupation concurrentes réelles, il n'existe
    -- pas de mesure exacte. À documenter dans le dashboard.
    SELECT cr.hotel_key, date_trunc('month', cr.stay_date)::date AS month,
           AVG(cr.amt_rate_eur)                                        AS adr_comp,
           AVG(CASE WHEN cr.is_sold_out THEN 1.0 ELSE 0.0 END)         AS occ_comp_proxy
      FROM gold.fct_competitor_rate cr
      JOIN gold.bridge_hotel_competitor b USING (hotel_key, competitor_key)
     WHERE b.is_primary_compset AND cr.days_before_stay BETWEEN 0 AND 30
     GROUP BY 1, 2
)
SELECT o.hotel_key, o.month,
       ROUND(100 * o.occ   / NULLIF(c.occ_comp_proxy, 0), 1) AS mpi_estimated,
       ROUND(100 * o.adr  / NULLIF(c.adr_comp, 0), 1)        AS ari,
       ROUND(100 * o.revpar / NULLIF(c.adr_comp * c.occ_comp_proxy, 0), 1) AS rgi_estimated
  FROM own o JOIN compset c USING (hotel_key, month);
```

### 7.3 Statistiques descriptives

Toujours **robustes en complément des classiques**, parce que les distributions hôtelières sont fortement asymétriques (lead time, LOS, montant) et que la moyenne y est un mauvais résumé.

| Mesure | Classique | Robuste (retenue en priorité) |
|---|---|---|
| Tendance centrale | moyenne | **médiane**, moyenne tronquée à 10 % |
| Dispersion | écart-type | **IQR**, **MAD** |
| Asymétrie | skewness | quantiles 5/25/50/75/95 |
| Corrélation | Pearson | **Spearman** (monotone, insensible aux atypiques) |
| Comparaison de groupes | ANOVA (`f_oneway`, déjà dans le moteur) | Kruskal–Wallis en complément si normalité rejetée |
| Taille d'effet | — | **η²** (déjà calculé par `stats/anova.py`), ε² pour Kruskal–Wallis |

**Note sur l'ANOVA du moteur existant.** `stats/anova.py` applique `f_oneway`, qui suppose normalité et homoscédasticité. Sur des ventes de chambres — comptages bornés par la capacité, souvent bimodaux entre semaine et week-end — ces hypothèses sont douteuses. Le classement des facteurs par η² reste directionnellement correct et utile, mais la **p-value est à interpréter avec prudence**. Correctif recommandé : ajouter Kruskal–Wallis et le test de Levene, et signaler dans le rapport quand les hypothèses sont violées. C'est une amélioration de rigueur, pas un changement de conclusion.

### 7.4 Analyse temporelle

```python
# analytics/timeseries/decompose.py
def decompose_revpar(series: pd.Series, period: int = 7) -> STLResult:
    """Décomposition STL du RevPAR quotidien.

    period=7 et non 365 : la saisonnalité hebdomadaire (semaine vs week-end)
    est de loin la composante dominante en hôtellerie et la plus exploitable
    à court terme. La saisonnalité annuelle est captée séparément par
    dim_date.month_sin/cos dans le modèle GBR, ce qui évite de demander à STL
    d'estimer un cycle de 365 points sur trois ans d'historique — estimation
    peu fiable avec seulement trois répétitions du cycle.

    robust=True : les fermetures exceptionnelles et les événements ponctuels
    ne doivent pas déformer la composante saisonnière.
    """
    stl = STL(series, period=period, robust=True, seasonal=13)
    res = stl.fit()
    return STLResult(trend=res.trend, seasonal=res.seasonal, resid=res.resid)
```

| Analyse | Méthode | Usage |
|---|---|---|
| Tendance | STL `trend` + Theil–Sen (robuste) | Le RevPAR structurel progresse-t-il ? |
| Saisonnalité hebdomadaire | STL `seasonal`, period=7 | Calibrer l'écart de prix semaine / week-end |
| Saisonnalité annuelle | Moyennes mensuelles + `month_sin/cos` | Alimente le moteur GBR |
| Comparaison annuelle | **À `days_before_stay` égal**, jamais à date calendaire | Le seul « vs N−1 » honnête sur une courbe de réservation |
| Autocorrélation | ACF / PACF sur les résidus | Détecte une structure résiduelle non captée par le modèle |
| Ruptures de niveau | `ruptures` (PELT) | Repère l'effet d'une rénovation ou d'un changement de positionnement |

### 7.5 Analyse par cohortes

```sql
-- analytics/cohorts/booking_month_cohorts.sql
-- Cohorte = mois de PREMIÈRE réservation du client.
-- Attention : la rétention hôtelière se mesure en mois, pas en jours ;
-- la fréquence de retour typique va de 6 à 24 mois selon le segment.
WITH first_stay AS (
    SELECT guest_key, MIN(date_trunc('month', check_in_date))::date AS cohort_month
      FROM gold.fct_reservation
     WHERE is_cancelled = FALSE AND guest_key > 0     -- exclut le membre « Inconnu »
     GROUP BY 1
),
activity AS (
    SELECT f.guest_key, fs.cohort_month,
           date_trunc('month', f.check_in_date)::date AS activity_month,
           f.amt_total_eur
      FROM gold.fct_reservation f
      JOIN first_stay fs USING (guest_key)
     WHERE f.is_cancelled = FALSE
)
SELECT cohort_month,
       (EXTRACT(YEAR FROM activity_month) - EXTRACT(YEAR FROM cohort_month)) * 12
       + (EXTRACT(MONTH FROM activity_month) - EXTRACT(MONTH FROM cohort_month)) AS months_since_first,
       COUNT(DISTINCT guest_key)                                       AS n_guests_active,
       ROUND(SUM(amt_total_eur), 2)                                    AS amt_revenue_eur,
       ROUND(SUM(amt_total_eur) / COUNT(DISTINCT guest_key), 2)        AS arpu_eur
  FROM activity
 GROUP BY 1, 2
 ORDER BY 1, 2;
```

Trois axes de cohorte exploités : **mois de réservation** (rétention et valeur vie), **canal d'acquisition** (un client Booking.com revient-il en direct ?), **segment de prix à la première réservation** (une entrée en promotion crée-t-elle un client durablement moins rentable ?).

### 7.6 Segmentation

Deux niveaux, à ne pas confondre :

**a) Segmentation de tarification** — celle du moteur, imposée par le TFM : `type de chambre × mois × (semaine | week-end)`. Avec 8 types et 12 mois : 192 segments par établissement. Le seuil `MIN_OBS_PER_SEGMENT = 5` de `models/segmentation.py` marque les segments non fiables, qui basculent sur le patron saisonnier général.

> **Remarque de dimensionnement.** Un seuil de 5 observations est bas pour estimer une droite de demande à deux paramètres : le R² sera optimiste et l'élasticité très instable. Recommandation : conserver 5 comme seuil d'*existence* mais exiger **n ≥ 20** pour qu'une recommandation soit affichée sans avertissement. En dessous, l'API renvoie `curve_is_reliable = false` et l'interface affiche la bande large plutôt qu'un prix ponctuel. Cela ne change pas le calcul, seulement la façon dont on assume son incertitude.

**b) Segmentation client** — `KMeans` sur variables standardisées (lead time, LOS, ADR payé, part de semaine, taux d'annulation, canal), avec choix de *k* par silhouette et interprétation métier obligatoire. Un cluster non nommable par un revenue manager est un cluster inutile.

### 7.7 Funnel de conversion

```mermaid
flowchart LR
    A["Recherche<br/>disponibilité consultée"] -->|taux de devis| B["Devis affiché"]
    B -->|taux de réservation| C["Réservation confirmée"]
    C -->|1 − taux d'annulation| D["Séjour réalisé"]
    D -->|taux de retour| E["Réservation suivante"]
```

| Étape | Source | Disponibilité v1 |
|---|---|---|
| Recherche | Journal du moteur de réservation / Google Analytics | **Uniquement en direct** — les OTA ne partagent pas ces données |
| Devis affiché | Journal applicatif | Direct uniquement |
| Réservation confirmée | PMS | Tous canaux |
| Séjour réalisé | PMS (`checked_out`) | Tous canaux |
| Réservation suivante | PMS, via `guest_pseudo_id` | Tous canaux, sous réserve d'un rapprochement client fiable |

> Limite à documenter clairement dans le dashboard : le funnel complet n'est mesurable que sur le canal direct. Pour les OTA, il commence à « réservation confirmée ». Présenter un taux de conversion global tous canaux confondus serait trompeur.

### 7.8 RFM

```python
# analytics/rfm/score.py
def compute_rfm(reservations: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """RFM adapté à l'hôtellerie.

    Deux écarts par rapport au RFM commerce de détail :
      1. Les quintiles sont calculés PAR ÉTABLISSEMENT. Un client « fréquent »
         dans un hôtel d'affaires (8 séjours/an) n'a rien à voir avec un
         resort de vacances (1 séjour/an) ; des quintiles globaux mélangeraient
         deux populations incomparables.
      2. La fenêtre de récence est de 24 mois et non 12 : le cycle de retour
         hôtelier est plus long, et 12 mois classerait à tort en « perdus »
         des clients annuels parfaitement fidèles.
    """
    agg = (reservations.query("is_cancelled == False and guest_key > 0")
           .groupby(["hotel_key", "guest_key"])
           .agg(recency_days=("check_out_date", lambda s: (as_of - s.max()).days),
                frequency=("reservation_key", "count"),
                monetary=("amt_total_eur", "sum"))
           .reset_index())

    def quintile(s: pd.Series, ascending: bool) -> pd.Series:
        # 'first' évite l'échec de qcut quand > 20 % des valeurs sont identiques
        # (très fréquent sur frequency, où la majorité des clients vaut 1).
        ranked = s.rank(method="first", ascending=ascending)
        return pd.qcut(ranked, q=5, labels=[1, 2, 3, 4, 5]).astype(int)

    out = agg.copy()
    for hotel, grp in agg.groupby("hotel_key"):
        idx = grp.index
        out.loc[idx, "r_score"] = quintile(grp["recency_days"], ascending=False)
        out.loc[idx, "f_score"] = quintile(grp["frequency"], ascending=True)
        out.loc[idx, "m_score"] = quintile(grp["monetary"], ascending=True)

    out["rfm_cell"] = (out.r_score.astype(str) + out.f_score.astype(str) + out.m_score.astype(str))
    out["rfm_segment"] = out.apply(_label_segment, axis=1)
    return out


RFM_SEGMENTS = {
    "champions":            "R≥4 et F≥4 et M≥4 — offrir un surclassement, pas une remise",
    "loyal":                "F≥4, M≥3 — programme de fidélité, tarif direct préférentiel",
    "potential_loyalist":   "R≥4, F=2..3 — relance à 6 mois",
    "new":                  "R=5, F=1 — soigner l'expérience du premier séjour",
    "at_risk":              "R≤2, F≥3, M≥3 — valeur élevée, en train de partir : à réactiver en priorité",
    "hibernating":          "R≤2, F≤2 — campagne à faible coût",
    "lost":                 "R=1, F=1 — ne pas investir",
}
```

### 7.9 ABC et Pareto

```sql
-- analytics/abc/abc_room_types.sql
-- Classification ABC sur le revenu : A = 80 % cumulés, B = 80–95 %, C = > 95 %.
WITH revenue AS (
    SELECT hotel_key, room_type_key, SUM(amt_room_revenue_eur) AS amt_revenue_eur
      FROM gold.fct_room_night
     WHERE is_excluded = FALSE AND stay_date >= CURRENT_DATE - INTERVAL '12 months'
     GROUP BY 1, 2
),
ranked AS (
    SELECT *,
           SUM(amt_revenue_eur) OVER (PARTITION BY hotel_key
               ORDER BY amt_revenue_eur DESC ROWS UNBOUNDED PRECEDING)
             / SUM(amt_revenue_eur) OVER (PARTITION BY hotel_key) AS cum_share,
           ROW_NUMBER() OVER (PARTITION BY hotel_key ORDER BY amt_revenue_eur DESC) AS rnk,
           COUNT(*)     OVER (PARTITION BY hotel_key)                              AS n_items
      FROM revenue
)
SELECT hotel_key, room_type_key, amt_revenue_eur, ROUND(cum_share, 4) AS cum_share,
       ROUND(rnk::numeric / n_items, 4) AS item_share,
       CASE WHEN cum_share <= 0.80 THEN 'A'
            WHEN cum_share <= 0.95 THEN 'B'
            ELSE 'C' END AS abc_class
  FROM ranked ORDER BY hotel_key, rnk;
```

Trois axes ABC exploités : **types de chambre** (où concentrer l'effort de tarification), **canaux** (où la commission ronge la marge), **segments de séjour** (quelles combinaisons mois × type portent le revenu).

> Interprétation à surveiller : un type de chambre en classe C peut rester **structurellement nécessaire** — supprimer les chambres individuelles parce qu'elles pèsent 3 % du revenu ferait perdre la clientèle affaires qui remplit la semaine. L'ABC hiérarchise l'attention analytique ; il ne dicte pas les décisions d'inventaire.

### 7.10 Détection d'anomalies

Approche à trois niveaux, du moins au plus coûteux :

```python
# analytics/anomaly/detect.py
def detect_revenue_anomalies(
    daily: pd.DataFrame, hotel_key: int, contamination: float = 0.02
) -> pd.DataFrame:
    """Trois détecteurs complémentaires, volontairement redondants.

    N1 — Règles dures : capacité dépassée, prix négatif, occupation > 100 %.
         Ce sont des bugs, pas des anomalies statistiques. Zéro faux positif.
    N2 — Résidus STL + score z robuste : capte l'écart à la saisonnalité
         attendue. C'est le détecteur principal, parce qu'il est explicable
         à un revenue manager (« ce mardi a fait 40 % de moins que les mardis
         comparables »).
    N3 — IsolationForest multivarié : capte les combinaisons anormales que
         l'univarié ne voit pas (ADR normal + occupation normale + pickup nul
         = combinaison suspecte alors qu'aucune variable seule ne l'est).

    Une anomalie n'est JAMAIS exclue automatiquement : elle est signalée pour
    revue. Un pic réel de revenu lié à un congrès est exactement ce qu'on veut
    que le modèle apprenne, pas ce qu'on veut lui cacher.
    """
    df = daily.query("hotel_key == @hotel_key").sort_values("stay_date").copy()

    # N1
    df["anomaly_hard_rule"] = (
        (df.occupancy_rate > 1.0) | (df.adr_eur <= 0) |
        (df.n_room_nights_sold > df.n_rooms_available)
    )

    # N2
    res = STL(df.set_index("stay_date").revpar_eur.asfreq("D").interpolate(),
              period=7, robust=True).fit().resid
    mad = (res - res.median()).abs().median()
    df["revpar_robust_z"] = ((res.values - res.median()) / (mad * 1.4826)).round(2)
    df["anomaly_stl"] = df.revpar_robust_z.abs() > 3.5

    # N3
    feats = ["adr_eur", "occupancy_rate", "revpar_eur", "n_room_nights_sold"]
    X = StandardScaler().fit_transform(df[feats].fillna(df[feats].median()))
    iso = IsolationForest(contamination=contamination, random_state=42, n_estimators=200)
    df["anomaly_isoforest"] = iso.fit_predict(X) == -1
    df["anomaly_score"] = -iso.score_samples(X).round(4)

    df["anomaly_level"] = np.select(
        [df.anomaly_hard_rule,
         df.anomaly_stl & df.anomaly_isoforest,
         df.anomaly_stl | df.anomaly_isoforest],
        ["error", "high", "review"], default="ok",
    )
    return df
```

---

## 8. Dashboards Business Intelligence

### 8.1 Répartition des outils

| Outil | Public | Rôle | Accès aux données |
|---|---|---|---|
| **Apache Superset** | Analystes, revenue managers | Exploration self-service, SQL Lab, alertes | Postgres `mart_*` via rôle `bi_reader`, RLS active |
| **Power BI** | Direction, propriétaires d'établissements | Rapports mensuels, distribution large | Connecteur PostgreSQL sur `mart_*`, import + rafraîchissement planifié |
| **Tableau** | Analystes avancés | Visualisations exploratoires complexes | Live connection sur `mart_*` |
| **Looker Studio** | Partenaires externes, partage léger | Vues restreintes et publiables | Vues dédiées `public_*`, agrégées, sans PII |
| **Next.js (interne)** | Revenue managers au quotidien | Écran de travail opérationnel : accepter/ajuster un prix | API FastAPI |
| **Jupyter** | Data scientists | Analyses ad hoc, prototypage | DuckDB sur le lac + Postgres en lecture |

**Règle sans exception : aucun outil BI ne contient de logique métier.** Un KPI se définit une seule fois, dans dbt. Si Power BI recalcule le RevPAR avec sa propre formule DAX, il finira par afficher un chiffre différent de Superset, et l'organisation perdra un trimestre à savoir lequel a raison. Les outils BI **affichent** des colonnes déjà calculées.

### 8.2 Les quatre dashboards

#### D1 — Pilotage exécutif (direction)

| Bloc | Visualisation | Détail |
|---|---|---|
| KPI cards | 5 cartes | RevPAR, ADR, occupation, TRevPAR, RGI — avec variation vs N−1 et vs budget |
| Évolution | Courbes | RevPAR quotidien, 3 séries : réalisé, N−1, budget |
| Répartition | Barres empilées | Revenu par canal (direct / OTA / GDS / corporate) |
| Géographie | Carte | RevPAR par établissement, taille = nombre de chambres, couleur = RGI |
| Classement | Table triable | Top / flop 10 établissements par écart de RGI |
| Filtres | — | Période, pays, ville, marque, catégorie |

#### D2 — Opérationnel revenue manager (l'écran de travail quotidien)

| Bloc | Visualisation | Détail |
|---|---|---|
| Calendrier de prix | Heatmap 400 jours × types de chambre | Couleur = écart entre prix recommandé et prix actuel ; **c'est l'écran le plus utilisé de la plateforme** |
| Courbe de demande | Scatter + parabole ajustée | Points observés, droite de demande, prix optimal, 3 bandes ±1 écart-type |
| Courbe de réservation | Courbes multiples | OTB par `days_before_stay`, superposé à N−1 et à la médiane 3 ans |
| Pickup | Barres | Pickup 1 / 7 / 14 jours par nuit de séjour |
| Compset | Courbes + table | Tarifs concurrents, position relative, alertes sold-out |
| Événements | Marqueurs sur l'axe temporel | Événements PredictHQ avec rang d'impact |
| Fiabilité | Badge par cellule | `curve_is_reliable`, `curve_n_obs`, `curve_r2` — l'incertitude est affichée, jamais masquée |
| Action | Bouton | Accepter / ajuster → écrit dans `fct_pricing_override` avec motif obligatoire |

> Le drill-down est le cœur de cet écran : heatmap → jour → type de chambre → courbe de demande → points de données sources → lignes brutes en Bronze. Un revenue manager qui ne peut pas descendre jusqu'aux données n'accordera jamais sa confiance au modèle, et écartera ses recommandations par défaut.

#### D3 — Qualité des données et santé du pipeline

| Bloc | Visualisation | Détail |
|---|---|---|
| Score de qualité | Jauge + historique | Score global par exécution, seuil 0,80 matérialisé |
| Fraîcheur par source | Heatmap | Heures depuis la dernière ingestion réussie, par source et par jour |
| Quarantaine | Barres + table | Volume et motifs, avec accès à l'échantillon brut |
| Exclusions | Barres | Répartition par `exclusion_reason`, tendance sur 90 jours |
| Durée des DAGs | Boîtes à moustaches | Distribution par DAG, SLA en ligne de référence |
| Dérive | Courbes | Statistique KS par colonne surveillée |

#### D4 — Performance des modèles

| Bloc | Visualisation | Détail |
|---|---|---|
| MAE dans le temps | Courbes | MAE test du modèle vs **référence pickup du secteur** (`OTB + pickup historique`) — la seule comparaison qui démontre une valeur ajoutée |
| Importance des variables | Barres | `feature_importances` du `model_run` en production |
| Hiérarchie ANOVA | Barres | η² par facteur, p-value affichée avec avertissement d'hypothèses |
| Couverture des segments | Heatmap | Part de segments fiables (n ≥ 20) par établissement et mois |
| Taux d'override | Courbes | Part de recommandations écartées, par établissement — **métrique de confiance** |
| Réalisé vs recommandé | Scatter | RevPAR obtenu quand la recommandation est suivie vs écartée |

### 8.3 Rafraîchissement et cache

| Couche | Fréquence | Mécanisme |
|---|---|---|
| Vues matérialisées Postgres | Quotidien 05:00 | `REFRESH ... CONCURRENTLY` piloté par Airflow |
| Cache Superset | TTL 300 s | Redis, invalidé après le rafraîchissement des vues |
| Import Power BI | Quotidien 06:30 | Rafraîchissement planifié, après `refresh_serving_layer` |
| Cache API | TTL 60 s (KPI), 300 s (recommandations) | Redis, clé incluant `model_run_id` → invalidation naturelle à chaque nouveau modèle |
| Dashboard Next.js | Temps réel avec `staleTime` | TanStack Query, `staleTime` 60 s, `refetchOnWindowFocus` |

Le point élégant : en incluant `model_run_id` dans la clé de cache, un nouveau modèle **invalide automatiquement** tout le cache concerné, sans purge explicite ni risque d'oubli.

---

## 9. Machine Learning

### 9.1 Architecture ML

```mermaid
flowchart TB
    FS["mart_ml_features<br/>features versionnées, une ligne par<br/>(hotel, stay_date, room_type, snapshot_date)"]
    FS --> SPLIT["Découpage TEMPOREL<br/>jamais aléatoire"]
    SPLIT --> TR["Entraînement"]
    SPLIT --> VA["Validation"]
    SPLIT --> TE["Test (nuits jamais vues)"]

    TR --> REG["Registre de modèles<br/>dim_model_version + artefacts MinIO"]
    subgraph MODELS["Modèles"]
        M1["Demande — GradientBoostingRegressor<br/>(scikit-learn, imposé)"]
        M2["Annulation — classification<br/>LightGBM ou sklearn"]
        M3["Segmentation client — KMeans"]
        M4["Fraude / anomalie — IsolationForest"]
        M5["Prévision long terme — sarimax/Prophet<br/>(optionnel, budget/plan annuel)"]
    end
    TR --> MODELS --> REG
    VA --> GATE["Porte de promotion<br/>MAE_test ≤ 1,05 × production<br/>ET MAE_test < 0,70 × référence pickup"]
    GATE -->|OK| PROD["is_production = true"]
    GATE -->|ÉCHEC| BLOCK["Promotion bloquée<br/>alerte data scientist"]
    PROD --> INF["Inférence batch quotidienne<br/>pricing_recompute_daily"]
    INF --> CRV["Courbes de demande<br/>+ prix optimal"]
    CRV --> REC["fct_price_recommendation<br/>append-only"]
    REC --> MON["Suivi : dérive données,<br/>dérive concept, taux d'override"]
    MON -.déclenche.-> TR
```

### 9.2 Le modèle de demande — et la contrainte du projet

Le suivi de projet est explicite : « Gradient Boosting scikit-learn, **jamais XGBoost** », et `models/forecast.py` porte le commentaire `REGLA DE ORO`. Le cahier des charges de la plateforme, lui, liste XGBoost et LightGBM en section 9. **Ces deux exigences sont contradictoires et il faut trancher explicitement.**

Position retenue :

| Cas d'usage | Bibliothèque | Statut |
|---|---|---|
| **Prévision de demande de chambres** (le modèle central, celui qui produit les prix) | `sklearn.ensemble.GradientBoostingRegressor` | **Imposé. Non négociable.** Le TFM le valide, les résultats sont reproduits (MAE train 3,12 / test 3,17), et changer le modèle central invaliderait la continuité méthodologique du travail académique |
| Prédiction d'annulation (classification binaire) | LightGBM ou `HistGradientBoostingClassifier` | Autorisé — nouveau cas d'usage, aucune contrainte de continuité |
| Détection de fraude / anomalie | `IsolationForest` (sklearn) | Autorisé |
| Segmentation client | `KMeans` (sklearn) | Autorisé |
| Prévision agrégée long terme | `statsmodels` SARIMAX | Optionnel |
| Réseaux de neurones (TensorFlow) | — | **Non recommandé.** Sur des données tabulaires de cette taille et de ce profil, le gradient boosting domine systématiquement, pour un coût d'entraînement et une opacité bien moindres. TensorFlow n'entrerait en jeu que pour des modalités non tabulaires (images de chambres, texte d'avis clients) |

Si la contrainte académique est levée à l'avenir, `HistGradientBoostingRegressor` de scikit-learn est la première évolution à considérer : 10 à 50× plus rapide que `GradientBoostingRegressor` sur les gros volumes, gestion native des `NaN` et des variables catégorielles, **et il reste dans scikit-learn** — donc compatible avec l'esprit de la règle. C'est le compromis à proposer avant d'envisager XGBoost.

### 9.3 Feature store et prévention de la fuite de données

```sql
-- dbt/models/marts/ml/mart_ml_features.sql
-- RÈGLE ABSOLUE : toute feature ne doit utiliser QUE de l'information
-- disponible à `snapshot_date`. Un seul `stay_date` en avance de phase
-- suffit à produire un MAE artificiellement excellent en test et
-- catastrophique en production.
{{ config(materialized='incremental', unique_key=['hotel_key','stay_date','room_type_key','snapshot_date']) }}

select
    bc.hotel_key, bc.stay_date, bc.room_type_key, bc.snapshot_date,
    bc.days_before_stay,

    -- ✅ connu à snapshot_date
    bc.n_rooms_on_the_books                                   as on_the_books,
    bc.n_rooms_picked_up_7d                                   as pickup_7d,
    bc.amt_otb_revenue_eur / nullif(bc.n_rooms_on_the_books,0) as adr_otb_eur,

    -- ✅ calendaire, connu par construction — définitions IDENTIQUES au moteur
    d.month_sin, d.month_cos, d.dow_sin, d.dow_cos,
    d.is_weekend::int                                          as is_weekend,
    d.day_of_week, d.is_public_holiday::int                    as is_public_holiday,

    -- ✅ inventaire planifié, connu à l'avance
    inv.n_rooms_available,

    -- ✅ compset relevé AVANT ou À snapshot_date
    cr.amt_rate_eur_avg                                        as competitor_adr_eur,
    cr.pct_sold_out                                            as competitor_pct_sold_out,

    -- ✅ événements annoncés à l'avance
    coalesce(ev.max_impact_rank, 0)                            as event_impact_rank,

    -- ✅ historique STRICTEMENT antérieur : même nuit de semaine, mêmes
    --    conditions, l'an dernier. Le décalage de 364 jours (et non 365)
    --    préserve l'alignement du jour de la semaine.
    hist.n_rooms_sold_ly_same_dow                              as sold_ly,

    -- 🎯 CIBLE : connue seulement APRÈS le séjour. Jamais utilisée en feature.
    inv.n_rooms_sold                                           as target_rooms_sold

from {{ ref('fct_booking_curve') }} bc
join {{ ref('dim_date') }} d          on d.date_key = bc.stay_date_key
join {{ ref('fct_inventory_daily') }} inv
       using (hotel_key, room_type_key, stay_date)
left join {{ ref('int_competitor__daily_agg') }} cr
       on cr.hotel_key = bc.hotel_key
      and cr.stay_date = bc.stay_date
      and cr.snapshot_date <= bc.snapshot_date       -- 🔒 anti-fuite
left join {{ ref('int_events__hotel_daily') }} ev
       on ev.hotel_key = bc.hotel_key and ev.stay_date = bc.stay_date
left join {{ ref('int_history__same_dow_last_year') }} hist
       on hist.hotel_key = bc.hotel_key
      and hist.room_type_key = bc.room_type_key
      and hist.stay_date = bc.stay_date - 364        -- 🔒 alignement jour de semaine
```

**Découpage temporel obligatoire.** `models/forecast.py` propose déjà `temporal_order` et le pipeline l'utilise — c'est correct et important. Le découpage aléatoire (`train_test_split` sans `temporal_order`) reste disponible « pour contraster », mais il **surestime systématiquement** la performance : des nuits adjacentes se retrouvent de part et d'autre du découpage et se ressemblent fortement. Recommandation : conserver la comparaison des deux, et n'afficher que la métrique temporelle dans les dashboards et la porte de promotion.

### 9.4 Prix optimal — trois corrections à apporter à la formule actuelle

`pricing/demand_curve.py` calcule `optimal_price = −a/(2b)`, ce qui maximise le **chiffre d'affaires** sous demande linéaire. C'est mathématiquement exact et fidèle au TFM. Trois raffinements sont nécessaires pour un usage en production.

**a) Coût marginal — maximiser la marge, pas le chiffre d'affaires.**

Avec un coût marginal `c` par chambre vendue (ménage, blanchisserie, consommables, commission variable), la marge s'écrit `(p − c)·(a + b·p)`. En annulant la dérivée :

```
d/dp [(p − c)(a + bp)] = a + 2bp − cb = 0
⟹ p* = c/2 − a/(2b) = (prix optimal en revenu) + c/2
```

Le prix optimal en marge est donc **supérieur** de `c/2` au prix optimal en revenu. Avec un coût marginal de 25 €, cela représente 12,50 € par nuit — sur 1,6 M nuit-chambres recommandées par jour, l'écart n'est pas anecdotique. D'où la colonne `dim_room_type.marginal_cost_eur`.

**b) Plafond de capacité.**

La parabole ignore l'inventaire. Si `a + b·p* > n_rooms_available`, le prix optimal théorique vendrait plus de chambres qu'il n'en existe. Il faut alors remonter le prix jusqu'à saturer exactement la capacité :

```
p_capacity = (n_rooms_available − a) / b      (b < 0 ⟹ p augmente quand la capacité baisse)
p_final    = max(p*, p_capacity)
```

**c) Bornes métier.**

Trois garde-fous non statistiques, sans lesquels une courbe mal estimée peut produire une recommandation absurde :

| Borne | Règle | Motif |
|---|---|---|
| Parité tarifaire | `p ≥ prix contractuel minimum du canal` | Une violation de parité OTA peut entraîner un déclassement, voire une rupture de contrat |
| Variation maximale journalière | `abs(p − p_veille) ≤ 15 %` | Une volatilité tarifaire forte détruit la confiance du client et déclenche des demandes de remboursement |
| Cohérence de la grille | `p(Suite) > p(Superior) > p(Standard)` pour une même nuit | Une inversion de hiérarchie est immédiatement perçue comme une erreur |

```python
# engine (proposé) : hotel_pricing_engine/pricing/optimizer.py
def optimal_price_constrained(
    curve: DemandCurve,
    n_rooms_available: int,
    marginal_cost: float = 0.0,
    price_floor: float | None = None,
    price_ceiling: float | None = None,
    prev_day_price: float | None = None,
    max_daily_change_pct: float = 0.15,
) -> PriceDecision:
    """Prix optimal sous contraintes. Chaque contrainte activée est TRACÉE
    dans la décision : un revenue manager doit pouvoir lire pourquoi le prix
    proposé diffère de l'optimum théorique, sinon il l'écartera."""
    if curve.b >= 0:
        return PriceDecision(price=None, reason="pente_non_negative_courbe_invalide")

    p_revenue = -curve.a / (2 * curve.b)
    p_margin  = p_revenue + marginal_cost / 2          # cf. (a)
    applied: list[str] = ["margin_optimum"]
    p = p_margin

    q_at_p = curve.a + curve.b * p
    if q_at_p > n_rooms_available:                     # cf. (b)
        p = (n_rooms_available - curve.a) / curve.b
        applied.append("capacity_cap")

    if price_floor is not None and p < price_floor:
        p, _ = price_floor, applied.append("price_floor")
    if price_ceiling is not None and p > price_ceiling:
        p, _ = price_ceiling, applied.append("price_ceiling")

    if prev_day_price:                                  # cf. (c)
        lo = prev_day_price * (1 - max_daily_change_pct)
        hi = prev_day_price * (1 + max_daily_change_pct)
        if not lo <= p <= hi:
            p = min(max(p, lo), hi)
            applied.append("daily_change_limit")

    return PriceDecision(
        price=round(p, 2),
        price_revenue_optimum=round(p_revenue, 2),
        price_margin_optimum=round(p_margin, 2),
        predicted_rooms=round(max(curve.a + curve.b * p, 0), 1),
        predicted_revenue=round(p * max(curve.a + curve.b * p, 0), 2),
        constraints_applied=applied,
        reliability="reliable" if curve.n >= 20 else "low_confidence",
    )
```

### 9.5 La limite méthodologique à documenter : endogénéité du prix

Il faut l'énoncer clairement, car elle conditionne l'interprétation de toute la couche de tarification.

La courbe `rooms = a + b·price` est estimée sur des données **observationnelles** : les prix passés n'ont pas été fixés au hasard, ils ont été fixés *parce que* la demande anticipée était forte ou faible. En haute saison, l'hôtel augmente ses prix **et** vend plus. La corrélation observée entre prix et volume mélange donc deux effets de signes opposés : l'effet causal de l'élasticité (négatif) et l'effet de confusion par la demande latente (positif). L'estimation de `b` est **biaisée vers zéro** — l'élasticité réelle est plus forte que celle mesurée, ce qui conduit à surestimer le prix optimal.

La segmentation par `type × mois × semaine/week-end` atténue le problème, puisqu'elle compare des nuits comparables. Mais la saisonnalité intra-mensuelle et les événements résiduels subsistent.

| Parade | Effort | Efficacité | Recommandation |
|---|---|---|---|
| Segmentation plus fine (semaine ISO au lieu du mois) | Faible | Modérée | **À faire en v1** — coût quasi nul, réduit sensiblement la confusion |
| Contrôles supplémentaires (OTB, prix compset, événements) dans une régression multiple par segment | Moyen | Bonne | **À faire en v1.1** — remplace la régression simple par un modèle contrôlé |
| Variable instrumentale (prix concurrent comme instrument) | Élevé | Bonne si l'instrument est valide | v2, avec test de validité de l'instrument |
| **Expérimentation tarifaire contrôlée** (randomisation du prix sur un sous-ensemble de nuits) | Élevé (accord commercial requis) | **La seule parade rigoureuse** | v2 — c'est ce que font Uber, Booking et Amazon, et il n'existe pas de substitut statistique |
| Bandes de prix ±1 écart-type plutôt qu'un point unique | Aucun (déjà implémenté) | Bonne comme aveu d'incertitude | **Déjà en place** — à valoriser dans l'interface |

**Ce que nous faisons dans l'immédiat.** Les bandes déjà produites par `band_prices()` sont présentées comme la recommandation principale, et le point médian comme indication. Le champ `curve_r2` et `curve_n_obs` sont exposés dans l'API et affichés dans l'interface. Le dashboard D4 compare le RevPAR obtenu quand la recommandation est suivie et quand elle est écartée : c'est une quasi-expérimentation, imparfaite mais informative, qui prépare le terrain à une vraie randomisation.

### 9.6 Registre et promotion de modèle

Aucune promotion automatique. La porte de promotion exige trois conditions cumulatives :

| Condition | Seuil | Motif |
|---|---|---|
| Non-régression | `MAE_test(candidat) ≤ 1,05 × MAE_test(production)` | Tolère le bruit d'échantillonnage, refuse la dégradation réelle |
| Valeur ajoutée démontrée | `MAE_test(candidat) < 0,70 × MAE(référence pickup)` | La référence secteur est `OTB + pickup historique`. `pickup_baseline_mae()` existe déjà dans `forecast.py` : c'est le comparateur qui prouve que le modèle sert à quelque chose |
| Couverture des segments | `≥ 80 %` des segments avec `n ≥ 20` | Un modèle excellent sur 30 % des segments n'est pas déployable |

Si les trois sont satisfaites, une **validation humaine** est requise (bouton dans le dashboard D4). Un modèle de prix qui se promeut lui-même est un risque commercial : une régression silencieuse se traduit directement en perte de revenu.

Contenu du registre (`dim_model_version` + artefact MinIO) : `git_commit_sha`, hyperparamètres, `training_data_hash`, versions de bibliothèques (`pip freeze`), MAE train/validation/test, MAE de référence, nombre de segments fiables, URI de l'artefact `.joblib`, et une **carte de modèle** Markdown décrivant usage prévu, limites connues et populations sur lesquelles il est moins fiable.

### 9.7 Surveillance en production

| Type de dérive | Détection | Fréquence | Action |
|---|---|---|---|
| Dérive des données (covariate shift) | KS par feature vs fenêtre d'entraînement | Quotidienne | Alerte si p < 0,01 sur ≥ 3 features |
| Dérive de concept | MAE glissant sur 28 jours vs MAE de test | Quotidienne | Réentraînement si dégradation > 20 % |
| Dérive de cible | Distribution de `rooms_sold` vs entraînement | Hebdomadaire | Investigation |
| Dégradation de segments | Part de segments avec `n ≥ 20` | Hebdomadaire | Alerte si < 70 % |
| Confiance utilisateur | Taux d'override par établissement | Hebdomadaire | Revue conjointe RM / data scientist si > 30 % |

---

## 10. Performance

### 10.1 Objectifs de service

| Indicateur | Cible | Seuil d'alerte | Mesure |
|---|---|---|---|
| API `GET /kpi` — p50 / p95 / p99 | 40 / 200 / 500 ms | p95 > 400 ms | Histogramme Prometheus |
| API `GET /recommendations` (400 nuits) — p95 | < 350 ms | > 700 ms | idem |
| API `POST /analyze` (fichier 100 k lignes) | < 8 s | > 20 s | idem |
| Chargement du dashboard opérationnel | < 1,5 s | > 3 s | Web vitals côté client |
| Requête Superset (mart) — p95 | < 2 s | > 5 s | `pg_stat_statements` |
| Ingestion — débit | > 80 k lignes/s en `COPY` binaire | < 30 k/s | Métrique de tâche |
| `dbt build` complet | < 25 min | > 50 min | Métrique Airflow |
| Recalcul de prix (1 000 établissements) | < 15 min | > 30 min | Métrique Airflow |
| Taux de succès du cache API | > 70 % | < 50 % | Compteur Redis |

### 10.2 Choix du moteur selon le volume

| Volume à traiter | Moteur | Raison |
|---|---|---|
| < 1 M lignes | **Pandas** (compatibilité moteur ML) ou Polars | En dessous, la surcharge de Spark dépasse le gain |
| 1 M – 50 M | **Polars** (`LazyFrame`, streaming) | 5–30× Pandas, mono-nœud, pas d'infrastructure |
| Requête analytique sur Parquet | **DuckDB** | Lit S3 directement, vectorisé, `predicate pushdown` |
| 50 M – 1 Md | **Spark** | Parallélisme horizontal, tolérance aux pannes |
| Agrégat sur l'entrepôt | **SQL** dans la base | Ne jamais rapatrier les lignes pour agréger en Python |

**Règle d'or, la plus rentable de toutes :** pousser le calcul là où sont les données. Un `SELECT SUM(...) GROUP BY` sur 50 M lignes prend 2 secondes dans PostgreSQL ; rapatrier ces 50 M lignes en Python pour faire la même somme prend 4 minutes et 12 Go de RAM.

### 10.3 Optimisation SQL

| Technique | Application | Gain typique |
|---|---|---|
| Élagage de partitions | Filtrer toujours sur la clé de partition (`stay_date`) | 10–50× |
| Index couvrants | `INCLUDE (colonnes de mesure)` → *index-only scan* | 3–8× |
| Index partiels | `WHERE is_excluded = false` | 5–10 % de taille, meilleur ratio en cache |
| BRIN sur les dates | Données naturellement triées | Index 1 000× plus petit |
| Vues matérialisées | Agrégats de dashboard | 50–150× |
| `EXPLAIN (ANALYZE, BUFFERS)` systématique | Toute requête nouvelle en revue de code | — |
| `statement_timeout` | 30 s pour l'API, 300 s pour la BI | Empêche une requête folle de saturer les connexions |
| Éviter `SELECT *` | Le colonnaire et l'index-only scan en dépendent | 2–10× |
| `COUNT(*)` estimé | `reltuples` de `pg_class` quand l'exactitude n'importe pas | 1 000× |
| `LATERAL` au lieu de sous-requêtes corrélées | Top-N par groupe | 5–20× |

### 10.4 Cache Redis

```python
# app/core/cache.py
CACHE_POLICIES: dict[str, CachePolicy] = {
    # Le model_run_id dans la clé fait que la publication d'un nouveau modèle
    # invalide automatiquement les entrées concernées : aucune purge explicite,
    # donc aucun risque d'oubli de purge.
    "recommendations": CachePolicy(
        ttl_s=300,
        key_template="rec:v1:{hotel_key}:{stay_from}:{stay_to}:{model_run_id}",
        stale_while_revalidate_s=60,
    ),
    "kpi_daily": CachePolicy(ttl_s=60,  key_template="kpi:v1:{hotel_key}:{date_from}:{date_to}"),
    "booking_curve": CachePolicy(ttl_s=300, key_template="bc:v1:{hotel_key}:{stay_date}"),
    "competitor_rates": CachePolicy(ttl_s=900, key_template="comp:v1:{hotel_key}:{stay_date}"),
    "dim_lookups": CachePolicy(ttl_s=3600, key_template="dim:v1:{dim_name}:{hotel_key}"),
}
```

`stale_while_revalidate` : à l'expiration, la valeur périmée est servie immédiatement tandis qu'un rafraîchissement s'effectue en arrière-plan. Cela supprime le pic de latence coordonné qui survient quand plusieurs utilisateurs frappent la même clé expirée au même instant (*cache stampede*). Un verrou `SETNX` garantit qu'un seul recalcul est lancé.

### 10.5 Compression et stockage

| Donnée | Format | Codec | Ratio observé | Justification |
|---|---|---|---|---|
| Bronze | Parquet | zstd niveau 3 | 8–12× | Meilleur compromis ratio/CPU ; supérieur à gzip et snappy sur ce profil |
| Silver / Gold (lac) | Parquet | zstd niveau 6 | 12–20× | Écrit une fois, lu souvent : on peut payer plus de CPU à l'écriture |
| Archives froides | Parquet | zstd niveau 19 | 20–30× | Rarement lu, coût de stockage dominant |
| PostgreSQL TOAST | — | lz4 | 2–4× | `SET default_toast_compression = lz4` : 3× plus rapide que pglz en décompression |
| Sauvegardes | pgBackRest | zstd | 6–10× | Compression et chiffrement intégrés |
| Réponses API | — | gzip / brotli (Nginx) | 4–8× | JSON très redondant |

### 10.6 Parallélisme

| Niveau | Mécanisme | Configuration |
|---|---|---|
| PostgreSQL | Requêtes parallèles | `max_parallel_workers_per_gather = 4`, `max_parallel_workers = 16` |
| Airflow | Tâches concurrentes | `parallelism = 32`, `max_active_tasks_per_dag = 8`, tâches mappées par source et par établissement |
| Polars | Multithread automatique | `POLARS_MAX_THREADS = n_cpu` |
| Spark | Partitions | `spark.sql.shuffle.partitions = 3 × n_cores`, `adaptive.enabled = true` |
| Celery | Workers par file | 4 workers `default`, 2 workers `heavy` (Spark, entraînement) |
| Uvicorn | Processus | `workers = 2 × n_cpu + 1` derrière Nginx |
| Chargement | `COPY` parallèle | Partition par partition, 4 connexions simultanées |

### 10.7 Vectorisation — les deux corrections prioritaires du moteur existant

**a) La boucle `iterrows` du nettoyage.**

`ingestion/cleaning.py` journalise chaque exclusion dans une boucle Python :

```python
# ❌ code actuel — O(n) appels Python + O(n) écritures fichier
for idx, row in df[df["_excluded"]].iterrows():
    audit.record(action="exclude_row", reason=row["_exclusion_reason"], ...)
```

Sur 15 330 lignes de démonstration, c'est invisible. Sur 5,77 M lignes/jour avec un taux d'exclusion de 5 %, cela représente 288 000 itérations `iterrows` et autant d'écritures ligne à ligne — soit plusieurs minutes de temps mural, sur le chemin critique du pipeline. Correction :

```python
# ✅ vectorisé : une seule écriture par lot
excluded = df.loc[df["_excluded"], [price_col, sold_col, "_exclusion_reason"]]
audit.record_batch(
    action="exclude_row",
    frame=excluded.assign(row_ref=excluded.index.astype(str)),
    run_id=run_id,
)
# record_batch écrit un unique fichier Parquet dans le lac ET un COPY dans
# audit.event_log. Gain mesuré sur banc de test : ~340× sur 300 k exclusions.
```

**b) Le seuil d'atypiques global.** Traité en §2.3 : passage à médiane/MAD par segment. Ce n'est pas seulement une question de performance, c'est une correction de justesse — la règle actuelle exclut les nuits de haute saison, précisément les plus rentables.

| Anti-patron | Coût | Remplacement |
|---|---|---|
| `df.iterrows()` | 100–1 000× | Opérations vectorisées, `np.select`, `pl.when().then()` |
| `df.apply(axis=1)` | 10–100× | Vectorisation ou `np.vectorize` en dernier recours |
| `pd.concat` dans une boucle | O(n²) | Accumuler dans une liste, un seul `concat` final |
| `for` sur des groupes puis `concat` | 10–50× | `groupby().transform()` / `agg()` |
| `object` dtype pour du texte | 5–20× mémoire | `category` ou `string[pyarrow]` |
| `float64` partout | 2× mémoire | `downcast` vers `float32` / `int32` quand la précision le permet |
| `INSERT` ligne à ligne | 50–100× | `COPY ... FROM STDIN (FORMAT binary)` |

### 10.8 Configuration PostgreSQL de référence (32 vCPU / 128 Go)

```ini
# config/postgres/postgresql.conf
shared_buffers = 32GB                      # 25 % de la RAM
effective_cache_size = 96GB                # estimation du cache OS + shared_buffers
work_mem = 128MB                           # par nœud de tri ; prudence × connexions × nœuds
maintenance_work_mem = 4GB                 # accélère CREATE INDEX et VACUUM
max_connections = 200                      # au-delà, PgBouncer en pooling transactionnel
random_page_cost = 1.1                     # SSD NVMe : lecture aléatoire ≈ séquentielle
effective_io_concurrency = 256              # NVMe
max_parallel_workers = 16
max_parallel_workers_per_gather = 4
max_worker_processes = 24
wal_compression = zstd
wal_buffers = 64MB
checkpoint_completion_target = 0.9
max_wal_size = 16GB
default_toast_compression = lz4
jit = off                                  # gains irréguliers sur nos plans, latence plus stable sans
shared_preload_libraries = 'pg_stat_statements,pg_partman_bgw,auto_explain'
auto_explain.log_min_duration = '3s'       # journalise le plan des requêtes lentes
```

Un point contre-intuitif : `jit = off`. La compilation JIT de PostgreSQL apporte parfois 20 % sur les très grosses agrégations, mais elle introduit une variance de latence importante sur les requêtes moyennes — celles de l'API. Sur une charge dominée par des requêtes de 20 à 300 ms, la prévisibilité vaut mieux que le gain moyen.

---

## 11. Sécurité

### 11.1 Modèle de menaces — ce dont on se protège concrètement

| Menace | Vecteur | Impact | Parade principale |
|---|---|---|---|
| Fuite de données entre locataires | Requête mal filtrée, jeton falsifié | Divulgation des tarifs et de la performance d'un concurrent — **impact commercial majeur** | RLS PostgreSQL + claim `hotel_ids` + tests d'isolation automatisés |
| Exfiltration de PII clients | Accès base compromis, sauvegarde volée | Sanction RGPD, atteinte à la réputation | Pseudonymisation à l'ingestion, chiffrement au repos, jamais de clair dans le lac |
| Manipulation de prix | Compromission d'un compte revenue manager | Perte de revenu, atteinte à l'image | MFA, journal d'audit inaltérable, alerte sur écart anormal |
| Injection SQL | Concaténation de paramètre utilisateur | Compromission complète | Requêtes paramétrées, liste blanche de tri, jamais de f-string SQL |
| Empoisonnement de données | Source compromise ou fichier malveillant | Modèle dégradé, prix aberrants | Contrats, porte de qualité, bornes métier sur le prix final |
| XXE / bombe XML | Fichier XML importé | Déni de service, lecture de fichiers locaux | `resolve_entities=False`, `no_network=True`, taille bornée |
| Déni de service | Requêtes analytiques massives | Indisponibilité | Rate limiting Nginx, `statement_timeout`, quotas par locataire |
| Dépendance compromise | Paquet PyPI/npm malveillant | Exécution arbitraire | Versions épinglées + hachages, `pip-audit`, `npm audit`, Dependabot, SBOM |
| Secret exposé | Secret commité dans Git | Compromission d'API tierces | `gitleaks` en pre-commit et en CI, rotation, jamais de secret en clair |

### 11.2 RBAC

```mermaid
flowchart TB
    subgraph R["Rôles applicatifs"]
        AD["admin<br/>configuration, utilisateurs, DAGs"]
        RM["revenue_manager<br/>voir + arbitrer les prix"]
        AN["analyst<br/>lecture analytique"]
        AU["auditor<br/>lecture du journal d'audit"]
        SV["service_account<br/>machine à machine"]
    end
    subgraph P["Permissions"]
        P1["hotels:read"]
        P2["kpi:read"]
        P3["recommendations:read"]
        P4["recommendations:override"]
        P5["pipelines:trigger"]
        P6["models:promote"]
        P7["users:manage"]
        P8["audit:read"]
    end
    AN --> P1 & P2
    RM --> P1 & P2 & P3 & P4
    AD --> P1 & P2 & P3 & P4 & P5 & P6 & P7
    AU --> P8 & P1
    SV --> P1 & P2 & P3
```

Trois principes appliqués :

- **Moindre privilège.** Un compte de service qui alimente Power BI ne dispose que de `SELECT` sur `mart_*`. Il ne peut pas lire `dim_guest`.
- **Séparation des pouvoirs.** `revenue_manager` peut écarter une recommandation mais pas promouvoir un modèle ; `admin` peut promouvoir un modèle mais son action est tracée dans un journal qu'il ne peut pas modifier.
- **Défense en profondeur.** L'autorisation applicative (scopes JWT) est doublée par l'autorisation base (rôles PostgreSQL + RLS). Un bug dans le code ne suffit pas à provoquer une fuite.

```sql
-- sql/oltp/roles.sql
CREATE ROLE api_reader   NOLOGIN;
CREATE ROLE api_writer   NOLOGIN;
CREATE ROLE bi_reader    NOLOGIN;
CREATE ROLE etl_writer   NOLOGIN;
CREATE ROLE auditor      NOLOGIN;

GRANT USAGE ON SCHEMA gold, marts TO api_reader, bi_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA marts TO bi_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA gold  TO api_reader;

-- Un rôle BI n'a AUCUN accès aux données personnelles, même pseudonymisées.
REVOKE ALL ON gold.dim_guest FROM bi_reader;

-- L'append-only est garanti par les privilèges, pas seulement par convention.
GRANT INSERT ON gold.fct_price_recommendation TO etl_writer;
REVOKE UPDATE, DELETE, TRUNCATE ON gold.fct_price_recommendation FROM etl_writer, api_writer;

GRANT INSERT ON audit.event_log TO api_writer, etl_writer;
GRANT SELECT ON audit.event_log TO auditor;
REVOKE UPDATE, DELETE, TRUNCATE ON audit.event_log FROM PUBLIC, api_writer, etl_writer;
```

> Révoquer `UPDATE`/`DELETE` au niveau du privilège plutôt que de s'en remettre à la discipline de code est ce qui transforme le principe « rien n'est jamais supprimé » en garantie technique. Un développeur pressé ne peut pas contourner un `REVOKE`.

### 11.3 Chiffrement

| Donnée | Au repos | En transit | Clés |
|---|---|---|---|
| PostgreSQL | Chiffrement de volume (LUKS ou chiffrement du disque cloud) | TLS 1.3, `sslmode=verify-full` | KMS / Vault, rotation annuelle |
| Colonnes PII | `pgcrypto` (AES-256-GCM) en complément | TLS | Clé par locataire, dans Vault |
| MinIO | SSE-S3 (AES-256) | TLS 1.3 | Géré par MinIO KES |
| Sauvegardes | pgBackRest, chiffrement AES-256 | TLS | Clé distincte de celle de production |
| Redis | Pas de PII stockée (par conception) | TLS + `requirepass` | — |
| RabbitMQ | Files persistantes sur volume chiffré | TLS | — |
| Jetons JWT | — | HTTPS uniquement | Paire RSA-4096, rotation trimestrielle avec chevauchement |

### 11.4 Gestion des secrets

```mermaid
flowchart LR
    DEV["Développement<br/>.env (jamais commité)<br/>+ .env.example"] 
    CI["CI/CD<br/>GitHub Secrets<br/>+ environnements protégés"]
    PRD["Production<br/>HashiCorp Vault<br/>ou cloud secret manager"]
    K8S["Kubernetes<br/>External Secrets Operator<br/>→ Secret monté en volume"]
    PRD --> K8S
    GL["gitleaks<br/>pre-commit + CI"] -.bloque.-> DEV & CI
```

| Règle | Détail |
|---|---|
| Aucun secret dans Git | `gitleaks` en pre-commit **et** en CI ; un secret détecté fait échouer la fusion |
| Aucun secret en variable d'environnement en production | Montage en volume `tmpfs`, lecture au démarrage ; les variables d'environnement fuient dans les journaux et les dumps de processus |
| Rotation | Base de données 90 j, clés API 180 j, clés JWT 90 j avec chevauchement, secrets webhook 180 j |
| Chemin d'audit | Toute lecture de secret est journalisée par Vault |
| Rupture de verre | Procédure documentée en `docs/runbooks/break-glass.md`, compte dédié, usage alerté immédiatement |

### 11.5 Audit et journalisation

Deux journaux distincts, à ne pas confondre :

| Journal | Contenu | Rétention | Mutabilité |
|---|---|---|---|
| **`audit.event_log`** (PostgreSQL) | Actions métier : exclusion de ligne, override de prix, promotion de modèle, connexion, changement de permission | 10 ans | **Append-only strict** (`REVOKE UPDATE, DELETE`) |
| **Logs applicatifs** (JSON → Loki) | Requêtes HTTP, erreurs, durées, traces | 90 j | Rotation normale |

```sql
-- sql/oltp/audit.sql
CREATE TABLE audit.event_log (
    event_id        BIGINT GENERATED ALWAYS AS IDENTITY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor_type      TEXT NOT NULL CHECK (actor_type IN ('user','service','pipeline','system')),
    actor_id        TEXT NOT NULL,
    action          TEXT NOT NULL,
    reason          TEXT,
    row_ref         TEXT,
    hotel_key       BIGINT,
    request_id      TEXT,
    trace_id        TEXT,
    extra           JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- Chaînage cryptographique : chaque entrée référence le hash de la
    -- précédente. Une suppression ou une modification rompt la chaîne et
    -- devient détectable, même par un administrateur base de données.
    prev_hash       TEXT,
    entry_hash      TEXT NOT NULL,
    PRIMARY KEY (created_at, event_id)
) PARTITION BY RANGE (created_at);

CREATE OR REPLACE FUNCTION audit.compute_entry_hash() RETURNS TRIGGER AS $$
DECLARE last_hash TEXT;
BEGIN
    SELECT entry_hash INTO last_hash FROM audit.event_log
     ORDER BY created_at DESC, event_id DESC LIMIT 1;
    NEW.prev_hash  := last_hash;
    NEW.entry_hash := encode(digest(
        coalesce(last_hash,'') || NEW.created_at::text || NEW.actor_id ||
        NEW.action || coalesce(NEW.row_ref,'') || NEW.extra::text,
        'sha256'), 'hex');
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_audit_hash BEFORE INSERT ON audit.event_log
    FOR EACH ROW EXECUTE FUNCTION audit.compute_entry_hash();
```

Un job hebdomadaire revérifie la chaîne complète. Une rupture déclenche une alerte critique. Le chaînage n'empêche pas une altération, mais il la rend **détectable** — ce qui, pour un journal d'audit, est l'exigence réelle.

Actions obligatoirement auditées : connexion réussie et échouée, changement de rôle, `fct_pricing_override`, promotion et rétrogradation de modèle, exclusion de lignes, mise en quarantaine, export de données, accès à `dim_guest`, lecture de secret, exécution manuelle de DAG, modification de configuration.

### 11.6 Conformité RGPD

| Article | Exigence | Mise en œuvre |
|---|---|---|
| Art. 5 — Minimisation | Ne collecter que le nécessaire | Nom et e-mail hachés à l'ingestion ; aucun numéro de carte, jamais |
| Art. 5 — Limitation de conservation | Durées définies | Politique de §1.6, appliquée par job automatisé |
| Art. 15 — Droit d'accès | Export des données d'une personne | Endpoint `/api/v1/gdpr/export/{guest_pseudo_id}`, réservé au DPO, tracé |
| Art. 16 — Rectification | Correction | SCD Type 1 sur les attributs de qualité + entrée d'audit |
| Art. 17 — Effacement | « Droit à l'oubli » | **Crypto-effacement** — voir §11.7 |
| Art. 20 — Portabilité | Format lisible par machine | Export JSON structuré |
| Art. 25 — Protection dès la conception | — | Pseudonymisation à l'ingestion, RLS, moindre privilège |
| Art. 30 — Registre des traitements | Documentation | `docs/compliance/registre-traitements.md`, tenu à jour |
| Art. 32 — Sécurité | Chiffrement, contrôle d'accès | §11.2–11.4 |
| Art. 33 — Notification de violation | Sous 72 h | Procédure en `docs/runbooks/data-breach.md` |
| Art. 35 — AIPD | Analyse d'impact | Requise : profilage de clientèle à grande échelle |

### 11.7 Réconcilier « rien n'est jamais supprimé » avec le droit à l'effacement

C'est la tension la plus délicate de l'architecture, et elle mérite d'être traitée frontalement plutôt que contournée. Le principe fondateur du projet est l'immuabilité ; le RGPD accorde un droit à l'effacement. Ces deux exigences semblent incompatibles.

**Elles ne le sont pas, parce que le RGPD porte sur les données à caractère personnel, non sur les faits économiques.** Un hôtel a l'obligation légale de conserver ses écritures comptables pendant dix ans ; il n'a aucun droit de conserver indéfiniment le nom d'un client qui demande son effacement. La solution consiste donc à séparer les deux et à ne détruire que le lien.

```mermaid
flowchart LR
    subgraph AV["Avant la demande d'effacement"]
        A1["dim_guest<br/>guest_key = 8812<br/>guest_pseudo_id = HMAC(email, sel_locataire)<br/>country_code, loyalty_tier"]
        A2["vault : clé de pseudonymisation<br/>du locataire T-042"]
        A3["fct_room_night<br/>guest_key = 8812<br/>amt_room_revenue_eur = 189,00"]
    end
    subgraph AP["Après crypto-effacement"]
        B1["dim_guest<br/>guest_key = 8812<br/>guest_pseudo_id = NULL<br/>is_crypto_erased = true<br/>attributs PII purgés"]
        B2["clé DÉTRUITE<br/>→ réidentification impossible"]
        B3["fct_room_night<br/>guest_key = 8812 (inchangé)<br/>amt_room_revenue_eur = 189,00 (inchangé)"]
    end
    AV --> AP
```

Ce qui est détruit et ce qui est conservé :

| Élément | Sort | Motif |
|---|---|---|
| Clé de pseudonymisation (Vault) | **Détruite** | Sans elle, le pseudonyme ne peut plus être relié à une personne |
| `dim_guest.guest_pseudo_id` | Mis à `NULL` | Empêche tout rapprochement avec un nouveau calcul de hash |
| Attributs PII de `dim_guest` | Purgés (`country_code`, `language_code`, tout attribut identifiant) | Données personnelles |
| `dim_guest.guest_key` | **Conservé** | Clé technique sans signification personnelle après effacement |
| `fct_room_night`, `fct_reservation` (montants, dates, type de chambre) | **Conservés intégralement** | Faits économiques, obligation comptable, et base des modèles de prix |
| `audit.event_log` | **Conservé**, y compris l'enregistrement de l'effacement lui-même | L'auditabilité de l'effacement fait partie de la conformité |
| Bronze contenant le brut | **Réécrit** pour les seuls champs PII, avec entrée d'audit | Seule exception à l'immuabilité de Bronze, documentée comme telle |

L'exception sur Bronze est la seule brèche dans le principe d'immuabilité. Elle est **explicitement documentée**, techniquement encadrée (procédure dédiée, double validation, tracée), et juridiquement obligatoire. Un principe d'architecture qui prétendrait s'imposer au droit ne serait pas un principe, ce serait une négligence.

Conséquence analytique à assumer : après crypto-effacement, le client concerné disparaît des analyses RFM et de cohorte (son `guest_key` n'a plus d'attributs), mais son chiffre d'affaires reste dans le RevPAR et l'ADR. C'est exactement le comportement souhaitable.

### 11.8 Sauvegardes et reprise d'activité

| Objectif | Cible | Moyen |
|---|---|---|
| **RPO** (perte de données maximale) | 5 min | Archivage WAL continu vers MinIO/S3 |
| **RTO** (durée de rétablissement) | 1 h | Sauvegarde complète + PITR, restauration scriptée et répétée |
| Sauvegarde complète | Hebdomadaire (dimanche 02:00) | pgBackRest, chiffrée, compressée |
| Sauvegarde incrémentale | Quotidienne | pgBackRest |
| WAL | Continu | `archive_command` vers stockage objet |
| Lac de données | Versioning + réplication inter-région | Versioning MinIO / S3 |
| Configuration et infrastructure | Dans Git | Terraform, Helm, Kustomize |
| Artefacts de modèle | Répliqués | MinIO avec versioning |
| **Vérification de restauration** | **Hebdomadaire, automatisée** | `backup_verify_weekly` restaure sur une instance jetable et exécute une batterie de requêtes de contrôle |

La dernière ligne est celle qui compte. Une sauvegarde jamais restaurée n'est pas une sauvegarde : c'est une hypothèse. Le DAG `backup_verify_weekly` restaure réellement, compte les lignes de trois tables de référence, vérifie l'intégrité de la chaîne d'audit, puis détruit l'instance. Un échec est une alerte critique traitée comme un incident de production.

Scénarios de reprise documentés en `docs/runbooks/` : perte du primaire (bascule sur réplica en lecture, ~5 min), corruption logique (PITR à l'instant précédant l'incident), perte de région (restauration depuis la réplication inter-région, RTO 4 h), suppression accidentelle massive (les privilèges la rendent presque impossible ; sinon PITR), rançongiciel (sauvegardes immuables avec verrouillage d'objet, restauration hors ligne).

---

## 12. DevOps

### 12.1 Environnements

| Environnement | Objet | Données | Infrastructure | Déploiement |
|---|---|---|---|---|
| `local` | Développement | Données synthétiques (`generate_demo_data.py`) | Docker Compose | `make up` |
| `ci` | Tests automatisés | Jeux d'essai déterministes | Conteneurs éphémères GitHub Actions | Automatique |
| `staging` | Pré-production | Copie anonymisée de production (échantillon 10 %) | Kubernetes, 1 réplica | Automatique sur `main` |
| `production` | Service | Données réelles | Kubernetes, ≥ 3 réplicas, HA | Manuel après validation |

### 12.2 Docker

```dockerfile
# docker/api.Dockerfile — build multi-étapes, image finale minimale et non-root
FROM python:3.13-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY requirements/base.txt requirements/api.txt ./
# --require-hashes : refuse toute dépendance dont le hash ne correspond pas.
# C'est la protection contre la substitution de paquet en amont.
RUN python -m venv /opt/venv && /opt/venv/bin/pip install \
        --require-hashes -r api.txt

FROM python:3.13-slim AS runtime
RUN groupadd -r app -g 10001 && useradd -r -g app -u 10001 -s /sbin/nologin app \
 && apt-get update && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --chown=app:app app/ ./app/
COPY --chown=app:app api/ ./api/
COPY --chown=app:app engine/hotel_pricing_engine/ ./hotel_pricing_engine/
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1
ENTRYPOINT ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Points non négociables : utilisateur non-root (UID fixe pour la compatibilité `PodSecurityPolicy`), build multi-étapes (l'image finale ne contient pas de compilateur), `--require-hashes`, sonde de santé, aucun secret dans les couches d'image.

### 12.3 Composition des services

| Service | Image | Rôle | Réplicas prod |
|---|---|---|---|
| `nginx` | `nginx:1.27-alpine` | Reverse proxy, TLS, rate limiting | 2 |
| `api` | interne | FastAPI | 3–10 (HPA) |
| `worker-default` | interne | Celery, files courtes | 2–6 |
| `worker-heavy` | interne | Celery, entraînement et Spark | 1–3 |
| `beat` | interne | Planificateur Celery | 1 |
| `postgres` | `postgres:16-alpine` | OLTP + entrepôt | 1 primaire + 2 réplicas |
| `pgbouncer` | `pgbouncer:latest` | Pooling transactionnel | 2 |
| `redis` | `redis:7-alpine` | Cache, verrous | 1 + réplica |
| `rabbitmq` | `rabbitmq:3.13-management` | Broker | 3 (quorum) |
| `minio` | `minio/minio` | Lac de données | 4 (erasure coding) |
| `airflow-webserver` / `scheduler` / `worker` | `apache/airflow:2.9` | Orchestration | 1 / 2 / 2–8 |
| `superset` | `apache/superset` | BI | 2 |
| `prometheus` / `grafana` / `loki` / `otel-collector` | officielles | Observabilité | 1 / 1 / 1 / 2 |

### 12.4 CI/CD

```mermaid
flowchart TB
    PR["Pull Request"] --> L["Lint & format<br/>ruff · black · mypy --strict · sqlfluff"]
    L --> S["Sécurité<br/>bandit · pip-audit · gitleaks · trivy"]
    S --> U["Tests unitaires<br/>pytest -m unit · couverture ≥ 85 %"]
    U --> I["Tests d'intégration<br/>Postgres + Redis + MinIO éphémères"]
    I --> D["dbt<br/>parse · compile · build sur DuckDB · test"]
    D --> A["Validation DAGs<br/>import + détection de cycles + tests DAG"]
    A --> AR["Tests d'architecture<br/>import-linter : graphe acyclique"]
    AR --> B["Build images<br/>multi-arch, cache par couche"]
    B --> SC["Scan images<br/>trivy · échec sur CVE HIGH/CRITICAL"]
    SC --> ST["Déploiement staging<br/>automatique sur main"]
    ST --> E["Tests E2E<br/>Playwright + smoke API"]
    E --> MG["Migrations<br/>alembic upgrade head (dry-run puis réel)"]
    MG --> PD["Déploiement production<br/>VALIDATION MANUELLE"]
    PD --> SM["Smoke tests + surveillance 15 min"]
    SM -->|dégradation| RB["Rollback automatique"]
```

| Porte | Critère de blocage |
|---|---|
| Lint | Toute erreur `ruff`, `mypy --strict`, `sqlfluff` |
| Sécurité | CVE HIGH/CRITICAL, secret détecté, `bandit` HIGH |
| Couverture | < 85 % global, < 95 % sur `hotel_pricing_engine` |
| Tests dbt | Tout test de sévérité `error` |
| DAGs | Erreur d'import, cycle, absence de propriétaire ou de SLA |
| Architecture | Violation du graphe de dépendances |
| E2E | Tout scénario critique en échec |
| Production | **Validation humaine obligatoire** |

### 12.5 Migrations de base

| Règle | Motif |
|---|---|
| Toujours réversibles (`downgrade` implémenté et testé) | Un rollback à 3 h du matin ne s'improvise pas |
| Expand / contract en deux déploiements | Ajouter la colonne, déployer le code, migrer les données, retirer l'ancienne colonne — jamais tout en une fois |
| `CREATE INDEX CONCURRENTLY` | Un `CREATE INDEX` classique verrouille la table en écriture |
| Aucun `ALTER TABLE ... SET NOT NULL` direct sur grosse table | Ajouter un `CHECK NOT VALID`, valider ensuite en arrière-plan |
| `lock_timeout = 5s` dans les migrations | Échouer vite plutôt que bloquer la production |
| Testées sur volume représentatif en staging | Une migration de 30 s en dev peut prendre 40 min en prod |

### 12.6 Observabilité

| Signal | Outil | Contenu |
|---|---|---|
| Métriques | Prometheus | Latence HTTP (histogramme), taux d'erreur, connexions base, taille des files, durée des DAGs, lignes ingérées, score de qualité, MAE du modèle, taux d'override |
| Journaux | Loki | JSON structuré, corrélé par `trace_id` |
| Traces | Tempo (OTLP) | Requête HTTP → SQL → appel du moteur, bout en bout |
| Tableaux de bord | Grafana | Vue d'ensemble, API, pipeline, base, ML, coûts |
| Alertes | Alertmanager | Routage par sévérité vers Slack et PagerDuty |

Les quatre signaux dorés, complétés des métriques métier :

| Alerte | Condition | Sévérité |
|---|---|---|
| `ApiHighErrorRate` | taux de 5xx > 1 % sur 5 min | Critique |
| `ApiHighLatency` | p95 > 700 ms sur 10 min | Avertissement |
| `PipelineStalled` | aucune ingestion réussie depuis 26 h | Critique |
| `QualityGateFailed` | score < 0,80 | Critique |
| `ModelMaeDegraded` | MAE glissant 28 j > 1,2 × MAE de test | Élevée |
| `SilentDataLoss` | lignes ingérées < 30 % de la médiane 28 j | **Critique** |
| `DiskSpaceLow` | < 15 % libre | Élevée |
| `ReplicationLag` | > 60 s | Élevée |
| `BackupVerifyFailed` | échec de restauration | Critique |
| `AuditChainBroken` | rupture du chaînage de hash | **Critique** |

`SilentDataLoss` mérite d'exister séparément de `PipelineStalled`. Un pipeline qui tourne « avec succès » en ne ramenant que 10 % des lignes habituelles ne déclenche aucune alerte technique, et c'est précisément le mode de défaillance le plus long à découvrir.

---

## 13. Structure complète du projet

```
data-platform/
│
├── ARCHITECTURE.md                     # ce document
├── PROJECT_IMPLEMENTATION.md           # plan exécutable par un agent IA
├── README.md                           # démarrage en 5 minutes
├── Makefile                            # point d'entrée unique de toutes les commandes
├── pyproject.toml                      # métadonnées, ruff, mypy, pytest, coverage
├── .env.example                        # toutes les variables, valeurs factices
├── .gitignore  .dockerignore  .pre-commit-config.yaml
├── .importlinter                       # contrats du graphe de dépendances
│
├── app/                                # cœur applicatif (indépendant du transport)
│   ├── core/                           # config, logging, exceptions, cache, sécurité
│   ├── domain/                         # entités et règles métier pures
│   └── services/                       # orchestration : pricing, quality, reporting
│
├── api/                                # couche HTTP FastAPI
│   ├── main.py                         # création de l'application, middlewares
│   ├── deps/                           # injection : session DB, utilisateur, cache
│   ├── middleware/                     # request_id, erreurs RFC 9457, métriques
│   └── v1/
│       ├── routers/                    # auth · hotels · kpi · recommendations · admin
│       └── schemas/                    # entrées/sorties Pydantic v2
│
├── engine/
│   └── hotel_pricing_engine/           # SOCLE EXISTANT — bibliothèque pure, zéro I/O
│       ├── ingestion/                  # loaders.py · cleaning.py
│       ├── models/                     # segmentation.py · forecast.py
│       ├── pricing/                    # demand_curve.py · optimizer.py (nouveau)
│       ├── stats/                      # anova.py
│       ├── audit/                      # log.py
│       ├── demo/                       # generate_demo_data.py
│       └── pipeline.py
│
├── pipelines/
│   ├── contracts/                      # schémas Pydantic v2 versionnés par source
│   ├── extract/                        # base.py + un module par source
│   ├── transform/                      # transformations Polars/Spark hors dbt
│   ├── load/                           # écriture lac, COPY binaire Postgres
│   └── quality/                        # règles, scoring, outliers, quarantaine
│
├── dags/
│   ├── ingestion/  quality/  ml/  reporting/  maintenance/
│   └── common/                         # callbacks, alerting, helpers partagés
│
├── dbt/
│   ├── dbt_project.yml  profiles.yml  packages.yml
│   ├── models/
│   │   ├── staging/                    # stg_<source>__<entité>
│   │   ├── intermediate/               # int_<domaine>__<verbe>
│   │   └── marts/
│   │       ├── core/                   # dim_* · fct_*
│   │       ├── revenue/                # mart_revenue__*
│   │       ├── pricing/                # mart_pricing__*
│   │       └── ml/                     # mart_ml_features
│   ├── snapshots/                      # SCD2
│   ├── macros/                         # safe_divide, surrogate_key, cross-adapter
│   ├── seeds/                          # channel_mapping, room_category, holidays
│   └── tests/                          # tests singuliers (revpar = adr × occ, etc.)
│
├── analytics/
│   ├── kpi/  descriptive/  timeseries/  cohorts/
│   ├── segmentation/  funnel/  rfm/  abc/  anomaly/
│
├── warehouse/
│   ├── ddl/                            # DDL de référence versionné
│   ├── seeds/                          # données de référence
│   └── macros/                         # fonctions SQL réutilisables
│
├── sql/
│   ├── oltp/                           # tables applicatives, rôles, RLS, audit
│   ├── warehouse/                      # étoile, partitions, index
│   ├── marts/                          # vues matérialisées
│   └── maintenance/                    # vacuum, reindex, partitions
│
├── notebooks/                          # exploration (nettoyés avant commit)
│
├── dashboards/
│   ├── superset/                       # exports YAML versionnés
│   ├── powerbi/                        # .pbit (templates, sans données)
│   └── looker/                         # définitions LookML
│
├── frontend/                           # Next.js 15 (si interface développée)
│   ├── app/  components/  lib/         # TanStack Query · Axios · Zod · shadcn/ui
│   └── package.json  tsconfig.json  tailwind.config.ts
│
├── scripts/                            # bootstrap, seed, backfill, restore, gdpr
├── config/
│   ├── env/                            # base.yaml · local · staging · production
│   ├── airflow/  dbt/  spark/  postgres/  nginx/
│
├── tests/
│   ├── unit/                           # rapides, sans I/O
│   ├── integration/                    # avec Postgres/Redis/MinIO éphémères
│   ├── e2e/                            # parcours complets
│   ├── dags/                           # validation des DAGs
│   └── fixtures/                       # jeux d'essai déterministes
│
├── docs/
│   ├── architecture/                   # ce document éclaté + diagrammes
│   ├── adr/                            # décisions d'architecture numérotées
│   ├── guides/                         # developpeur · data-analyst · data-engineer
│   ├── runbooks/                       # incidents, restauration, break-glass, RGPD
│   └── compliance/                     # registre des traitements, AIPD
│
├── docker/                             # Dockerfiles + docker-compose.*.yml
├── kubernetes/
│   ├── base/                           # manifests Kustomize
│   ├── overlays/{dev,staging,prod}/
│   └── helm/                           # chart de la plateforme
│
├── monitoring/
│   ├── prometheus/                     # prometheus.yml + règles d'alerte
│   ├── grafana/dashboards/             # JSON versionné
│   ├── alertmanager/  otel/
│
└── deployment/
    ├── terraform/                      # infrastructure (si cloud)
    ├── ansible/                        # provisionnement bare-metal
    └── ci/                             # workflows GitHub Actions
```

### Conventions de nommage

| Élément | Convention | Exemple |
|---|---|---|
| Module Python | `snake_case` | `demand_curve.py` |
| Classe | `PascalCase` | `IncrementalApiExtractor` |
| Fonction, variable | `snake_case` | `flag_outliers_by_segment` |
| Constante | `UPPER_SNAKE` | `MIN_OBS_PER_SEGMENT` |
| Table de staging | `stg_<source>__<entité>` | `stg_mews__bookings` |
| Table intermédiaire | `int_<domaine>__<verbe>` | `int_bookings__deduplicated` |
| Dimension | `dim_<entité>` (singulier) | `dim_room_type` |
| Fait | `fct_<événement>` | `fct_room_night` |
| Mart | `mart_<domaine>__<grain>` | `mart_revenue__daily` |
| Vue matérialisée | `mv_<sujet>` | `mv_kpi_daily_hotel` |
| Clé de substitution | `<entité>_key` | `hotel_key` |
| Clé naturelle | `<entité>_id` | `hotel_id` |
| Montant | `amt_<sujet>_<devise>` | `amt_room_revenue_eur` |
| Compte | `n_<sujet>` | `n_room_nights_sold` |
| Ratio / pourcentage | `<sujet>_rate` ou `pct_<sujet>` | `occupancy_rate` |
| Booléen | `is_` / `has_` | `is_excluded`, `has_sea_view` |
| Horodatage | `<verbe>_at` (TIMESTAMPTZ, UTC) | `created_at` |
| Date | `<sujet>_date` (DATE, local établissement) | `stay_date` |
| Colonne technique | préfixe `_` | `_loaded_at`, `_lineage_run_id` |
| DAG | `<domaine>_<action>_<fréquence>` | `pms_ingest_daily` |
| Tâche Airflow | `<verbe>_<objet>` | `extract_pms`, `assert_freshness` |
| Branche Git | `feat/` `fix/` `chore/` `docs/` + `<ticket>-<slug>` | `feat/DP-142-booking-curve` |
| Commit | Conventional Commits | `feat(pricing): plafond de capacité sur le prix optimal` |
| Endpoint | `kebab-case` pluriel | `/api/v1/booking-curve` |
| Métrique Prometheus | `<domaine>_<sujet>_<unité>` | `pipeline_rows_ingested_total` |

---

## 14. Génération du code

### 14.1 Standards imposés

| Aspect | Règle | Vérification |
|---|---|---|
| Version Python | 3.13+ | `pyproject.toml`, image Docker |
| Typage | Annotations complètes, `mypy --strict` | CI bloquante |
| Formatage | `ruff format` (line-length 100) | pre-commit + CI |
| Lint | `ruff` avec `E,F,W,I,N,UP,B,A,C4,DTZ,T20,SIM,ARG,PTH,PL,RUF` | CI bloquante |
| SQL | `sqlfluff` (dialecte `postgres`, puis `duckdb` pour dbt) | CI bloquante |
| Docstrings | Style Google, obligatoires sur tout public | `ruff` règle `D` |
| Commentaires | Expliquent le **pourquoi**, jamais le **quoi** | Revue de code |
| Fonctions | ≤ 50 lignes, ≤ 5 paramètres positionnels | `ruff` `PLR0913`, `C901` |
| Complexité cyclomatique | ≤ 10 | `ruff` `C901` |
| Aucun `print` | `structlog` uniquement | `ruff` `T20` |
| Dates | Toujours *aware*, jamais `datetime.now()` nu | `ruff` `DTZ` |
| Chemins | `pathlib`, jamais `os.path` | `ruff` `PTH` |
| Secrets | Jamais en dur | `gitleaks`, `bandit` |
| Dépendances | Épinglées avec hash | `pip-compile --generate-hashes` |

### 14.2 Pyramide de tests

| Niveau | Part | Outil | Durée cible | Contenu |
|---|---|---|---|---|
| Unitaires | 70 % | pytest | < 30 s | Fonctions pures : courbes, segmentation, ANOVA, atypiques, KPI |
| Propriétés | 5 % | Hypothesis | < 60 s | Invariants : le prix optimal est toujours dans les bornes, la somme des nuitées égale le total des séjours |
| Intégration | 20 % | pytest + testcontainers | < 5 min | Extracteurs, chargeurs, API, migrations, RLS |
| dbt | — | `dbt build` sur DuckDB | < 3 min | Schéma, tests singuliers, contrats |
| DAGs | — | pytest | < 30 s | Import, cycles, propriétaires, SLA |
| E2E | 5 % | pytest + Playwright | < 10 min | Fichier → Bronze → Gold → recommandation → API → écran |
| Charge | — | Locust | ponctuel | 200 utilisateurs simultanés, p95 < 400 ms |

Tests indispensables et souvent oubliés :

```python
# tests/unit/test_pricing_invariants.py
@given(
    a=st.floats(min_value=10, max_value=500),
    b=st.floats(min_value=-5.0, max_value=-0.01),
    capacity=st.integers(min_value=1, max_value=200),
    cost=st.floats(min_value=0, max_value=80),
)
def test_prix_optimal_respecte_toujours_la_capacite(a, b, capacity, cost):
    """Invariant : le prix retenu ne doit jamais impliquer de vendre plus de
    chambres qu'il n'en existe. Une violation signifierait des surventes."""
    curve = DemandCurve(segment_key="t", a=a, b=b, r2=0.8, n=50,
                        mean_rooms=a / 2, std_rooms=3.0)
    d = optimal_price_constrained(curve, n_rooms_available=capacity, marginal_cost=cost)
    assume(d.price is not None)
    assert curve.a + curve.b * d.price <= capacity + 1e-6


def test_prix_marge_superieur_au_prix_revenu_de_c_sur_2():
    """Vérifie la dérivation analytique de §9.4(a) : p*_marge = p*_revenu + c/2."""
    curve = DemandCurve("t", a=100.0, b=-0.4, r2=0.9, n=50, mean_rooms=50, std_rooms=4)
    d = optimal_price_constrained(curve, n_rooms_available=10_000, marginal_cost=30.0)
    assert d.price_margin_optimum == pytest.approx(d.price_revenue_optimum + 15.0, abs=0.01)


# tests/integration/test_tenant_isolation.py
async def test_un_locataire_ne_peut_jamais_lire_les_donnees_dun_autre(client, seed_two_tenants):
    """Le test de sécurité le plus important de la suite : il vérifie la RLS,
    pas seulement le filtrage applicatif."""
    token_a = await login(client, "rm@tenant-a.test")
    r = await client.get("/api/v1/hotels/HOTEL-OF-TENANT-B/kpi",
                         headers={"Authorization": f"Bearer {token_a}"})
    assert r.status_code == 404          # 404 et non 403 : ne pas révéler l'existence
    assert "HOTEL-OF-TENANT-B" not in r.text
```

### 14.3 Livrables de code par composant

| Composant | Fichiers principaux | Tests requis |
|---|---|---|
| Contrats | `pipelines/contracts/**/*.py` + JSON Schema exportés | Unitaires : cas valides, invalides, limites |
| Extracteurs | `pipelines/extract/{base,mews,cloudbeds,opera,rate_shop,events,weather}.py` | Intégration avec API simulée (`respx`) |
| Qualité | `pipelines/quality/{gate,rules,outliers,quarantine}.py` | Unitaires par règle + intégration de la porte |
| Chargeurs | `pipelines/load/{lake,postgres_copy}.py` | Intégration avec MinIO et Postgres éphémères |
| dbt | ~55 modèles, 12 snapshots, ~180 tests | `dbt build` en CI sur DuckDB |
| DDL | `sql/warehouse/*.sql`, `sql/oltp/*.sql` | Appliqué et vérifié en intégration |
| Moteur | `engine/hotel_pricing_engine/**` + `pricing/optimizer.py` | Couverture ≥ 95 %, tests de propriétés |
| Analytics | `analytics/**` | Unitaires sur jeux déterministes |
| API | `api/**`, ~18 endpoints | Intégration par endpoint + isolation de locataire |
| DAGs | 15 DAGs | Validation + tests de callbacks |
| Frontend | `frontend/**` | Vitest + Playwright sur les parcours critiques |
| Infra | Dockerfiles, compose, Helm, Kustomize | `docker compose config`, `helm lint`, `kubeconform` |
| Monitoring | Règles Prometheus, dashboards Grafana | `promtool check rules` |

### 14.4 Portabilité SQL entre moteurs

Le code dbt doit fonctionner sur DuckDB (dev), PostgreSQL (prod initiale) et BigQuery/Snowflake (échelle). Trois règles suffisent à l'obtenir :

1. **Aucune fonction spécifique à un moteur en dur.** Utiliser les macros de compatibilité `dbt` et `dbt_utils` : `{{ dbt.dateadd(...) }}`, `{{ dbt.datediff(...) }}`, `{{ dbt.current_timestamp() }}`, `{{ dbt_utils.generate_surrogate_key([...]) }}`. Les extraits de ce document qui écrivent `dateadd(...)` ou `date_trunc(...)` directement sont des **illustrations lisibles** ; le code du dépôt passe par les macros.
2. **Une macro maison par divergence irréductible**, avec dispatch par adaptateur :

```sql
-- dbt/macros/safe_divide.sql
{% macro safe_divide(numerator, denominator, precision=4) -%}
    round(cast({{ numerator }} as numeric) / nullif({{ denominator }}, 0), {{ precision }})
{%- endmacro %}

-- dbt/macros/month_sin.sql — garantit une définition identique à celle du moteur Python
{% macro month_sin(month_col) -%}
    sin(2 * {{ pi() }} * {{ month_col }} / 12.0)
{%- endmacro %}

{% macro pi() -%}
    {{ return(adapter.dispatch('pi', 'dataplatform')()) }}
{%- endmacro %}
{% macro default__pi() -%} pi() {%- endmacro %}
{% macro bigquery__pi() -%} acos(-1) {%- endmacro %}
```

3. **CI multi-adaptateurs.** `dbt build` est exécuté sur DuckDB **et** PostgreSQL à chaque PR. Une divergence est détectée au moment où elle est introduite, et non le jour de la migration.

---

## 15. Documentation

### 15.1 Ensemble documentaire

| Document | Destinataire | Contenu | Fréquence de mise à jour |
|---|---|---|---|
| `README.md` | Tous | Démarrage en 5 minutes, commandes essentielles | À chaque changement de mise en route |
| `ARCHITECTURE.md` | Ingénieurs, architectes | Ce document | À chaque décision structurante |
| `PROJECT_IMPLEMENTATION.md` | Agent IA, nouveaux arrivants | Plan d'exécution étape par étape | À chaque phase terminée |
| `docs/adr/NNNN-*.md` | Ingénieurs | Une décision, son contexte, ses conséquences | Une par décision, jamais modifiée (superseded) |
| `docs/guides/installation.md` | Ingénieurs | Local, staging, production | À chaque changement d'infrastructure |
| `docs/guides/deploiement.md` | Ingénieurs, SRE | Procédure, rollback, feature flags | Idem |
| `docs/guides/developpeur.md` | Développeurs | Mise en route, conventions, workflow, revue | Trimestrielle |
| `docs/guides/data-analyst.md` | Analystes | Dictionnaire de données, KPI, requêtes types, pièges d'additivité | À chaque nouveau mart |
| `docs/guides/data-engineer.md` | Data engineers | Ajouter une source, un modèle dbt, un DAG ; backfill | À chaque nouveau patron |
| `docs/guides/maintenance.md` | SRE | Tâches périodiques, partitions, vacuum, rotation | Semestrielle |
| `docs/guides/securite.md` | Tous | Politiques, gestion des secrets, signalement | Semestrielle |
| `docs/guides/scalabilite.md` | Architectes | Seuils de migration, plan de montée en charge | Annuelle |
| `docs/runbooks/*.md` | Astreinte | Un incident, une procédure | Après chaque incident |
| `docs/compliance/*` | DPO, juridique | Registre des traitements, AIPD, sous-traitants | Annuelle et à chaque nouveau traitement |
| Documentation dbt | Analystes | Générée : lignage, descriptions, tests | Automatique à chaque build |
| OpenAPI | Intégrateurs | Générée par FastAPI | Automatique |
| Cartes de modèle | Data scientists, conformité | Usage, limites, populations fragiles | À chaque promotion |

### 15.2 Règles de documentation

| Règle | Détail |
|---|---|
| La documentation vit avec le code | Même dépôt, même PR, même revue |
| Toute colonne de mart est décrite | Un test dbt échoue si `description` est vide sur un modèle de mart |
| Un ADR par décision structurante | Format : contexte, options, décision, conséquences, statut |
| Les diagrammes sont du code | Mermaid dans Markdown — versionnable, *diffable*, jamais une image opaque |
| Documenter l'échec, pas seulement le succès | Les runbooks décrivent des pannes réelles, pas des scénarios théoriques |
| Un exemple exécutable par guide | Les commandes des guides sont testées en CI (`make docs-test`) |
| Les limites connues sont écrites | §9.5 sur l'endogénéité en est l'exemple : une limite tue plus vite une plateforme quand elle est cachée que quand elle est documentée |

### 15.3 Squelette d'ADR

```markdown
# ADR-0012 — Conserver GradientBoostingRegressor plutôt qu'adopter XGBoost

- **Statut** : accepté
- **Date** : 2026-07-30
- **Décideurs** : architecte data, data scientist, propriétaire du TFM

## Contexte
Le cahier des charges de la plateforme mentionne XGBoost et LightGBM. Le suivi
de projet du moteur existant impose `GradientBoostingRegressor` de scikit-learn
et exclut explicitement XGBoost, par continuité avec le travail académique validé.

## Options
1. Conserver `GradientBoostingRegressor` pour le modèle de demande.
2. Migrer vers XGBoost pour la performance.
3. Modèle hybride : sklearn pour la demande, LightGBM pour les modèles annexes.

## Décision
Option 3. Le modèle central de demande reste `GradientBoostingRegressor`.
Les nouveaux cas d'usage sans contrainte de continuité (annulation, fraude)
peuvent utiliser LightGBM. `HistGradientBoostingRegressor` est identifié comme
première évolution acceptable si la contrainte de performance devient bloquante,
puisqu'il reste dans scikit-learn.

## Conséquences
- **Positif** : continuité méthodologique préservée, résultats du TFM reproductibles,
  une seule bibliothèque ML à maintenir sur le chemin critique.
- **Négatif** : entraînement 10 à 50× plus lent qu'une alternative histogramme ;
  atténué par un entraînement hebdomadaire et non quotidien.
- **À surveiller** : si la durée d'entraînement dépasse 2 h, rouvrir cette décision.
```

---

## Annexe A — Dette technique identifiée dans le moteur existant

Relecture complète des 28 fichiers de `hotel_pricing_engine.zip`. Le code est propre, cohérent et réellement testé — ce qui est rare. Les points ci-dessous ne sont pas des défauts de qualité mais des écarts entre un prototype validé et un service en production.

> **Référence de non-régression vérifiée.** Le pipeline a été réexécuté sur les 15 330 lignes de démonstration : `MAE train = 3,12` et `MAE test = 3,17`, soit exactement les valeurs annoncées dans `suivi_projet.md`. Cette exécution constitue la référence du test de non-régression de la tâche T4.12 : toute correction du moteur doit reproduire ces valeurs à ±0,10 près.

| # | Constat | Fichier | Sévérité | Correction | Section |
|---|---|---|---|---|---|
| A1 | Seuil d'atypiques ±3σ **global** : **mesuré à 0 exclusion sur 15 330 lignes**. Bornes [−72,6 ; 509,8] contre une amplitude réelle [21,7 ; 503,9]. σ global = 2,5× σ intra-segment → effet de masquage, la règle n'a aucun pouvoir de détection | `ingestion/cleaning.py` règle 3 | **Élevée** (justesse) | Médiane/MAD **par segment**, seuil 3,5 | §2.3 |
| A2 | Journalisation d'exclusion en `iterrows()` : ~288 k itérations/jour à l'échelle cible | `ingestion/cleaning.py` fin | **Élevée** (perf) | `record_batch` vectorisé + `COPY` | §10.7 |
| A3 | Prix optimal maximise le **revenu**, pas la marge | `pricing/demand_curve.py` | **Élevée** (métier) | `p* = −a/(2b) + c/2` | §9.4a |
| A4 | Aucun plafond de capacité : le prix optimal peut impliquer une survente | `pricing/demand_curve.py` | **Élevée** (métier) | `p_capacity = (capacity − a)/b` | §9.4b |
| A5 | Élasticité estimée sur données observationnelles : biais d'endogénéité, `b` sous-estimé en valeur absolue | `pricing/demand_curve.py` | **Élevée** (méthodologie) | Segmentation plus fine, contrôles, puis expérimentation | §9.5 |
| A6 | `MIN_OBS_PER_SEGMENT = 5` : très faible pour ajuster une droite à 2 paramètres | `models/segmentation.py` | Moyenne | Conserver 5 pour l'existence, exiger 20 pour l'affichage sans avertissement | §7.6 |
| A7 | `general_seasonal_pattern()` définie mais jamais appelée : le repli des segments non fiables n'est pas implémenté | `models/segmentation.py`, `pipeline.py` | Moyenne | Brancher le repli dans le pipeline | — |
| A8 | ANOVA `f_oneway` sans vérification de normalité ni d'homoscédasticité | `stats/anova.py` | Moyenne | Ajouter Kruskal–Wallis et Levene, signaler la violation d'hypothèses | §7.3 |
| A9 | `OneHotEncoder` importé mais non utilisé ; `get_dummies` employé à la place. **Reproduit** : entraînement sur 2 catégories → colonnes `[…, room_Interior, room_Vista al mar]` ; inférence sur 1 catégorie → `predict()` lève `ValueError: The feature names should match those that were passed during fit` | `models/forecast.py` | **Élevée** (bug latent confirmé) | `OneHotEncoder(handle_unknown='ignore')` persisté avec le modèle, ou schéma de colonnes figé | §9.3 |
| A10 | `on_the_books` réduit à une colonne unique : la courbe de réservation est perdue | `models/forecast.py`, `pipeline.py` | **Élevée** (valeur) | `fct_booking_curve` avec `snapshot_date` | §3.3 |
| A11 | `CORS allow_origins=["*"]` | `api.py` | **Élevée** (sécurité) | Liste blanche par environnement | §5 |
| A12 | Aucune authentification sur `/analyze` | `api.py` | **Élevée** (sécurité) | JWT + scope `analyze:write` | §5.3 |
| A13 | Message d'exception source renvoyé au client (`HTTPException(422, f"...{e}")`) : fuite d'information interne | `api.py` | Moyenne (sécurité) | Message générique + `request_id`, détail dans les logs | §5.5 |
| A14 | Aucune limite de taille de fichier en upload | `api.py` | Moyenne (DoS) | Limite Nginx (100 Mo) + validation applicative | §5 |
| A15 | Le pipeline complet est réexécuté à chaque appel `/analyze` (ingestion + entraînement) : plusieurs secondes à plusieurs minutes en synchrone | `api.py` | Moyenne (perf) | `202 Accepted` + Celery + polling de tâche | §5.1 |
| A16 | Audit en JSONL sur disque local : perdu au redémarrage d'un conteneur | `audit/log.py` | **Élevée** (auditabilité) | Table `audit.event_log` append-only chaînée | §11.5 |
| A17 | `AuditLog.record` ouvre et ferme le fichier à chaque appel | `audit/log.py` | Moyenne (perf) | Écriture par lot | §10.7 |
| A18 | Chemin `pipeline_audit.jsonl` relatif au répertoire courant | `pipeline.py` | Faible | Chemin configuré, injecté |§14 |
| A19 | `COLUMN_MAP` en constante de module (noms de colonnes espagnols codés en dur) | `pipeline.py` | Faible | Configuration par établissement en base | §2.2 |
| A20 | Commentaires et messages mêlant français, espagnol et anglais | tous | Faible | Français pour la documentation, anglais pour les identifiants de code | §14.1 |
| A21 | Répertoire parasite `{ingestion,models,...}` dans l'archive (accolade shell non développée) | archive | Faible | À supprimer | — |
| A22 | Aucun test automatisé livré, alors que le README affirme « testé » | absence de `tests/` | **Élevée** | Pyramide de tests, couverture ≥ 95 % sur le moteur | §14.2 |
| A23 | `float` pour les montants monétaires | partout | Moyenne | `Decimal` / `NUMERIC(12,2)` aux frontières et en base | §4.3 |
| A24 | Aucun plafond de variation journalière ni contrôle de cohérence de grille tarifaire | `pricing/` | Moyenne (métier) | Bornes métier dans `optimizer.py` | §9.4c |

**Priorisation recommandée.** Corriger dans l'ordre : A11, A12 (sécurité, exploitables immédiatement) → A9, A16 (bugs latents produisant des résultats faux) → A1, A3, A4 (justesse des prix, impact direct sur le revenu) → A22 (filet de sécurité pour tout le reste) → A2, A17 (performance) → le reste.

---

## Annexe B — Registre des décisions d'architecture (ADR)

| N° | Décision | Statut | Section |
|---|---|---|---|
| 0001 | Architecture medallion Bronze/Silver/Gold sur lac Parquet | Accepté | §1.4, §3.1 |
| 0002 | ELT avec dbt plutôt qu'ETL en Python | Accepté | §2.1 |
| 0003 | Airflow comme orchestrateur (marché de l'emploi vs Dagster) | Accepté | §1.7 |
| 0004 | PostgreSQL comme entrepôt initial, migration colonnaire sur seuils objectifs | Accepté | §3.6 |
| 0005 | MinIO/S3 + Parquet pour l'historique intégral | Accepté | §3.1 |
| 0006 | Le moteur ML reste une bibliothèque pure, sans I/O | Accepté | §1.3 |
| 0007 | `fct_price_recommendation` strictement append-only, garanti par les privilèges | Accepté | §2.5, §11.2 |
| 0008 | Quarantaine plutôt que rejet des lignes invalides | Accepté | §1.4 |
| 0009 | Exclusion logique (`is_excluded`), jamais de suppression physique | Accepté | §1.6 |
| 0010 | Détection d'atypiques robuste par segment (médiane/MAD) | Accepté | §2.3 |
| 0011 | Découpage temporel obligatoire pour l'évaluation des modèles | Accepté | §9.3 |
| 0012 | Conserver `GradientBoostingRegressor`, LightGBM autorisé sur les modèles annexes | Accepté | §9.2 |
| 0013 | Prix optimal = optimum de marge, plafonné par la capacité et borné métier | Accepté | §9.4 |
| 0014 | Aucune promotion automatique de modèle | Accepté | §9.6 |
| 0015 | Pagination par curseur, `OFFSET` interdit au-delà de 10 000 lignes | Accepté | §5.4 |
| 0016 | `403` et `404` avec corps identique pour ne pas révéler l'existence | Accepté | §5.5 |
| 0017 | Row-Level Security en défense en profondeur du cloisonnement applicatif | Accepté | §5.3, §11.2 |
| 0018 | Crypto-effacement pour concilier immuabilité et RGPD art. 17 | Accepté | §11.7 |
| 0019 | Journal d'audit chaîné par hash, append-only par privilège | Accepté | §11.5 |
| 0020 | Vérification hebdomadaire de restauration de sauvegarde | Accepté | §11.8 |
| 0021 | Aucune logique métier dans les outils BI | Accepté | §8.1 |
| 0022 | `jit = off` sur PostgreSQL pour la prévisibilité de latence | Accepté | §10.8 |
| 0023 | Clés étrangères désactivées en production sur les faits de snapshot, compensées par les tests dbt | Accepté | §4.2 |
| 0024 | Flocon limité à deux branches (géographie, catégorie de chambre) | Accepté | §3.4 |
| 0025 | Portabilité SQL par macros dbt + CI multi-adaptateurs | Accepté | §14.4 |

---

*Fin du document. Le plan d'exécution correspondant se trouve dans `PROJECT_IMPLEMENTATION.md`.*
