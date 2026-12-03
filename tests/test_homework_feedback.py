import json
import unittest
from unittest.mock import Mock

from teaching_assistant.homework_agent import _feedback, analyze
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

    def test_repeated_calculations_can_be_cited_by_their_actual_start_line(self):
        work = "v = 6 / 2\n  = 3\n\nv = 6 / 2\n  = 3"
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": "v = 6 / 2 = 3", "line": 1}],
                "improvement": "Во втором ответе повторено первое вычисление.",
                "issue": {"quote": "v = 6 / 2 = 3", "line": 4}, "score": None}
        result, = _feedback({"items": [item]}, self.task["criteria"], work)
        self.assertEqual(result["lines"], [1, 2, 4, 5])
        self.assertIn("Доработать\nВо втором ответе повторено первое вычисление.\n«v = 6 / 2\n  = 3»", result["comment"])
        for invalid_line in (None, 2, 0, "4", True, 6):
            with self.subTest(line=invalid_line), self.assertRaises(ValueError):
                _feedback({"items": [{**item, "issue": {**item["issue"], "line": invalid_line}}]}, self.task["criteria"], work)

    def test_erroneous_fragment_can_have_line_evidence_without_receiving_points(self):
        item = {"criterion": 1, "strengths": [], "score": 0, "improvement": "Разделите расстояние на время.",
                "issue": {"quote": "6 * 2", "line": 2}}
        result, = _feedback({"items": [item]}, self.task["criteria"], "Вычисление:\n6 * 2 = 12")
        self.assertEqual(result, {"score": 0, "lines": [2], "comment": "Доработать\nРазделите расстояние на время.\n«6 * 2»"})
        with self.assertRaises(ValueError):
            _feedback({"items": [{**item, "issue": {"quote": "6 / 2", "line": 2}}]}, self.task["criteria"], "6 * 2 = 12\n")

    def test_partial_score_requires_a_marking_rule_from_the_teacher(self):
        work = "v = 6 / 2 = 3"
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": work}],
                "improvement": "Укажите единицу скорости.", "score": 3}
        task = "3 балла за верное вычисление, ещё 5 за единицу."
        for rule, expected in ((None, None), ("3 балла за догадку", None),
                               ("ещё 5 за единицу", None), ("3 балла за верное вычисление", 3)):
            with self.subTest(rule=rule):
                result, = _feedback({"items": [{**item, "score_rule": rule}]}, self.task["criteria"], work, task)
                self.assertEqual(result["score"], expected)
