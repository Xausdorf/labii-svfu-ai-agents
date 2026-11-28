import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ReportAttemptNumberTests(unittest.TestCase):
    def test_multiturn_case_keeps_distinct_trial_numbers(self):
        repository = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as output:
            subprocess.run(
                [sys.executable, "-m", "evals", "--dry-run",
                 "--case", "routing_clarify_02", "--runs", "2", "--output", output],
                cwd=repository, check=True, capture_output=True, text=True, timeout=30,
            )
            folder = Path(output)
            summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            protocol = (folder / "protocol_report.md").read_text(encoding="utf-8")

        self.assertEqual([attempt["run"] for attempt in summary["attempts"]], [1, 2])
        overall = summary["adapters"]["harness"]["overall"]
        self.assertEqual(overall["pass_at_1"], 1)
        self.assertEqual(overall["pass_power_k"], 1)
        clarification = next(line for line in protocol.splitlines() if "routing_clarify_02" in line)
        self.assertIn("(2/2)", clarification)
