import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cloud_native_data_platform_kit.cli import main  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "examples" / "data"
REFERENCE_TIME = "2026-12-21T12:00:00Z"


def run_cli(argv):
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        exit_code = main(argv)
    return exit_code, json.loads(stdout.getvalue())


class CliTests(unittest.TestCase):
    def test_quality_command_passes_on_sample_data(self):
        exit_code, report = run_cli([
            "quality",
            "--input", str(DATA / "orders.json"),
            "--schema", str(DATA / "orders_schema.json"),
            "--reference-time", REFERENCE_TIME,
        ])
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["score"], 100.0)

    def test_quality_command_fails_with_exit_code_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps([{"order_id": "x"}]), encoding="utf-8")
            exit_code, report = run_cli([
                "quality",
                "--input", str(bad),
                "--schema", str(DATA / "orders_schema.json"),
                "--reference-time", REFERENCE_TIME,
            ])
        self.assertEqual(exit_code, 2)
        self.assertEqual(report["status"], "fail")

    def test_sla_command_json_and_csv(self):
        for name in ("sla_canary.json", "sla_canary.csv"):
            exit_code, report = run_cli(
                ["sla", "--input", str(DATA / name)])
            self.assertEqual(exit_code, 0, name)
            self.assertEqual(report["requests"], 120, name)
            self.assertIsNotNone(report["latency_ms"]["p95"], name)

    def test_canary_command_promotes_sample_data(self):
        exit_code, report = run_cli([
            "canary",
            "--baseline", str(DATA / "sla_baseline.json"),
            "--canary", str(DATA / "sla_canary.json"),
        ])
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["recommendation"], "promote")

    def test_drift_command_on_sample_data(self):
        exit_code, report = run_cli([
            "drift",
            "--baseline", str(DATA / "features_baseline.json"),
            "--current", str(DATA / "features_current.json"),
        ])
        self.assertEqual(exit_code, 0)
        self.assertIn(report["status"], {"stable", "moderate_drift"})
        self.assertEqual(len(report["features"]), 3)

    def test_gate_command_goes_on_sample_data(self):
        exit_code, report = run_cli([
            "gate",
            "--baseline-features", str(DATA / "features_baseline.json"),
            "--current-features", str(DATA / "features_current.json"),
            "--quality-input", str(DATA / "orders.json"),
            "--schema", str(DATA / "orders_schema.json"),
            "--baseline-sla", str(DATA / "sla_baseline.json"),
            "--canary-sla", str(DATA / "sla_canary.json"),
            "--reference-time", REFERENCE_TIME,
        ])
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["decision"], "go")

    def test_output_option_writes_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.json"
            exit_code, _ = run_cli([
                "sla", "--input", str(DATA / "sla_canary.json"),
                "--output", str(out),
            ])
            self.assertEqual(exit_code, 0)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["requests"], 120)

    def test_missing_input_file_is_exit_code_1(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            exit_code = main(["sla", "--input", "/nonexistent/file.json"])
        self.assertEqual(exit_code, 1)
        self.assertIn("error:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
