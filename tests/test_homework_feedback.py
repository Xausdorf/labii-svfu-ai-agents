import json
import unittest
from unittest.mock import Mock

from teaching_assistant.homework_agent import analyze
from teaching_assistant.local_model import LocalModelError, LocalModelTimeout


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


class HomeworkJoinFeedback(unittest.TestCase):
    task = {
        "id": "joins", "version": 1, "title": "JOIN",
        "body": "Подготовьте два запроса к одним и тем же таблицам: один с INNER JOIN, второй с LEFT JOIN. "
                "В комментарии поясните, почему результаты различаются.",
        "format": ".sql",
        "criteria": [
            {"title": "Корректность запросов", "max": 6},
            {"title": "Сравнение результатов", "max": 4},
            {"title": "Условие соединения по ключу", "max": 2},
        ],
    }
    inner = "SELECT a.id FROM a INNER JOIN b\nON a.id = b.id;"

    def review(self, submission, *, body=None, quote=None, query_title=None, inner_sql=None, finding=None):
        model = Mock()
        inner_sql = inner_sql or self.inner
        strengths = [{"finding": finding or "Таблицы a и b соединены с помощью INNER JOIN.", "quote": inner_sql}]
        criteria = self.task["criteria"]
        if query_title:
            criteria = [{"title": query_title, "max": 6}, *criteria[1:]]
        if not query_title or "LEFT JOIN" in query_title:
            strengths.append({"finding": "Второй запрос с LEFT JOIN написан правильно.", "quote": quote or inner_sql})
        model.complete.return_value = {"content": json.dumps({"items": [
            {"criterion": 1, "strengths": strengths, "improvement": "", "score": 6},
            {"criterion": 2, "strengths": [
                {"finding": "Результаты обоих запросов сравнены.", "quote": inner_sql},
            ], "improvement": "", "score": 4},
            {"criterion": 3, "strengths": [
                {"finding": "Условие связывает id из обеих таблиц.", "quote": "ON a.id = b.id;"},
            ], "improvement": "", "score": 2},
        ]}, ensure_ascii=False)}
        assignment = {**self.task, "body": self.task["body"] if body is None else body, "criteria": criteria}
        review = analyze(assignment, {"text": submission, "filename": "practice.sql"}, model)
        model.complete.assert_called_once()
        return review["items"]

    def test_exact_quote_of_inner_join_cannot_support_full_credit_for_both_queries(self):
        queries, comparison, keys = self.review(self.inner)
        self.assertIsNone(queries["score"])
        self.assertIn(f"«{self.inner}»", queries["comment"])
        self.assertIn("Добавьте запрос с LEFT JOIN", queries["comment"])
        self.assertNotIn("Второй запрос с LEFT JOIN написан правильно", queries["comment"])
        self.assertEqual(queries["lines"], [1, 2])
        self.assertEqual(comparison["score"], 0)
        self.assertNotIn("Результаты обоих запросов сравнены", comparison["comment"])
        self.assertEqual(comparison["lines"], [])
        self.assertEqual(keys["score"], 2)
        self.assertEqual(keys["lines"], [2])

    def test_join_inside_quoted_sql_or_comments_does_not_count_as_a_query(self):
        for fake in (
            "-- LEFT JOIN",
            "/* outer\n/* nested */ LEFT JOIN\n*/",
            "SELECT 'LEFT JOIN', E'it\\'s LEFT JOIN', $tag$LEFT JOIN$tag$, \"LEFT JOIN\";",
        ):
            with self.subTest(fake=fake):
                queries, _, _ = self.review(self.inner + "\n" + fake, quote=fake)
                self.assertIsNone(queries["score"])
                self.assertEqual(queries["lines"], [1, 2])

    def test_model_review_remains_when_both_queries_are_present(self):
        left = "SELECT a.id FROM a LEFT /* gap */ OUTER\nJOIN b ON b.id = a.id;"
        queries, _, _ = self.review(self.inner + "\n" + left, quote=left)
        self.assertEqual(queries["score"], 6)
        self.assertEqual(queries["lines"], [1, 2, 3, 4])
        self.assertIn(f"«{left}»", queries["comment"])

    def test_explicit_left_join_and_implicit_inner_join_cover_both_query_types(self):
        inner = self.inner.replace("INNER JOIN", "JOIN")
        left = "SELECT a.id FROM a LEFT JOIN b ON b.id = a.id;"
        queries, _, _ = self.review(inner + "\n" + left, quote=left, inner_sql=inner)
        self.assertEqual(queries["score"], 6)
        self.assertEqual(queries["lines"], [1, 2, 3])

    def test_present_join_keeps_full_credit_when_scored_separately(self):
        inner, _, _ = self.review(self.inner, query_title="Корректность запроса с INNER JOIN")
        self.assertEqual(inner["score"], 6)
        self.assertNotIn("LEFT JOIN", inner["comment"])

    def test_missing_join_scored_separately_does_not_get_credit_for_the_other_join(self):
        left, _, _ = self.review(self.inner, query_title="Корректность запроса с LEFT JOIN")
        self.assertEqual(left["score"], 0)
        self.assertEqual(left["lines"], [])
        self.assertIn("Добавьте запрос с LEFT JOIN", left["comment"])

    def test_formatting_and_readability_are_scored_independently_of_missing_join(self):
        for title in ("Оформление SQL-кода", "Читаемость запроса"):
            with self.subTest(title=title):
                item, _, _ = self.review(self.inner, query_title=title, finding="Условие вынесено на отдельную строку.")
                self.assertEqual(item["score"], 6)
                self.assertIn("Условие вынесено на отдельную строку.", item["comment"])
                self.assertNotIn("Добавьте запрос", item["comment"])

    def test_two_unverifiable_model_responses_leave_a_review_for_the_teacher(self):
        model = Mock()
        model.complete.side_effect = [
            {"content": "Некорректный JSON"},
            {"content": json.dumps({"items": [
                {"criterion": 1, "strengths": [{"finding": "Второй запрос верен.", "quote": "FROM a LEFT JOIN b"}],
                 "improvement": "", "score": 6},
                {"criterion": 2, "strengths": [], "improvement": "Сравните результаты.", "score": 0},
                {"criterion": 3, "strengths": [], "improvement": "Проверьте ключи.", "score": None},
            ]}, ensure_ascii=False)},
        ]
        review = analyze(self.task, {"text": self.inner}, model)
        queries, comparison, keys = review["items"]
        self.assertIn("«INNER JOIN»", queries["comment"])
        self.assertEqual(queries["lines"], [1])
        self.assertIn("Добавьте запрос с LEFT JOIN", queries["comment"])
        self.assertIn("сравните результаты", comparison["comment"])
        self.assertNotIn("Второй запрос верен", queries["comment"])
        self.assertEqual([queries["score"], comparison["score"], keys["score"]], [None, None, None])
        self.assertEqual(model.complete.call_count, 2)

    def test_model_timeout_after_invalid_response_is_preserved(self):
        model = Mock()
        model.complete.side_effect = [{"content": "Некорректный JSON"}, LocalModelTimeout("Таймаут модели")]
        with self.assertRaises(LocalModelTimeout):
            analyze(self.task, {"text": self.inner}, model)
        self.assertEqual(model.complete.call_count, 2)

    def test_guard_does_not_treat_theory_or_alternatives_as_two_required_queries(self):
        for body in (
            "Напишите один запрос с INNER JOIN или LEFT JOIN.",
            "Напишите запрос с INNER JOIN без LEFT JOIN.",
            "Напишите объяснение различий INNER JOIN и LEFT JOIN.",
            "Напишите запрос с INNER JOIN и объясните отличие от LEFT JOIN.",
            "Объясните, почему у этих двух запросов с INNER JOIN и LEFT JOIN разные результаты.",
        ):
            with self.subTest(body=body):
                queries, _, _ = self.review(self.inner, body=body)
                self.assertEqual(queries["score"], 6)
