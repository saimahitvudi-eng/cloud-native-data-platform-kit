"""ML operationalization helpers: feature drift and promotion gates.

Drift is measured with the Population Stability Index (PSI), a standard
technique for comparing a feature's current distribution against the
baseline distribution captured at training / validation time:

* PSI < 0.10  -> stable
* 0.10-0.25   -> moderate shift, investigate
* PSI > 0.25  -> significant shift, retraining / rollback territory

The promotion gate combines drift, data-quality and canary/SLA signals
into a single auditable go / no-go decision — the same shape of check
you would wire into a CI/CD step or an Airflow task before promoting a
model or a pipeline change.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = ["population_stability_index", "drift_report", "promotion_gate"]

_EPSILON = 1e-4  # smoothing so empty bins do not explode the log term


def _quantile_edges(values: Sequence[float], buckets: int) -> list[float]:
    ordered = sorted(values)
    edges: list[float] = []
    for i in range(1, buckets):
        idx = int(round(i * len(ordered) / buckets)) - 1
        idx = min(max(idx, 0), len(ordered) - 1)
        edge = float(ordered[idx])
        if not edges or edge > edges[-1]:
            edges.append(edge)
    return edges


def _bin_proportions(values: Sequence[float], edges: Sequence[float]) -> list[float]:
    counts = [0] * (len(edges) + 1)
    for value in values:
        placed = False
        for i, edge in enumerate(edges):
            if value <= edge:
                counts[i] += 1
                placed = True
                break
        if not placed:
            counts[-1] += 1
    total = len(values) or 1
    return [max(c / total, _EPSILON) for c in counts]


def population_stability_index(
    baseline: Iterable[float],
    current: Iterable[float],
    buckets: int = 10,
) -> float:
    """Compute PSI between a baseline and a current numeric distribution."""
    base = [float(v) for v in baseline]
    cur = [float(v) for v in current]
    if len(base) < 2 or len(cur) < 2:
        raise ValueError("PSI requires at least two values per distribution")
    if buckets < 2:
        raise ValueError("buckets must be >= 2")

    edges = _quantile_edges(base, buckets)
    if not edges:  # constant baseline: identical current => 0, else large
        return 0.0 if all(v == base[0] for v in cur) else 1.0

    expected = _bin_proportions(base, edges)
    actual = _bin_proportions(cur, edges)
    psi = sum(
        (a - e) * math.log(a / e) for e, a in zip(expected, actual)
    )
    return round(max(psi, 0.0), 6)


def _drift_level(psi: float, warn: float, alert: float) -> str:
    if psi >= alert:
        return "significant"
    if psi >= warn:
        return "moderate"
    return "stable"


def drift_report(
    baseline_features: Mapping[str, Iterable[float]],
    current_features: Mapping[str, Iterable[float]],
    warn_threshold: float = 0.10,
    alert_threshold: float = 0.25,
    buckets: int = 10,
) -> dict[str, Any]:
    """PSI drift report for every feature present in both mappings."""
    features: dict[str, Any] = {}
    for name in sorted(set(baseline_features) & set(current_features)):
        psi = population_stability_index(
            baseline_features[name], current_features[name], buckets=buckets
        )
        features[name] = {
            "psi": psi,
            "level": _drift_level(psi, warn_threshold, alert_threshold),
        }

    missing = sorted(set(baseline_features) ^ set(current_features))
    levels = [f["level"] for f in features.values()]
    if "significant" in levels:
        status = "significant_drift"
    elif "moderate" in levels:
        status = "moderate_drift"
    else:
        status = "stable"

    return {
        "status": status,
        "features": features,
        "max_psi": max((f["psi"] for f in features.values()), default=0.0),
        "features_only_in_one_side": missing,
        "thresholds": {"warn": warn_threshold, "alert": alert_threshold},
    }


def promotion_gate(
    drift: Mapping[str, Any],
    quality: Mapping[str, Any],
    canary: Optional[Mapping[str, Any]] = None,
    min_quality_score: float = 95.0,
    max_psi: float = 0.25,
) -> dict[str, Any]:
    """Combine drift + data-quality (+ optional canary) into go / no-go.

    ``drift`` is a :func:`drift_report`, ``quality`` a
    ``quality.validate_records`` report, and ``canary`` an optional
    ``sla.compare_canary`` result. Every signal becomes an explicit
    check with a human-readable reason.
    """
    checks: list[dict[str, Any]] = []

    drift_max = float(drift.get("max_psi", 0.0))
    checks.append({
        "check": "feature_drift",
        "passed": drift_max < max_psi,
        "detail": f"max PSI {drift_max} vs limit {max_psi} "
                  f"(status: {drift.get('status')})",
    })

    score = float(quality.get("score", 0.0))
    checks.append({
        "check": "data_quality",
        "passed": score >= min_quality_score and quality.get("status") == "pass",
        "detail": f"quality score {score} vs minimum {min_quality_score} "
                  f"(status: {quality.get('status')}, "
                  f"failed rules: {quality.get('failed_rules')})",
    })

    if canary is not None:
        recommendation = canary.get("recommendation")
        checks.append({
            "check": "canary_sla",
            "passed": recommendation == "promote",
            "detail": f"canary recommendation: {recommendation}"
                      + (f"; failed: {', '.join(canary.get('failed_checks', []))}"
                         if canary.get("failed_checks") else ""),
        })

    failed = [c for c in checks if not c["passed"]]
    return {
        "decision": "go" if not failed else "no-go",
        "reasons": [c["detail"] for c in failed] or
                   ["all promotion checks passed"],
        "checks": checks,
    }
