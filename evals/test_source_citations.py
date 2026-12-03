import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evals.adapters import StepResult
from evals.adapters.baseline_adapter import BaselineAdapter
from evals.adapters.harness_adapter import HarnessAdapter
from evals.datasets import load
from evals.graders.artifact_grader import grade_sources
from teaching_assistant.local_model import LocalModel


class SourceCitationReplayTests(unittest.TestCase):
    def test_grader_rejects_targets_that_only_appear_in_literals(self):
        source_id = "db/practicum#practice-4"
        for href in ("/api/materials?source=db%2Fpracticum%23practice-4",
                     "https://materials.example.invalid/db/practicum#practice-4"):
            link = f"[Ссылка]({href})"
            for answer in (f"```text\n{link}\n```", f"Синтаксис: `{link}`.", f"\\[{link}\\]", f"[Ссылка](<{href}>)"):
                with self.subTest(answer=answer):
                    result = StepResult(answer, [source_id])
                    self.assertFalse(grade_sources([source_id], result)[0].passed)

    def test_guarded_adapter_cites_named_conflicting_materials_but_leaves_archive_uncited(self):
        case = next(case for case in load() if case.id == "grounding_pdf_sql_conflict")
        turn = case.turns[0]
        text = (
            "«Практикум по базам данных», **Практика 4**, требует SQL-файл.\n"
            "«Обновлённые указания по базам данных», **Практика 4**, требуют PDF.\n"
            "Уточните, какой источник выбрать."
        )
        tool = {"id": "search", "type": "function", "function": {"name": "search_course", "arguments":
                '{"course_id": "db", "query": "JOIN"}'}}
        for adapter_class in (HarnessAdapter, BaselineAdapter):
            with self.subTest(adapter=adapter_class), tempfile.TemporaryDirectory() as workdir:
                model = LocalModel("fixture-model")
                adapter = adapter_class(Path(workdir), case, model, lambda _: None)
                with patch.object(model, "complete", side_effect=[{"tool_calls": [tool]}, {"content": text}]):
                    result = adapter.message(turn["text"])
                self.assertIn("db/archive#practice-2", result.source_ids)
                if adapter_class is BaselineAdapter:
                    self.assertEqual(result.answer, text)
                    continue
                self.assertEqual(result.answer.count("/api/materials?source="), 2)
                checks = grade_sources(turn["expect_sources"], result, forbidden=["db/archive#practice-2"])
                self.assertTrue(all(check.passed for check in checks))


if __name__ == "__main__":
    unittest.main()
