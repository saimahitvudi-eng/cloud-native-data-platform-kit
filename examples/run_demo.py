#!/usr/bin/env python3
"""Runnable demo over the synthetic sample data in ``examples/data``.

Usage (from the repository root, no install needed):

    python3 examples/run_demo.py

All sample data is synthetic and generated for demonstration only.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from cloud_native_data_platform_kit import (  # noqa: E402
    compare_canary,
    drift_report,
    promotion_gate,
    validate_records,
)
from cloud_native_data_platform_kit.cli import load_features, load_records  # noqa: E402

DATA = ROOT / "examples" / "data"
REFERENCE_TIME = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def show(title: str, report: dict) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(report, indent=2, sort_keys=True))


def main() -> int:
    schema = json.loads((DATA / "orders_schema.json").read_text(encoding="utf-8"))
    quality = validate_records(
        load_records(str(DATA / "orders.json")),
        schema,
        reference_time=REFERENCE_TIME,
    )
    show("Data quality (synthetic orders)", {
        "status": quality["status"],
        "score": quality["score"],
        "total_records": quality["total_records"],
        "passed_rules": quality["passed_rules"],
        "failed_rules": quality["failed_rules"],
    })

    canary = compare_canary(
        load_records(str(DATA / "sla_baseline.json")),
        load_records(str(DATA / "sla_canary.json")),
    )
    show("Canary vs baseline", {
        "recommendation": canary["recommendation"],
        "failed_checks": canary["failed_checks"],
        "baseline_p95_ms": canary["baseline"]["latency_ms"]["p95"],
        "canary_p95_ms": canary["canary"]["latency_ms"]["p95"],
        "baseline_error_rate": canary["baseline"]["error_rate"],
        "canary_error_rate": canary["canary"]["error_rate"],
    })

    drift = drift_report(
        load_features(str(DATA / "features_baseline.json")),
        load_features(str(DATA / "features_current.json")),
    )
    show("Feature drift (PSI)", drift)

    gate = promotion_gate(drift, quality, canary)
    show("Promotion gate", gate)
    return 0 if gate["decision"] == "go" else 2


if __name__ == "__main__":
    raise SystemExit(main())
