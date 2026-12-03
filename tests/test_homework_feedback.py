import json
import unittest
from unittest.mock import Mock

from teaching_assistant.homework_agent import analyze
from teaching_assistant.local_model import LocalModelError


class HomeworkFeedback(unittest.TestCase):
    task = {"id": "test", "version": 1, "title": "Скорость",
            "body": "Вычислите среднюю скорость, укажите единицу измерения.",
            "criteria": [{"title": "Вычисление и единица измерения", "max": 8}]}
    work = {"text": "\r\nРасстояние: 6 м, время: 2 с.\r\nСкорость = 6 / 2\r\n= 3\r\n"}

    def report(self, quote):
        return {"content": json.dumps({"items": [{
            "criterion": 1, "strengths": [{"finding": "Величины правильно разделены.", "quote": quote}],
            "improvement": "Допишите единицу измерения скорости.", "score": None,
        }]}, ensure_ascii=False)}

    def test_corrected_evidence_spans_actual_lines_for_a_partial_non_sql_answer(self):
        model = Mock()
        model.complete.side_effect = [self.report("15 км/ч"), self.report("Скорость = 6 / 2 = 3")]
        review = analyze(self.task, self.work, model)
        item, = review["items"]
        self.assertEqual(item["lines"], [3, 4])
        self.assertTrue(review["text"].startswith("\n"))
        self.assertIn("Выполнено\nВеличины правильно разделены.\n«Скорость = 6 / 2\n= 3»", item["comment"])
        self.assertIn("Доработать\nДопишите единицу", item["comment"])
        self.assertIsNone(item["score"])
        self.assertEqual(review["summary"], "")
        self.assertEqual(model.complete.call_count, 2)

    def test_unsubstantiated_evidence_is_never_returned_as_a_success(self):
        model = Mock()
        model.complete.return_value = self.report("Ответ: пять минут.")
        with self.assertRaises(LocalModelError):
            analyze(self.task, self.work, model)
        self.assertEqual(model.complete.call_count, 2)
