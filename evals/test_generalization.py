import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from teaching_assistant.local_model import LocalModel

from evals.adapters.harness_adapter import HarnessAdapter
from evals.datasets import load


class GeneralizationSuiteTests(unittest.TestCase):
    def test_is_opt_in_and_preserves_protocol_mapping(self):
        baseline = load()
        expanded = load(include_generalization=True)
        probes = [case for case in expanded if case.suite == "generalization"]

        self.assertEqual(len(baseline), 33)
        self.assertEqual(baseline, [case for case in expanded if case.suite != "generalization"])
        self.assertEqual(len(probes), 7)
        self.assertTrue(all(case.tz_scenario is None and not case.protocol_trace for case in probes))
        self.assertIn("Какие пары есть 9-го?", [turn.get("text") for case in probes for turn in case.turns])

    def test_schedule_case_uses_web_entrypoint_and_catalog_trace(self):
        case = next(case for case in load(include_generalization=True) if case.id == "generalization_day_of_month")
        trace = []
        model = LocalModel("fixture")
        with TemporaryDirectory() as output:
            adapter = HarnessAdapter(Path(output), case, model, trace.append)
            with patch.object(model, "complete", side_effect=AssertionError("Schedule should not need a model")), \
                    patch.object(adapter.catalog, "get_schedule", wraps=adapter.catalog.get_schedule) as lookup:
                result = adapter.message(case.turns[0]["text"])

            lookup.assert_called_once_with(day="2026-12-09")
            self.assertIn("09.12.2026", result.answer)
            self.assertIn("16:20", result.answer)
            self.assertEqual([(event["actor"], event["tool"], event["status"]) for event in trace],
                             [("model", "get_schedule", "ok")])
