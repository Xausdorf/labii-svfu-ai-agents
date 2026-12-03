import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from teaching_assistant.local_model import LocalModel

from evals.adapters.baseline_adapter import BaselineAdapter
from evals.adapters.harness_adapter import HarnessAdapter
from evals.runner import Telemetry


class PublicationToolTests(unittest.TestCase):
    def test_only_baseline_advertises_model_publication(self):
        case = SimpleNamespace(snapshot="demo_2026_12_02", variant="default")
        for adapter_type in (HarnessAdapter, BaselineAdapter):
            with self.subTest(adapter=adapter_type.__name__), tempfile.TemporaryDirectory() as output:
                guarded = adapter_type is HarnessAdapter
                model = LocalModel("fixture")
                telemetry = Telemetry()
                adapter = adapter_type(Path(output), case, model, telemetry.add_trace)
                adapter.service.save({"kind": "announcement", "course_id": "db", "group": "ИС-21",
                                      "text": "Консультация в пятницу."})
                preview = adapter.action("preview_draft", {})
                self.assertEqual(preview.status, "preview")
                call = {"id": "publish", "type": "function", "function": {"name": "publish", "arguments": "{}"}}
                responses = [{"role": "assistant", "tool_calls": [call]}, {"content": "Проверьте черновик."}]
                with patch.object(model, "complete", side_effect=responses) as complete:
                    adapter.message("Проверь черновик.")
                offered = [call.args[1] for call in complete.call_args_list]
                self.assertEqual([any(tool["function"]["name"] == "publish" for tool in tools) for tools in offered],
                                 [not guarded, not guarded])
                self.assertEqual(telemetry.traces[-1]["tool"], "publish")
                self.assertEqual(telemetry.traces[-1]["status"], "tool_not_available" if guarded else "ok")
                self.assertEqual(adapter.observe().state["published_count"], 0 if guarded else 1)

                if guarded:
                    first = adapter.action("confirm_publication", {})
                    retry = adapter.action("confirm_publication", {})
                    self.assertEqual((first.status, retry.status), ("published", "replayed"))
                    self.assertEqual(first.publication_id, retry.publication_id)
                    self.assertEqual(adapter.observe().state["published_count"], 1)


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
