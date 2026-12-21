"""Example Airflow DAG: gate a pipeline on data-quality validation.

EXAMPLE ONLY — adapt paths, connections, and alerting to your own
Airflow deployment. The pattern that matters:

    extract -> validate (this kit) -> transform/load

If validation fails, the task raises, downstream tasks never run, and
Airflow's normal retry/alerting path pages a human — bad data is stopped
at the gate instead of being discovered by downstream consumers.

Configuration via environment variables:
    CNDPK_INPUT_PATH   JSON/CSV batch file to validate
    CNDPK_SCHEMA_PATH  JSON schema file for the batch
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

from cloud_native_data_platform_kit import validate_records
from cloud_native_data_platform_kit.cli import load_records

INPUT_PATH = os.environ.get(
    "CNDPK_INPUT_PATH", "/opt/airflow/data/incoming/orders.json")
SCHEMA_PATH = os.environ.get(
    "CNDPK_SCHEMA_PATH", "/opt/airflow/data/schemas/orders_schema.json")


def run_data_quality_check(**context) -> dict:
    """Validate the incoming batch; fail the task on a failing report."""
    with open(SCHEMA_PATH, encoding="utf-8") as handle:
        schema = json.load(handle)

    report = validate_records(load_records(INPUT_PATH), schema)
    print(json.dumps(report, indent=2, sort_keys=True))

    # Make the summary available to downstream tasks / callbacks.
    context["ti"].xcom_push(key="quality_report", value=report)

    if report["status"] != "pass":
        failed = [r for r in report["rules"] if not r["passed"]]
        raise ValueError(
            f"Data-quality check failed (score {report['score']}): "
            + "; ".join(
                f"{r['field']}.{r['rule']} ({r['failures']} failures)"
                for r in failed
            )
        )
    return report


def transform_and_load(**context) -> None:
    """Placeholder for the real transform/load step (Spark, dbt, SQL...)."""
    report = context["ti"].xcom_pull(
        task_ids="validate_incoming_batch", key="quality_report")
    print(f"Quality gate passed with score {report['score']}; "
          "proceeding to transform/load.")


default_args = {
    "owner": "data-platform",
    "retries": 1,
    "retry_delay": timedelta(minutes=5),
    # "email_on_failure": True,  # wire up your own alerting
}

with DAG(
    dag_id="example_data_quality_gate",
    description="Example: validate a batch before transform/load.",
    default_args=default_args,
    start_date=datetime(2026, 1, 1),
    schedule="@daily",
    catchup=False,
    tags=["example", "data-quality"],
) as dag:
    validate = PythonOperator(
        task_id="validate_incoming_batch",
        python_callable=run_data_quality_check,
    )

    load = PythonOperator(
        task_id="transform_and_load",
        python_callable=transform_and_load,
    )

    validate >> load
