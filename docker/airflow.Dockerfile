FROM apache/airflow:2.9.3-python3.11
# Airflow 2.9 ne supporte pas encore Python 3.13 : le conteneur d'orchestration
# reste en 3.11, les tâches lourdes sont déléguées aux workers Celery en 3.13.
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev git && rm -rf /var/lib/apt/lists/*
USER airflow
COPY requirements/airflow.in /tmp/airflow.in
RUN pip install --no-cache-dir -r /tmp/airflow.in \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-2.9.3/constraints-3.11.txt"
COPY --chown=airflow:root dags/ /opt/airflow/dags/
COPY --chown=airflow:root dbt/ /opt/airflow/dbt/
COPY --chown=airflow:root pipelines/ /opt/airflow/pipelines/
ENV PYTHONPATH="/opt/airflow:${PYTHONPATH}"
