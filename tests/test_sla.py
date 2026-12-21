import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cloud_native_data_platform_kit.sla import (  # noqa: E402
    compare_canary,
    evaluate_sla,
    percentile,
)


def records(latencies, errors=(), start=1_766_304_000, step=0.5):
    return [
        {"timestamp": start + i * step, "latency_ms": latency,
         "success": i not in errors}
        for i, latency in enumerate(latencies)
    ]


class PercentileTests(unittest.TestCase):
    def test_percentiles_of_known_distribution(self):
        values = list(range(1, 101))  # 1..100
        self.assertEqual(percentile(values, 50), 50.5)
        self.assertAlmostEqual(percentile(values, 95), 95.05)
        self.assertAlmostEqual(percentile(values, 99), 99.01)
        self.assertEqual(percentile(values, 0), 1.0)
        self.assertEqual(percentile(values, 100), 100.0)

    def test_single_value(self):
        self.assertEqual(percentile([7], 95), 7.0)

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):
            percentile([], 50)
        with self.assertRaises(ValueError):
            percentile([1], 101)


class EvaluateSlaTests(unittest.TestCase):
    def test_throughput_latency_and_error_rate(self):
        # 101 requests spanning exactly 50 seconds -> 2.02 rps
        report = evaluate_sla(records([100] * 101, errors={0, 50}))
        self.assertEqual(report["requests"], 101)
        self.assertEqual(report["errors"], 2)
        self.assertAlmostEqual(report["error_rate"], 2 / 101, places=6)
        self.assertAlmostEqual(report["throughput_rps"], 2.02)
        self.assertEqual(report["latency_ms"]["p50"], 100.0)
        self.assertEqual(report["latency_ms"]["p95"], 100.0)

    def test_status_code_derives_success(self):
        report = evaluate_sla([
            {"latency_ms": 10, "status": 200},
            {"latency_ms": 10, "status": 503},
        ], window_seconds=2)
        self.assertEqual(report["errors"], 1)
        self.assertEqual(report["throughput_rps"], 1.0)

    def test_throughput_is_none_without_timestamps_or_window(self):
        report = evaluate_sla([{"latency_ms": 10, "success": True}])
        self.assertIsNone(report["throughput_rps"])

    def test_empty_input_raises(self):
        with self.assertRaises(ValueError):
            evaluate_sla([])


class CompareCanaryTests(unittest.TestCase):
    def test_healthy_canary_promotes(self):
        result = compare_canary(
            records([120] * 100, errors={1}),
            records([110] * 100, errors={2}),
        )
        self.assertEqual(result["recommendation"], "promote")
        self.assertEqual(result["failed_checks"], [])

    def test_latency_regression_rolls_back(self):
        result = compare_canary(
            records([100] * 100),
            records([150] * 100),  # +50% p95
        )
        self.assertEqual(result["recommendation"], "rollback")
        self.assertIn("p95_latency_regression", result["failed_checks"])

    def test_error_rate_spike_rolls_back(self):
        result = compare_canary(
            records([100] * 100, errors=set()),
            records([100] * 100, errors=set(range(10))),  # 10% errors
        )
        self.assertEqual(result["recommendation"], "rollback")
        self.assertIn("error_rate_increase", result["failed_checks"])

    def test_throughput_collapse_rolls_back(self):
        baseline = records([100] * 100, step=0.5)   # ~2 rps
        canary = records([100] * 100, step=2.0)     # ~0.5 rps
        result = compare_canary(baseline, canary)
        self.assertEqual(result["recommendation"], "rollback")
        self.assertIn("throughput_ratio", result["failed_checks"])

    def test_custom_thresholds_are_respected(self):
        result = compare_canary(
            records([100] * 100),
            records([115] * 100),  # +15% p95
            thresholds={"max_p95_regression_pct": 20.0},
        )
        self.assertEqual(result["recommendation"], "promote")


if __name__ == "__main__":
    unittest.main()
