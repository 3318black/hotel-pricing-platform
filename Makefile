# Plateforme Data — Tarification Hôtelière Dynamique
# Point d'entrée unique. `make help` liste toutes les cibles.

SHELL := /bin/bash
.DEFAULT_GOAL := help
COMPOSE := docker compose -f docker/docker-compose.yml --env-file .env
DBT := cd dbt && dbt
PY := python

.PHONY: help
help: ## Affiche cette aide
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2}'

# ─── Mise en route ────────────────────────────────────────────────────────
.PHONY: bootstrap
bootstrap: ## Installe les dépendances et les hooks pre-commit
	test -f .env || cp .env.example .env
	$(PY) -m pip install --upgrade pip pip-tools
	$(PY) -m pip install -r requirements/dev.txt -r requirements/api.txt \
	                     -r requirements/pipelines.txt -r requirements/engine.txt
	pre-commit install && pre-commit install --hook-type commit-msg

.PHONY: lock
lock: ## Régénère les requirements verrouillés avec hashes
	# constraints.txt d'abord : compilées isolément, les couches divergent sur
	# leurs dépendances transitives partagées et deviennent non installables
	# ensemble. Ce jeu de versions unique les réconcilie.
	pip-compile --strip-extras --resolver=backtracking \
	  --output-file requirements/constraints.txt requirements/all.in
	for f in base api engine pipelines analytics dev; do \
	  pip-compile --generate-hashes --resolver=backtracking \
	    --constraint requirements/constraints.txt \
	    --output-file requirements/$$f.txt requirements/$$f.in; \
	done

# ─── Services ─────────────────────────────────────────────────────────────
.PHONY: up down ps logs restart
up: ## Démarre tous les services
	$(COMPOSE) up -d
	@echo "En attente des healthchecks..." && sleep 10 && $(COMPOSE) ps
down: ## Arrête les services (volumes conservés)
	$(COMPOSE) down
down-hard: ## Arrête et purge les volumes
	$(COMPOSE) down -v
ps: ## État des services
	$(COMPOSE) ps
logs: ## Logs d'un service : make logs SERVICE=api
	$(COMPOSE) logs -f $(SERVICE)
restart: ## Redémarre un service : make restart SERVICE=api
	$(COMPOSE) restart $(SERVICE)

.PHONY: api worker beat airflow superset frontend
api: ## Lance l'API en rechargement à chaud
	uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
worker: ## Lance un worker Celery
	celery -A app.worker worker -Q default,heavy -l INFO --concurrency=4
beat: ## Lance le planificateur Celery
	celery -A app.worker beat -l INFO
airflow: ## Ouvre Airflow
	@echo "http://localhost:8080"
superset: ## Ouvre Superset
	@echo "http://localhost:8088"
frontend: ## Lance le frontend Next.js
	cd frontend && npm run dev

# ─── Base de données ──────────────────────────────────────────────────────
.PHONY: migrate migrate-down migrate-sql warehouse-ddl partitions seed
migrate: ## Applique les migrations Alembic
	alembic upgrade head
migrate-down: ## Annule la dernière migration
	alembic downgrade -1
migrate-sql: ## Dry-run : affiche le SQL sans l'appliquer
	alembic upgrade head --sql
