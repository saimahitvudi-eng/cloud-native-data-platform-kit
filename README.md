# Cloud-Native Data Platform Kit

**Dependency-light reliability checks for cloud-native data platforms on AWS** —
batch data-quality validation, high-throughput service SLA / canary evaluation,
and ML feature-drift + promotion gates, in pure Python (standard library only,
Python 3.10+).

[![CI](https://github.com/saimahitvudi-eng/cloud-native-data-platform-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/saimahitvudi-eng/cloud-native-data-platform-kit/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

## Why this exists

Most data-platform incidents fall into three buckets, and downstream they all
look the same — *"the numbers are off"*:

1. **Bad input data** — nulls, type drift, stale files, duplicate deliveries
   flowing through ingestion into S3, Spark/EMR jobs, and warehouses.
2. **Service performance regressions** — a high-throughput API or pipeline
   stage gets slower or starts erroring after a deploy, and averages hide it.
3. **ML feature drift** — a model operationalized months ago quietly degrades
   because today's input distribution no longer looks like training data.

This kit turns each bucket into a small, automated, auditable gate that emits
a structured JSON report and a meaningful exit code — so the same check runs
unchanged in CI, an Airflow task, an S3-triggered Lambda, or a notebook.

## What's inside

| Module | What it does |
| --- | --- |
| `quality` | Schema-driven batch validation: required/null, type, numeric range, allowed values, uniqueness, and timestamp freshness checks, with a per-rule pass/fail report and a 0–100 quality score. |
| `sla` | Throughput (RPS), p50/p95/p99 latency, and error rate from request/pipeline-run records — plus a canary-vs-baseline comparison that returns a **promote / rollback** recommendation from configurable guardrails. |
| `mlops` | Feature drift via Population Stability Index (PSI), and a **promotion gate** combining drift + data quality + canary SLA into one go / no-go decision with explicit reasons. |
| `cli` | `cndpk` command-line interface over JSON/CSV inputs; exit code `0` = pass/promote/go, `2` = fail/rollback/no-go. |

## Architecture

```mermaid
flowchart LR
    subgraph Ingest["Ingestion"]
        S3["S3 landing bucket"]
        API["High-throughput services / APIs"]
    end

    subgraph Checks["cloud-native-data-platform-kit"]
        Q["quality<br/>batch validation"]
        S["sla<br/>throughput · p95 · errors<br/>canary comparison"]
        M["mlops<br/>PSI drift · promotion gate"]
    end

    subgraph Run["Where it runs"]
        AF["Airflow gate task"]
        LAM["Lambda on S3 event"]
        CI["CI/CD step"]
    end

    subgraph Out["Outputs"]
        R["JSON report + exit code"]
        CW["CloudWatch metric / alarm"]
        DEC{"promote / rollback<br/>go / no-go"}
    end

    S3 --> Q
    API --> S
    Q --> M
    S --> M
    Checks --> Run
    Run --> R
    R --> CW
    M --> DEC
    S --> DEC
```

## Quickstart

No dependencies to install for the core library. Clone, then run the demo
against the synthetic sample data:

```bash
git clone <repo-url>
cd cloud-native-data-platform-kit
python3 examples/run_demo.py
```

Or install the package and use the `cndpk` CLI:

```bash
python3 -m pip install .
cndpk --help
```

### 1. Validate a batch

```bash
cndpk quality \
  --input examples/data/orders.json \
  --schema examples/data/orders_schema.json \
  --reference-time 2026-12-21T12:00:00Z
```

```json
{
  "failed_rules": 0,
  "passed_rules": 21,
  "reference_time": "2026-12-21T12:00:00+00:00",
  "rules": [
    {
      "checked": 12,
      "detail": "batch must contain at least 1 records",
      "failing_record_indices": [],
      "failure_rate": 0.0,
      "failures": 0,
      "field": "__batch__",
      "passed": true,
      "rule": "min_records"
    }
  ],
  "score": 100.0,
  "status": "pass",
  "total_records": 12,
  "total_rules": 21
}
```

*(Rule list trimmed for readability; the full report contains one entry per rule.)*

The schema is declarative JSON — see
[`examples/data/orders_schema.json`](examples/data/orders_schema.json):

```json
{
  "fields": {
    "order_id":  {"type": "string", "required": true, "unique": true},
    "amount_usd": {"type": "number", "required": true, "min": 0, "max": 100000},
    "event_ts":  {"type": "timestamp", "required": true, "max_age_hours": 48}
  }
}
```

### 2. Evaluate an SLA / compare a canary

```bash
cndpk sla --input examples/data/sla_canary.csv
```

```json
{
  "error_rate": 0.016667,
  "errors": 2,
  "latency_ms": {
    "count": 120,
    "max": 217.61,
    "mean": 118.965,
    "min": 36.17,
    "p50": 118.775,
    "p95": 168.984,
    "p99": 193.426
  },
  "requests": 120,
  "successes": 118,
  "throughput_rps": 2.0168,
  "window_seconds": 59.5
}
```

```bash
cndpk canary \
  --baseline examples/data/sla_baseline.json \
  --canary examples/data/sla_canary.json
# -> "recommendation": "promote"
#    p95 regression -0.147% (limit 10%), error-rate increase 0.0 (limit 0.01),
#    throughput ratio 1.0 (minimum 0.9)
```

Guardrails are configurable: `--max-p95-regression-pct`,
`--max-error-rate-increase`, `--min-throughput-ratio`.

### 3. Measure feature drift and run the promotion gate

```bash
cndpk drift \
  --baseline examples/data/features_baseline.json \
  --current examples/data/features_current.json
```

```json
{
  "features": {
    "basket_value_usd": {"level": "stable", "psi": 0.037922},
    "events_per_session": {"level": "moderate", "psi": 0.106006},
    "session_duration_sec": {"level": "moderate", "psi": 0.155064}
  },
  "features_only_in_one_side": [],
  "max_psi": 0.155064,
  "status": "moderate_drift",
  "thresholds": {"alert": 0.25, "warn": 0.1}
}
```

```bash
cndpk gate \
  --baseline-features examples/data/features_baseline.json \
  --current-features examples/data/features_current.json \
  --quality-input examples/data/orders.json \
  --schema examples/data/orders_schema.json \
  --baseline-sla examples/data/sla_baseline.json \
  --canary-sla examples/data/sla_canary.json \
  --reference-time 2026-12-21T12:00:00Z
# -> "decision": "go", "reasons": ["all promotion checks passed"]
```

PSI interpretation: `< 0.10` stable, `0.10–0.25` moderate shift (investigate),
`> 0.25` significant shift (retraining / rollback territory).

### Use it as a library

```python
from cloud_native_data_platform_kit import (
    compare_canary, drift_report, promotion_gate, validate_records,
)

quality = validate_records(records, schema)
canary = compare_canary(baseline_records, canary_records)
drift = drift_report(baseline_features, current_features)
gate = promotion_gate(drift, quality, canary)
assert gate["decision"] == "go", gate["reasons"]
```

## Examples

All sample data is **synthetic**, generated for demonstration.

- [`examples/run_demo.py`](examples/run_demo.py) — end-to-end demo:
  quality → canary → drift → promotion gate.
- [`examples/aws/`](examples/aws/) — Terraform sketch: S3 landing bucket +
  Lambda quality check + CloudWatch alarms, with a handler outline.
- [`examples/airflow/`](examples/airflow/) — example Airflow DAG that gates
  transform/load on the data-quality check.
- [`docs/blog-post-outline.md`](docs/blog-post-outline.md) — outline for a
  companion write-up of the approach.

## Project layout

```text
cloud-native-data-platform-kit/
├── src/cloud_native_data_platform_kit/
│   ├── quality.py     # batch data-quality validation engine
│   ├── sla.py         # throughput/latency/error + canary comparison
│   ├── mlops.py       # PSI drift + promotion gate
│   └── cli.py         # cndpk CLI (quality|sla|canary|drift|gate)
├── tests/             # unittest suite (stdlib only)
├── examples/
│   ├── data/          # synthetic sample inputs
│   ├── run_demo.py
│   ├── aws/           # Terraform + Lambda sketch
│   └── airflow/       # example DAG
├── docs/
│   └── blog-post-outline.md
├── .github/workflows/ci.yml
├── pyproject.toml
└── README.md
```

## Running the tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

CI runs the suite and the demo on Python 3.10, 3.11, and 3.12.

## Roadmap

- [ ] Spark/PySpark adapter: push quality rules down to DataFrame aggregations
      for very large batches instead of sampling records in memory.
- [ ] Categorical-feature drift (PSI over category shares) alongside numeric PSI.
- [ ] CloudWatch / OpenTelemetry metric emission helper for the CLI.
- [ ] Schema inference helper: draft a quality schema from a sample batch.
- [ ] HTML report rendering for sharing gate decisions with stakeholders.

## Author

**Sai Mahit Vudi** — Big Data Cloud Engineer working in cloud-native data
platform engineering, with a focus on high-throughput service infrastructure
and ML operationalization: distributed data pipelines (Spark/PySpark, Airflow),
AWS data services (S3, EMR, Lambda, Redshift, CloudWatch), infrastructure as
code (Terraform/CloudFormation), data-quality validation, performance tuning,
and operationalizing Python/R models at scale.

## License

MIT — see [LICENSE](LICENSE).
