"""SLA evaluation and canary comparison for high-throughput services.

Input records are plain mappings, one per request or pipeline run::

    {"timestamp": 1735689600, "latency_ms": 42.5, "success": True}
    {"timestamp": "2026-01-01T00:00:01Z", "latency_ms": 120, "status": 200}

``success`` may be a boolean, or derived from an HTTP-like ``status``
code (< 400 counts as success) or an ``error`` field (truthy = failure).
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Optional, Sequence

from .quality import parse_timestamp

__all__ = ["evaluate_sla", "compare_canary", "percentile"]

Record = Mapping[str, Any]

DEFAULT_THRESHOLDS = {
    # Canary p95 may regress at most this many percent vs baseline.
    "max_p95_regression_pct": 10.0,
    # Canary error rate may rise at most this many absolute points (0-1).
    "max_error_rate_increase": 0.01,
    # Canary throughput must be at least this fraction of baseline.
    "min_throughput_ratio": 0.90,
}


def percentile(values: Sequence[float], pct: float) -> float:
    """Return the ``pct``-th percentile (0-100) with linear interpolation."""
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0 <= pct <= 100:
        raise ValueError("pct must be between 0 and 100")
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[int(rank)])
    weight = rank - low
    return float(ordered[low] * (1 - weight) + ordered[high] * weight)


def _is_success(record: Record) -> bool:
    if "success" in record:
        value = record["success"]
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "success", "ok"}
        return bool(value)
    if "error" in record:
        return not bool(record["error"])
    if "status" in record:
        try:
            return int(record["status"]) < 400
        except (TypeError, ValueError):
            return str(record["status"]).lower() in {"success", "ok", "succeeded"}
    return True


def _timestamp_seconds(record: Record) -> Optional[float]:
    raw = record.get("timestamp", record.get("ts"))
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    parsed = parse_timestamp(raw)
    return parsed.timestamp() if parsed else None


def evaluate_sla(
    records: Iterable[Record],
    window_seconds: Optional[float] = None,
) -> dict[str, Any]:
    """Compute throughput, latency percentiles and error rate.

    Throughput uses the span between the first and last timestamps when
    available; otherwise ``window_seconds`` must be supplied. If neither
    is available, throughput is reported as ``None`` rather than guessed.
    """
    materialized = list(records)
    if not materialized:
        raise ValueError("evaluate_sla requires at least one record")

    latencies: list[float] = []
    for record in materialized:
        raw = record.get("latency_ms", record.get("duration_ms"))
        if raw is None:
            continue
        try:
            latencies.append(float(raw))
        except (TypeError, ValueError):
            continue

    successes = sum(1 for r in materialized if _is_success(r))
    errors = len(materialized) - successes

    span: Optional[float] = None
    stamps = [s for s in (_timestamp_seconds(r) for r in materialized)
              if s is not None]
    if len(stamps) >= 2 and max(stamps) > min(stamps):
        span = max(stamps) - min(stamps)
    elif window_seconds:
        span = float(window_seconds)

    throughput = round(len(materialized) / span, 4) if span else None

    report: dict[str, Any] = {
        "requests": len(materialized),
        "successes": successes,
        "errors": errors,
        "error_rate": round(errors / len(materialized), 6),
        "throughput_rps": throughput,
        "window_seconds": round(span, 4) if span else None,
    }
    if latencies:
        report["latency_ms"] = {
            "count": len(latencies),
            "min": round(min(latencies), 3),
            "mean": round(sum(latencies) / len(latencies), 3),
            "p50": round(percentile(latencies, 50), 3),
            "p95": round(percentile(latencies, 95), 3),
            "p99": round(percentile(latencies, 99), 3),
            "max": round(max(latencies), 3),
        }
    else:
        report["latency_ms"] = None
    return report


def compare_canary(
    baseline_records: Iterable[Record],
    canary_records: Iterable[Record],
    thresholds: Optional[Mapping[str, float]] = None,
    window_seconds: Optional[float] = None,
) -> dict[str, Any]:
    """Compare a canary deployment against its baseline.

    Returns a ``promote`` / ``rollback`` recommendation with one check
    entry per guardrail, so the decision is auditable in a pipeline log.
    """
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    baseline = evaluate_sla(baseline_records, window_seconds=window_seconds)
    canary = evaluate_sla(canary_records, window_seconds=window_seconds)

    checks: list[dict[str, Any]] = []

    base_p95 = (baseline["latency_ms"] or {}).get("p95")
    canary_p95 = (canary["latency_ms"] or {}).get("p95")
    if base_p95 and canary_p95 is not None:
        regression_pct = round(100.0 * (canary_p95 - base_p95) / base_p95, 3)
        checks.append({
            "check": "p95_latency_regression",
            "passed": regression_pct <= limits["max_p95_regression_pct"],
            "baseline_p95_ms": base_p95,
            "canary_p95_ms": canary_p95,
            "regression_pct": regression_pct,
            "threshold_pct": limits["max_p95_regression_pct"],
        })

    error_delta = round(canary["error_rate"] - baseline["error_rate"], 6)
    checks.append({
        "check": "error_rate_increase",
        "passed": error_delta <= limits["max_error_rate_increase"],
        "baseline_error_rate": baseline["error_rate"],
        "canary_error_rate": canary["error_rate"],
        "increase": error_delta,
        "threshold": limits["max_error_rate_increase"],
    })

    base_rps = baseline["throughput_rps"]
    canary_rps = canary["throughput_rps"]
    if base_rps and canary_rps is not None:
        ratio = round(canary_rps / base_rps, 4)
        checks.append({
            "check": "throughput_ratio",
            "passed": ratio >= limits["min_throughput_ratio"],
            "baseline_rps": base_rps,
            "canary_rps": canary_rps,
            "ratio": ratio,
            "threshold": limits["min_throughput_ratio"],
        })

    failed = [c["check"] for c in checks if not c["passed"]]
    return {
        "recommendation": "promote" if not failed else "rollback",
        "failed_checks": failed,
        "checks": checks,
        "baseline": baseline,
        "canary": canary,
        "thresholds": limits,
    }
