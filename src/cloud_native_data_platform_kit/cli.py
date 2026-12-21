"""Command-line interface.

Examples
--------
    cndpk quality --input examples/data/orders.json \
        --schema examples/data/orders_schema.json \
        --reference-time 2026-12-21T12:00:00Z

    cndpk sla --input examples/data/sla_canary.json
    cndpk canary --baseline examples/data/sla_baseline.json \
        --canary examples/data/sla_canary.json
    cndpk drift --baseline examples/data/features_baseline.json \
        --current examples/data/features_current.json
    cndpk gate --baseline-features examples/data/features_baseline.json \
        --current-features examples/data/features_current.json \
        --quality-input examples/data/orders.json \
        --schema examples/data/orders_schema.json \
        --baseline-sla examples/data/sla_baseline.json \
        --canary-sla examples/data/sla_canary.json \
        --reference-time 2026-12-21T12:00:00Z

Exit codes: 0 = pass / promote / go, 2 = fail / rollback / no-go,
1 = usage or input error. Reports are JSON on stdout (and optionally
written to ``--output``), so the CLI drops cleanly into CI steps,
Airflow tasks, or a Lambda handler.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .mlops import drift_report, promotion_gate
from .quality import parse_timestamp, validate_records
from .sla import compare_canary, evaluate_sla

__all__ = ["main", "load_records", "load_features"]


def _coerce(value: str) -> Any:
    lowered = value.strip().lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def load_records(path: str) -> list[dict[str, Any]]:
    """Load records from a JSON list / ``{"records": [...]}`` or a CSV file."""
    file_path = Path(path)
    if file_path.suffix.lower() == ".csv":
        with file_path.open(newline="", encoding="utf-8") as handle:
            return [
                {key: _coerce(value) if value != "" else None
                 for key, value in row.items()}
                for row in csv.DictReader(handle)
            ]
    data = json.loads(file_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        return data["records"]
    if isinstance(data, list):
        return data
    raise ValueError(f"{path}: expected a JSON list of records")


def load_features(path: str) -> dict[str, list[float]]:
    """Load feature distributions.

    Accepts either ``{"feature": [values...]}`` or a list of records,
    in which case numeric columns become features.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return {
            name: [float(v) for v in values]
            for name, values in data.items()
            if isinstance(values, list)
        }
    if isinstance(data, list):
        features: dict[str, list[float]] = {}
        for record in data:
            if not isinstance(record, dict):
                continue
            for name, value in record.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    features.setdefault(name, []).append(float(value))
        return features
    raise ValueError(f"{path}: expected a JSON object or list of records")


def _emit(report: dict[str, Any], output: Optional[str]) -> None:
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")


def _reference_time(raw: Optional[str]):
    if not raw:
        return None
    parsed = parse_timestamp(raw)
    if parsed is None:
        raise ValueError(f"could not parse --reference-time {raw!r}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cndpk",
        description="Cloud-Native Data Platform Kit: data-quality, SLA "
                    "and ML-promotion checks for AWS data platforms.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    quality = sub.add_parser("quality", help="validate batch records")
    quality.add_argument("--input", required=True)
    quality.add_argument("--schema", required=True)
    quality.add_argument("--reference-time")
    quality.add_argument("--output")

    sla = sub.add_parser("sla", help="evaluate throughput/latency/errors")
    sla.add_argument("--input", required=True)
    sla.add_argument("--window-seconds", type=float)
    sla.add_argument("--output")

    canary = sub.add_parser("canary", help="compare canary vs baseline")
    canary.add_argument("--baseline", required=True)
    canary.add_argument("--canary", required=True)
    canary.add_argument("--max-p95-regression-pct", type=float, default=10.0)
    canary.add_argument("--max-error-rate-increase", type=float, default=0.01)
    canary.add_argument("--min-throughput-ratio", type=float, default=0.90)
    canary.add_argument("--output")

    drift = sub.add_parser("drift", help="PSI feature-drift report")
    drift.add_argument("--baseline", required=True)
    drift.add_argument("--current", required=True)
    drift.add_argument("--output")

    gate = sub.add_parser("gate", help="combined model promotion gate")
    gate.add_argument("--baseline-features", required=True)
    gate.add_argument("--current-features", required=True)
    gate.add_argument("--quality-input", required=True)
    gate.add_argument("--schema", required=True)
    gate.add_argument("--baseline-sla")
    gate.add_argument("--canary-sla")
    gate.add_argument("--reference-time")
    gate.add_argument("--min-quality-score", type=float, default=95.0)
    gate.add_argument("--max-psi", type=float, default=0.25)
    gate.add_argument("--output")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "quality":
            schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
            report = validate_records(
                load_records(args.input), schema,
                reference_time=_reference_time(args.reference_time),
            )
            _emit(report, args.output)
            return 0 if report["status"] == "pass" else 2

        if args.command == "sla":
            report = evaluate_sla(
                load_records(args.input), window_seconds=args.window_seconds
            )
            _emit(report, args.output)
            return 0

        if args.command == "canary":
            report = compare_canary(
                load_records(args.baseline),
                load_records(args.canary),
                thresholds={
                    "max_p95_regression_pct": args.max_p95_regression_pct,
                    "max_error_rate_increase": args.max_error_rate_increase,
                    "min_throughput_ratio": args.min_throughput_ratio,
                },
            )
            _emit(report, args.output)
            return 0 if report["recommendation"] == "promote" else 2

        if args.command == "drift":
            report = drift_report(
                load_features(args.baseline), load_features(args.current)
            )
            _emit(report, args.output)
            return 0 if report["status"] != "significant_drift" else 2

        if args.command == "gate":
            schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
            drift = drift_report(
                load_features(args.baseline_features),
                load_features(args.current_features),
            )
            quality = validate_records(
                load_records(args.quality_input), schema,
                reference_time=_reference_time(args.reference_time),
            )
            canary = None
            if args.baseline_sla and args.canary_sla:
                canary = compare_canary(
                    load_records(args.baseline_sla),
                    load_records(args.canary_sla),
                )
            report = {
                **promotion_gate(
                    drift, quality, canary,
                    min_quality_score=args.min_quality_score,
                    max_psi=args.max_psi,
                ),
                "drift": drift,
                "quality": quality,
                "canary": canary,
            }
            _emit(report, args.output)
            return 0 if report["decision"] == "go" else 2

    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 1  # pragma: no cover - argparse enforces a valid subcommand


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
