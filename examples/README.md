# Examples

All data under `examples/data/` is **synthetic**, generated for
demonstration. It does not come from any real system, employer, or
customer.

| Path | What it shows |
| --- | --- |
| `run_demo.py` | End-to-end demo: data quality → canary → drift → promotion gate |
| `data/orders.json` + `data/orders_schema.json` | Batch records and their quality schema |
| `data/sla_baseline.json` / `data/sla_canary.json` / `data/sla_canary.csv` | Request records for SLA and canary checks (JSON and CSV) |
| `data/features_baseline.json` / `data/features_current.json` | Feature distributions for PSI drift |
| `aws/` | Terraform sketch: S3 landing bucket + Lambda quality check + CloudWatch alarm |
| `airflow/` | Example Airflow DAG that gates a pipeline on the data-quality check |

Run the demo from the repository root:

```bash
python3 examples/run_demo.py
```
