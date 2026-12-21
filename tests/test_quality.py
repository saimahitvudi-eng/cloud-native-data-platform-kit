import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cloud_native_data_platform_kit.quality import validate_records  # noqa: E402

REF = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
SCHEMA = {
    "fields": {
        "order_id": {"type": "string", "required": True, "unique": True},
        "amount": {"type": "number", "required": True, "min": 0, "max": 1000},
        "quantity": {"type": "integer", "required": True, "min": 1},
        "status": {"type": "string", "allowed_values": ["completed", "pending"]},
        "event_ts": {"type": "timestamp", "required": True, "max_age_hours": 48},
    }
}


def good_record(**overrides):
    record = {
        "order_id": "synthetic-1",
        "amount": 42.5,
        "quantity": 2,
        "status": "completed",
        "event_ts": "2026-12-21T10:00:00Z",
    }
    record.update(overrides)
    return record


def rule(report, field, name):
    return next(r for r in report["rules"]
                if r["field"] == field and r["rule"] == name)


class ValidateRecordsTests(unittest.TestCase):
    def test_clean_batch_passes_with_perfect_score(self):
        report = validate_records(
            [good_record(), good_record(order_id="synthetic-2")],
            SCHEMA, reference_time=REF,
        )
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["score"], 100.0)
        self.assertEqual(report["failed_rules"], 0)
        self.assertEqual(report["total_records"], 2)

    def test_missing_required_field_fails(self):
        record = good_record()
        del record["amount"]
        report = validate_records([record], SCHEMA, reference_time=REF)
        self.assertEqual(report["status"], "fail")
        self.assertFalse(rule(report, "amount", "required")["passed"])
        self.assertEqual(rule(report, "amount", "required")["failures"], 1)

    def test_null_counts_as_missing(self):
        report = validate_records(
            [good_record(order_id=None)], SCHEMA, reference_time=REF)
        self.assertFalse(rule(report, "order_id", "required")["passed"])

    def test_type_check_rejects_bool_as_integer_and_string_amount(self):
        report = validate_records(
            [good_record(quantity=True, amount="42")],
            SCHEMA, reference_time=REF,
        )
        self.assertFalse(rule(report, "quantity", "type")["passed"])
        self.assertFalse(rule(report, "amount", "type")["passed"])

    def test_range_check(self):
        report = validate_records(
            [good_record(amount=-5), good_record(order_id="synthetic-2",
                                                 amount=5000)],
            SCHEMA, reference_time=REF,
        )
        range_rule = rule(report, "amount", "range")
        self.assertFalse(range_rule["passed"])
        self.assertEqual(range_rule["failures"], 2)

    def test_uniqueness_check(self):
        report = validate_records(
            [good_record(), good_record()], SCHEMA, reference_time=REF)
        unique_rule = rule(report, "order_id", "unique")
        self.assertFalse(unique_rule["passed"])
        self.assertEqual(unique_rule["failures"], 2)

    def test_allowed_values_check(self):
        report = validate_records(
            [good_record(status="refunded")], SCHEMA, reference_time=REF)
        self.assertFalse(rule(report, "status", "allowed_values")["passed"])

    def test_freshness_rejects_stale_and_future_timestamps(self):
        report = validate_records(
            [good_record(event_ts="2026-12-10T10:00:00Z"),
             good_record(order_id="synthetic-2",
                         event_ts="2026-12-22T10:00:00Z")],
            SCHEMA, reference_time=REF,
        )
        freshness = rule(report, "event_ts", "freshness")
        self.assertFalse(freshness["passed"])
        self.assertEqual(freshness["failures"], 2)

    def test_bad_timestamp_fails_type_rule(self):
        report = validate_records(
            [good_record(event_ts="not-a-date")], SCHEMA, reference_time=REF)
        self.assertFalse(rule(report, "event_ts", "type")["passed"])

    def test_min_records_rule(self):
        schema = {"min_records": 3, "fields": SCHEMA["fields"]}
        report = validate_records([good_record()], schema, reference_time=REF)
        self.assertEqual(report["status"], "fail")
        self.assertFalse(rule(report, "__batch__", "min_records")["passed"])

    def test_score_is_percentage_of_passed_rules(self):
        report = validate_records(
            [good_record(status="refunded")], SCHEMA, reference_time=REF)
        expected = round(
            100.0 * report["passed_rules"] / report["total_rules"], 2)
        self.assertEqual(report["score"], expected)
        self.assertLess(report["score"], 100.0)

    def test_empty_schema_raises(self):
        with self.assertRaises(ValueError):
            validate_records([], {"fields": {}})

    def test_unknown_type_raises(self):
        with self.assertRaises(ValueError):
            validate_records(
                [{"x": 1}], {"fields": {"x": {"type": "uuid"}}},
                reference_time=REF)


if __name__ == "__main__":
    unittest.main()
