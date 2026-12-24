"""Use the documented audit CLI, never mutate archived benchmark results."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent / "benchmarks"


class BenchmarkCoverage(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "disk-bench-results.json").read_text())

    def check_cli(self, *, error=None):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "sample.json"
            report.write_text(json.dumps(self.data))
            result = subprocess.run([sys.executable, "-B", str(ROOT / "audit.py"), str(report)],
                                    capture_output=True, text=True)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("18 runs", result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            self.assertNotIn("independently reconstructed", result.stdout)

    def test_arbitrary_order_is_valid(self):
        self.data["runs"].reverse()
        self.check_cli()

    def test_no_trials(self):
        self.data["runs"].clear()
        self.check_cli(error="missing 18")

    def test_one_missing_trial(self):
        self.data["runs"].pop()
        self.check_cli(error="missing 1 ")

    def test_substitution_preserves_count_but_not_coverage(self):
        self.data["runs"][-1] = self.data["runs"][0]
        self.check_cli(error="unexpected or repeated")

    def test_wrong_declared_length(self):
        self.data["arguments"]["attempts"] = 160
        self.check_cli(error="trial length differs")

    def test_boolean_repeat_is_not_trial_one(self):
        self.data["runs"][0]["repeat"] = True
        self.check_cli(error="unexpected or repeated")