warehouse-ddl: ## Applique le DDL de l'entrepôt (idempotent)
	for f in sql/warehouse/*.sql; do echo ">> $$f"; psql "$$DATABASE_URL_SYNC" -v ON_ERROR_STOP=1 -f $$f; done
partitions: ## Crée les partitions à venir (pg_partman)
	psql "$$DATABASE_URL_SYNC" -v ON_ERROR_STOP=1 -f sql/maintenance/create_partitions.sql
seed: ## Génère les données de démo et charge le référentiel
	$(PY) -m engine.hotel_pricing_engine.demo.generate_demo_data
	$(PY) scripts/seed_reference_data.py

# ─── dbt ──────────────────────────────────────────────────────────────────
.PHONY: dbt-deps dbt-seed dbt-build dbt-build-pg dbt-test dbt-docs dbt-snapshot
dbt-deps: ## Installe les packages dbt
	$(DBT) deps
dbt-seed: ## Charge les seeds
	$(DBT) seed --target $${DBT_TARGET:-duckdb_dev}
dbt-build: ## Build complet sur DuckDB (dev)
	$(DBT) build --target duckdb_dev
dbt-build-pg: ## Build complet sur PostgreSQL
	$(DBT) build --target postgres_local
dbt-test: ## Exécute les tests dbt
	$(DBT) test --target $${DBT_TARGET:-duckdb_dev}
dbt-snapshot: ## Exécute les snapshots SCD2
	$(DBT) snapshot --target $${DBT_TARGET:-duckdb_dev}
dbt-docs: ## Génère et sert la documentation dbt
	$(DBT) docs generate && $(DBT) docs serve

# ─── Tests ────────────────────────────────────────────────────────────────
.PHONY: test test-unit test-integration test-e2e test-dags test-cov test-engine test-load test-frontend
test: ## Toute la suite de tests
	pytest
test-unit: ## Tests unitaires (< 30 s)
	pytest -m unit -n auto
test-integration: ## Tests d'intégration (testcontainers)
	pytest -m integration
test-e2e: ## Tests de bout en bout
	pytest -m e2e
test-dags: ## Validation des DAGs Airflow
	pytest tests/dags -v
test-cov: ## Couverture avec rapport HTML
	pytest --cov --cov-report=html --cov-report=term --cov-fail-under=85
test-engine: ## Couverture du moteur (seuil 95 %)
	pytest tests/unit/engine --cov=engine --cov-fail-under=95
test-critical: ## Les tests les plus importants uniquement
	pytest -k "tenant_isolation or leakage or append_only or audit_chain or capacity" -v
test-load: ## Test de charge (200 utilisateurs, 5 min)
	locust -f tests/load/locustfile.py --headless -u 200 -r 20 -t 5m --host http://localhost:8000
test-frontend: ## Tests frontend
	cd frontend && npm run test && npx playwright test

# ─── Qualité et sécurité ──────────────────────────────────────────────────
.PHONY: lint format typecheck arch security sbom contracts-check sql-lint
lint: ## Lint complet (bloquant en CI)
	ruff check .
	ruff format --check .
	mypy .
	sqlfluff lint sql/ || true
format: ## Formate et corrige automatiquement
	ruff format .
	ruff check --fix .
	sqlfluff fix sql/ --force
typecheck: ## Vérification de types stricte
	mypy --strict .
arch: ## Vérifie les contrats du graphe de dépendances
	PYTHONPATH=engine lint-imports
security: ## Analyse de sécurité
	bandit -r app api pipelines -q
	pip-audit
	gitleaks detect --no-git --redact --config .gitleaks.toml
sbom: ## Génère le SBOM CycloneDX
	cyclonedx-py environment -o sbom.json
contracts-check: ## Vérifie que les JSON Schema sont à jour
	$(PY) scripts/export_contract_schemas.py --check
sql-lint: ## Lint SQL
	sqlfluff lint sql/ dbt/models/

# ─── Opérations ───────────────────────────────────────────────────────────
.PHONY: backfill quality-report recompute-prices model-promote backup restore-verify audit-verify
backfill: ## Backfill : make backfill FROM=2026-01-01 TO=2026-03-31 SOURCE=mews
	$(PY) scripts/backfill.py --from $(FROM) --to $(TO) --source $(SOURCE)
quality-report: ## Rapport qualité : make quality-report DATE=2026-07-30
	$(PY) scripts/quality_report.py --date $(DATE)
recompute-prices: ## Recalcul : make recompute-prices HOTEL=H1 HORIZON=400
	$(PY) scripts/recompute_prices.py --hotel $(HOTEL) --horizon $(HORIZON)
model-promote: ## Promotion de modèle (confirmation interactive requise)
	$(PY) scripts/promote_model.py --run-id $(RUN_ID) --interactive
backup: ## Sauvegarde complète
	pgbackrest --stanza=dataplatform --type=full backup
restore-verify: ## Restauration réelle sur instance jetable
	$(PY) scripts/restore_verify.py
audit-verify: ## Vérifie la chaîne de hash du journal d'audit
	psql "$$DATABASE_URL_SYNC" -c "select audit.verify_chain();"
gdpr-export: ## Export RGPD : make gdpr-export GUEST=pseudo_abc
	$(PY) scripts/gdpr.py export --guest $(GUEST)
gdpr-erase: ## Crypto-effacement RGPD (double validation)
	$(PY) scripts/gdpr.py erase --guest $(GUEST) --confirm

# ─── Déploiement ──────────────────────────────────────────────────────────
.PHONY: build-images scan-images deploy-staging deploy-prod smoke-test
build-images: ## Construit toutes les images
	docker build -f docker/api.Dockerfile     -t dataplatform/api:local .
	docker build -f docker/worker.Dockerfile  -t dataplatform/worker:local .
	docker build -f docker/airflow.Dockerfile -t dataplatform/airflow:local .
scan-images: ## Scan de vulnérabilités (bloquant sur HIGH/CRITICAL)
	trivy image --severity HIGH,CRITICAL --exit-code 1 dataplatform/api:local
deploy-staging: ## Déploie en staging
	kubectl apply -k kubernetes/overlays/staging
	kubectl -n dataplatform-staging rollout status deploy/api --timeout=300s
deploy-prod: ## Déploie en production (validation manuelle en amont)
	helm upgrade --install dataplatform kubernetes/helm/dataplatform \
	  -f kubernetes/helm/values.production.yaml \
	  --namespace dataplatform-prod --atomic --timeout 10m
smoke-test: ## Smoke tests : make smoke-test ENV=production
	$(PY) scripts/smoke_test.py --env $(ENV)

# ─── Documentation ────────────────────────────────────────────────────────
.PHONY: docs-test
docs-test: ## Vérifie que les commandes des guides fonctionnent
	$(PY) scripts/test_doc_commands.py
