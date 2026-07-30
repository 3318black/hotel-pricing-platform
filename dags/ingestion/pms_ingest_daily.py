"""Ingestion quotidienne des PMS vers Bronze.

Une tâche mappée par système PMS : le partitionnement isole les pannes, un
Cloudbeds indisponible n'empêche pas Mews.

Le point le plus important de ce DAG est `assert_freshness`. Une extraction qui
retourne HTTP 200 avec une liste vide — identifiants expirés, curseur corrompu,
filtre trop restrictif — est le mode de défaillance le plus coûteux d'un
pipeline, parce qu'il ne produit AUCUNE erreur. Les dashboards se figent sur les
chiffres de la veille et personne ne s'en aperçoit avant plusieurs jours.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException
from airflow.models.baseoperator import chain
from airflow.operators.empty import EmptyOperator

from dags.common.callbacks import alert_slack_and_pagerduty, notify_sla_breach
from pipelines.extract.registry import build_extractor

PMS_SYSTEMS = ["mews", "cloudbeds", "opera"]

# Au-delà de 5 % de lignes en quarantaine, le contrat a probablement changé côté
# source. Continuer serait ingérer une donnée qu'on ne comprend plus.
MAX_QUARANTINE_RATIO = 0.05

DEFAULT_ARGS: dict[str, Any] = {
    "owner": "data-platform",
    "retries": 3,
    "retry_delay": pendulum.duration(minutes=5),
    "retry_exponential_backoff": True,
    "max_retry_delay": pendulum.duration(minutes=30),
    "email_on_failure": False,  # l'alerting passe par le callback, pas par SMTP
    "on_failure_callback": alert_slack_and_pagerduty,
}


@dag(
    dag_id="pms_ingest_daily",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,  # backfill explicite uniquement, via scripts/backfill.py
    max_active_runs=1,  # jamais deux ingestions concurrentes sur le même curseur
    default_args=DEFAULT_ARGS,
    sla_miss_callback=notify_sla_breach,
    dagrun_timeout=pendulum.duration(minutes=45),
    tags=["ingestion", "bronze", "critical-path"],
    doc_md=__doc__,
)
def pms_ingest_daily() -> None:
    """Extrait les réservations et l'inventaire de chaque PMS vers Bronze."""
    start = EmptyOperator(task_id="start")

    @task(
        task_id="extract_pms",
        max_active_tis_per_dag=4,
        execution_timeout=pendulum.duration(minutes=35),
        sla=pendulum.duration(minutes=35),
    )
    def extract_pms(pms_system: str, **context: Any) -> dict[str, Any]:
        """Extrait un système PMS et écrit en Bronze.

        Le curseur n'avance qu'APRÈS confirmation d'écriture : une interruption
        au milieu de la pagination est rejouable sans doublon.
        """
        extractor = build_extractor(pms_system)
        stats = asyncio.run(extractor.run(run_id=context["run_id"]))
        return {
            "source": pms_system,
            "n_valid": stats.n_valid,
            "n_quarantined": stats.n_quarantined,
            "cursor_after": stats.cursor_after,
            "duration_s": stats.duration_s,
        }

    @task(task_id="assert_freshness")
    def assert_freshness(all_stats: list[dict[str, Any]]) -> None:
        """Échoue explicitement sur les défaillances silencieuses.

        Raises:
            AirflowFailException: si une source ramène zéro ligne, ou si le taux
                de quarantaine dépasse le seuil.
        """
        problems: list[str] = []

        for s in all_stats:
            total = s["n_valid"] + s["n_quarantined"]

            if s["n_valid"] == 0:
                problems.append(
                    f"{s['source']} : 0 ligne valide ingérée. Vérifier les "
                    "identifiants, le curseur et le format de réponse."
                )
                continue

            ratio = s["n_quarantined"] / max(total, 1)
            if ratio > MAX_QUARANTINE_RATIO:
                problems.append(
                    f"{s['source']} : {s['n_quarantined']}/{total} lignes en "
                    f"quarantaine ({ratio:.1%} > {MAX_QUARANTINE_RATIO:.0%}). "
                    "Le contrat a probablement changé côté source."
                )

        if problems:
            raise AirflowFailException(" | ".join(problems))

    stats = extract_pms.expand(pms_system=PMS_SYSTEMS)
    chain(start, stats, assert_freshness(stats))


pms_ingest_daily()
