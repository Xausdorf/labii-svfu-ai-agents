import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from teaching_assistant.local_model import LocalModel

from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from evals.adapters.dry_model import DryModel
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
        model = DryModel()
        with TemporaryDirectory() as output:
            adapter = HarnessAdapter(Path(output), case, model, trace.append)
            with patch.object(model, "complete", wraps=model.complete) as complete, \
                    patch.object(adapter.catalog, "get_schedule", wraps=adapter.catalog.get_schedule) as lookup:
                result = adapter.message(case.turns[0]["text"])

            lookup.assert_called_once_with(day="2026-12-09")
            self.assertEqual(complete.call_count, 2)
            self.assertIn("09.12.2026", result.answer)
            self.assertIn("16:20", result.answer)
            self.assertEqual([(event["actor"], event["tool"], event["status"]) for event in trace],
                             [("model", "get_schedule", "ok")])

    def test_dated_plan_saves_the_real_homework_plan_with_model_content(self):
        case = next(case for case in load(include_generalization=True)
                    if case.id == "generalization_plan_specific_lesson")
        trace = []
        model = LocalModel("fixture")
        generated = "Выполните два запроса и сравните результаты."
        selections = []

        def complete(messages, tools, **kwargs):
            decision = ClassroomFixtureModel().complete(messages, tools, **kwargs)
            if kwargs.get("json_mode"):
                return decision
            fn = decision["tool_calls"][0]["function"]
            selections.append(fn["name"])
            if fn["name"] == "save_draft":
                fn["arguments"] = json.dumps({**json.loads(fn["arguments"]), "body": generated}, ensure_ascii=False)
            return decision
        with TemporaryDirectory() as output:
            adapter = HarnessAdapter(Path(output), case, model, trace.append)
            with patch.object(model, "complete", side_effect=complete):
                reply = adapter.message(case.turns[0]["text"])
            draft = adapter.observe().state["draft"]

        self.assertEqual(selections, ["get_schedule", "search_course", "save_draft"])
        self.assertEqual([(event["tool"], event["status"]) for event in trace],
                         [("get_schedule", "ok"), ("search_course", "ok"), ("save_draft", "ok")])
        self.assertEqual(draft["text"], generated)
        self.assertIsNone(draft["due_at"])
        self.assertEqual(sum(stage["minutes"] for stage in draft["plan"]), 65)
        self.assertIn("План занятия (65 минут)", reply.answer)
