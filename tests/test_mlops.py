import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cloud_native_data_platform_kit.mlops import (  # noqa: E402
    drift_report,
    population_stability_index,
    promotion_gate,
)


def sample(mean, sd, n=400, seed=1):
    rng = random.Random(seed)
    return [rng.gauss(mean, sd) for _ in range(n)]


class PsiTests(unittest.TestCase):
    def test_identical_distributions_have_zero_psi(self):
        values = sample(100, 15)
        self.assertEqual(population_stability_index(values, list(values)), 0.0)

    def test_similar_distributions_have_low_psi(self):
        psi = population_stability_index(sample(100, 15, seed=1),
                                         sample(101, 15, seed=2))
        self.assertLess(psi, 0.10)

    def test_shifted_distribution_has_high_psi(self):
        psi = population_stability_index(sample(100, 15, seed=1),
                                         sample(160, 15, seed=2))
        self.assertGreater(psi, 0.25)

    def test_constant_baseline(self):
        self.assertEqual(
            population_stability_index([5, 5, 5], [5, 5, 5]), 0.0)
        self.assertGreater(
            population_stability_index([5, 5, 5], [9, 9, 9]), 0.25)

    def test_too_few_values_raise(self):
        with self.assertRaises(ValueError):
            population_stability_index([1], [1, 2])


class DriftReportTests(unittest.TestCase):
    def test_stable_report(self):
        report = drift_report(
            {"age": sample(40, 10, seed=1)},
            {"age": sample(40, 10, seed=2)},
        )
        self.assertEqual(report["status"], "stable")
        self.assertEqual(report["features"]["age"]["level"], "stable")

    def test_significant_drift_report(self):
        report = drift_report(
            {"age": sample(40, 10, seed=1)},
            {"age": sample(75, 10, seed=2)},
        )
        self.assertEqual(report["status"], "significant_drift")
        self.assertGreater(report["max_psi"], 0.25)

    def test_features_only_on_one_side_are_reported(self):
        report = drift_report(
            {"a": sample(0, 1), "b": sample(0, 1)},
            {"a": sample(0, 1, seed=2)},
        )
        self.assertEqual(report["features_only_in_one_side"], ["b"])


class PromotionGateTests(unittest.TestCase):
    def setUp(self):
        self.good_drift = drift_report(
            {"x": sample(10, 2, seed=1)}, {"x": sample(10, 2, seed=2)})
        self.good_quality = {"score": 100.0, "status": "pass",
                             "failed_rules": 0}
        self.good_canary = {"recommendation": "promote", "failed_checks": []}

    def test_all_green_is_go(self):
        gate = promotion_gate(self.good_drift, self.good_quality,
                              self.good_canary)
        self.assertEqual(gate["decision"], "go")

    def test_drift_blocks_promotion(self):
        bad_drift = drift_report(
            {"x": sample(10, 2, seed=1)}, {"x": sample(30, 2, seed=2)})
        gate = promotion_gate(bad_drift, self.good_quality, self.good_canary)
        self.assertEqual(gate["decision"], "no-go")
        self.assertTrue(any("PSI" in r for r in gate["reasons"]))

    def test_quality_blocks_promotion(self):
        bad_quality = {"score": 80.0, "status": "fail", "failed_rules": 2}
        gate = promotion_gate(self.good_drift, bad_quality, self.good_canary)
        self.assertEqual(gate["decision"], "no-go")

    def test_canary_rollback_blocks_promotion(self):
        bad_canary = {"recommendation": "rollback",
                      "failed_checks": ["error_rate_increase"]}
        gate = promotion_gate(self.good_drift, self.good_quality, bad_canary)
        self.assertEqual(gate["decision"], "no-go")

    def test_gate_without_canary(self):
        gate = promotion_gate(self.good_drift, self.good_quality)
        self.assertEqual(gate["decision"], "go")
        self.assertEqual(len(gate["checks"]), 2)


if __name__ == "__main__":
    unittest.main()
