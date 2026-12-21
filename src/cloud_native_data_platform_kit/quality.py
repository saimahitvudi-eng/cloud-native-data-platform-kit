"""Data-quality validation for batch records.

The validator is intentionally dependency-light: it works on plain
``list[dict]`` records (the shape you get from JSON, CSV, a Spark
``collect()`` sample, or an API response) and a declarative schema::

    schema = {
        "fields": {
            "order_id": {"type": "string", "required": True, "unique": True},
            "amount": {"type": "number", "required": True, "min": 0},
            "event_ts": {
                "type": "timestamp",
                "required": True,
                "max_age_hours": 48,
            },
        }
    }

Supported field options
-----------------------
type : str
    One of ``string``, ``integer``, ``number``, ``boolean``,
    ``timestamp``, ``array`` or ``object``.
required : bool
    The field must be present and non-null in every record.
min / max : float
    Inclusive numeric range checks.
unique : bool
    Non-null values must not repeat across the batch.
max_age_hours : float
    For timestamp fields: the value must not be older than this many
    hours relative to ``reference_time`` (defaults to now, UTC), and
    must not be in the future.
allowed_values : list
    The value must be one of the listed values.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = ["validate_records", "parse_timestamp"]

Record = Mapping[str, Any]
Schema = Mapping[str, Any]

_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    # bool is a subclass of int in Python; exclude it explicitly.
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp (or epoch seconds) into an aware datetime.

    Returns ``None`` when the value cannot be parsed. Naive timestamps are
    assumed to be UTC.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _rule(
    field: str,
    rule: str,
    checked: int,
    failing_indices: Sequence[int],
    detail: str = "",
) -> dict[str, Any]:
    failures = len(failing_indices)
    return {
        "field": field,
        "rule": rule,
        "passed": failures == 0,
        "checked": checked,
        "failures": failures,
        "failure_rate": round(failures / checked, 4) if checked else 0.0,
        # Cap the sample so reports stay readable on large batches.
        "failing_record_indices": list(failing_indices[:10]),
        "detail": detail,
    }


def _validate_field(
    records: Sequence[Record],
    field: str,
    spec: Mapping[str, Any],
    reference_time: datetime,
) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    total = len(records)
    values = [record.get(field) for record in records]
    present = [(i, v) for i, v in enumerate(values) if v is not None]

    if spec.get("required"):
        missing = [i for i, v in enumerate(values) if v is None]
        rules.append(
            _rule(field, "required", total, missing,
                  "field must be present and non-null")
        )

    expected_type = spec.get("type")
    if expected_type:
        if expected_type == "timestamp":
            bad = [i for i, v in present if parse_timestamp(v) is None]
        elif expected_type in _TYPE_CHECKS:
            check = _TYPE_CHECKS[expected_type]
            bad = [i for i, v in present if not check(v)]
        else:
            raise ValueError(f"unsupported field type: {expected_type!r}")
        rules.append(
            _rule(field, "type", len(present), bad,
                  f"values must be of type {expected_type}")
        )

    if "min" in spec or "max" in spec:
        low = spec.get("min")
        high = spec.get("max")
        bad = []
        checked = 0
        for i, v in present:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            checked += 1
            if (low is not None and v < low) or (high is not None and v > high):
                bad.append(i)
        rules.append(
            _rule(field, "range", checked, bad,
                  f"values must be within [{low}, {high}]")
        )

    if "allowed_values" in spec:
        allowed = spec["allowed_values"]
        bad = [i for i, v in present if v not in allowed]
        rules.append(
            _rule(field, "allowed_values", len(present), bad,
                  f"values must be one of {allowed!r}")
        )

    if spec.get("unique"):
        counts = Counter(
            v for _, v in present if isinstance(v, (str, int, float, bool))
        )
        duplicates = {v for v, c in counts.items() if c > 1}
        bad = [i for i, v in present if v in duplicates]
        rules.append(
            _rule(field, "unique", len(present), bad,
                  "non-null values must be unique across the batch")
        )

    if "max_age_hours" in spec:
        max_age_seconds = float(spec["max_age_hours"]) * 3600
        bad = []
        checked = 0
        for i, v in present:
            parsed = parse_timestamp(v)
            if parsed is None:
                continue
            checked += 1
            age_seconds = (reference_time - parsed).total_seconds()
            if age_seconds < 0 or age_seconds > max_age_seconds:
                bad.append(i)
        rules.append(
            _rule(field, "freshness", checked, bad,
                  f"timestamps must be within {spec['max_age_hours']}h "
                  f"of {reference_time.isoformat()} and not in the future")
        )

    return rules


def validate_records(
    records: Iterable[Record],
    schema: Schema,
    reference_time: Optional[datetime] = None,
) -> dict[str, Any]:
    """Validate ``records`` against ``schema`` and return a JSON-ready report.

    The report contains one entry per rule that was evaluated plus a
    summary with a 0-100 score (percentage of rules that passed).
    """
    materialized = list(records)
    fields = schema.get("fields")
    if not isinstance(fields, Mapping) or not fields:
        raise ValueError("schema must define a non-empty 'fields' mapping")

    ref = reference_time or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    rules: list[dict[str, Any]] = []
    min_records = schema.get("min_records")
    if min_records is not None:
        passed = len(materialized) >= int(min_records)
        rules.append({
            "field": "__batch__",
            "rule": "min_records",
            "passed": passed,
            "checked": len(materialized),
            "failures": 0 if passed else 1,
            "failure_rate": 0.0 if passed else 1.0,
            "failing_record_indices": [],
            "detail": f"batch must contain at least {min_records} records",
        })

    for field, spec in fields.items():
        rules.extend(_validate_field(materialized, field, spec, ref))

    passed_rules = sum(1 for r in rules if r["passed"])
    total_rules = len(rules)
    score = round(100.0 * passed_rules / total_rules, 2) if total_rules else 100.0
    return {
        "status": "pass" if passed_rules == total_rules else "fail",
        "score": score,
        "total_records": len(materialized),
        "total_rules": total_rules,
        "passed_rules": passed_rules,
        "failed_rules": total_rules - passed_rules,
        "reference_time": ref.isoformat(),
        "rules": rules,
    }
