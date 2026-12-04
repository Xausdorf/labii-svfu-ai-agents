import json
import unittest
from unittest.mock import Mock

from teaching_assistant.homework_agent import _feedback, analyze
from teaching_assistant.local_model import LocalModelTimeout
from teaching_assistant.homework_sql import incomplete_joins


class HomeworkFeedback(unittest.TestCase):
    task = {"id": "test", "version": 1, "title": "Скорость",
            "body": "Вычислите среднюю скорость, укажите единицу измерения.",
            "criteria": [{"title": "Вычисление и единица измерения", "max": 8}]}
    work = {"text": "\r\nРасстояние: 6 м, время: 2 с.\r\nСкорость = 6 / 2\r\n= 3\r\n"}

    def report(self, quote):
        return {"content": json.dumps({"items": [{
            "criterion": 1, "strengths": [{"finding": "Величины правильно разделены.", "quote": quote}],
            "shortcomings": "Единица измерения скорости отсутствует.", "score": 6,
        }]}, ensure_ascii=False)}

    def test_corrected_evidence_spans_actual_lines_for_a_partial_non_sql_answer(self):
        model = Mock()
        model.complete.side_effect = [self.report("15 км/ч"), self.report("Скорость = 6 / 2 = 3")]
        review = analyze(self.task, self.work, model)
        item, = review["items"]
        self.assertEqual(item["lines"], [3, 4])
        self.assertTrue(review["text"].startswith("\n"))
        self.assertIn("Выполнено\nВеличины правильно разделены.\n«Скорость = 6 / 2\n= 3»", item["comment"])
        self.assertIn("Недочёты\nЕдиница измерения скорости отсутствует.", item["comment"])
        self.assertEqual(item["score"], 6)
        self.assertEqual(review["summary"], "")
        self.assertEqual(model.complete.call_count, 2)

    def test_unsubstantiated_evidence_is_never_returned_as_a_success(self):
        model = Mock()
        model.complete.return_value = self.report("Ответ: пять минут.")
        review = analyze(self.task, self.work, model)
        self.assertIn("не удалось подтвердить", review["summary"])
        self.assertEqual(review["items"], [{"comment": "", "score": None, "lines": []}])
        self.assertEqual(model.complete.call_count, 2)

    def test_repeated_calculations_can_be_cited_by_their_actual_start_line(self):
        work = "v = 6 / 2\n  = 3\n\nv = 6 / 2\n  = 3"
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": "v = 6 / 2 = 3", "line": 1}],
                "shortcomings": "Во втором ответе повторено первое вычисление.",
                "issue": {"quote": "v = 6 / 2 = 3", "line": 4}, "score": 4}
        result, = _feedback({"items": [item]}, self.task["criteria"], work)
        self.assertEqual(result["lines"], [1, 2, 4, 5])
        self.assertIn("Недочёты\nВо втором ответе повторено первое вычисление.\n«v = 6 / 2\n  = 3»", result["comment"])
        for invalid_line in (None, 2, 0, "4", True, 6):
            with self.subTest(line=invalid_line):
                unverified = {**item, "issue": {**item["issue"], "line": invalid_line}}
                result, = _feedback({"items": [unverified]}, self.task["criteria"], work)
                self.assertEqual(result["lines"], [1, 2])
                self.assertTrue(result["comment"].endswith(item["shortcomings"]))

    def test_erroneous_fragment_can_have_line_evidence_without_receiving_points(self):
        item = {"criterion": 1, "strengths": [], "score": 0, "shortcomings": "Расстояние умножено на время.",
                "issue": {"quote": "6 * 2", "line": 2}}
        result, = _feedback({"items": [item]}, self.task["criteria"], "Вычисление:\n6 * 2 = 12")
        self.assertEqual(result, {"score": 0, "lines": [2], "comment": "Недочёты\nРасстояние умножено на время.\n«6 * 2»"})
        unverified = {**item, "issue": {"quote": "6 / 2", "line": 2}}
        result, = _feedback({"items": [unverified]}, self.task["criteria"], "6 * 2 = 12\n")
        self.assertEqual(result, {"score": 0, "lines": [], "comment": "Недочёты\nРасстояние умножено на время."})

    def test_fully_satisfied_criterion_earns_maximum_without_shortcomings(self):
        work = "v = 6 / 2 = 3 м/с"
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление и единица верны.", "quote": work}],
                "score": 8, "shortcomings": ""}
        result, = _feedback({"items": [item]}, self.task["criteria"], work)
        self.assertEqual(result, {"score": 8, "lines": [1], "comment": f"Выполнено\nВычисление и единица верны.\n«{work}»"})

    def test_incomplete_criterion_needs_a_number_below_maximum_and_a_reason(self):
        work = "v = 6 / 2 = 3"
        row = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": work}]}
        for score, shortcomings in ((None, "Нет единицы измерения."), (8, "Нет единицы измерения."), (6, "")):
            with self.subTest(score=score, shortcomings=shortcomings), self.assertRaises(ValueError):
                _feedback({"items": [{**row, "score": score, "shortcomings": shortcomings}]}, self.task["criteria"], work)

    def test_partial_score_survives_shortcomings_returned_as_a_list(self):
        work = "v = 6 / 2 = 3"
        assignment = {**self.task, "body": self.task["body"] + " Объясните вычисление."}
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": work, "line": 1}],
                "shortcomings": ["Единица измерения отсутствует.", "Вычисление не объяснено."], "score": 5}
        model = Mock()
        model.complete.return_value = {"content": json.dumps({"items": [item]})}
        review = analyze(assignment, {"text": work}, model)
        result, = review["items"]
        self.assertEqual(result["score"], 5)
        self.assertIn("Недочёты\nЕдиница измерения отсутствует.\nВычисление не объяснено.", result["comment"])
        self.assertEqual(review["summary"], "")

    def test_omission_does_not_need_a_quote_in_the_submission(self):
        work = "v = 6 / 2 = 3"
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": work, "line": 1}],
                "shortcomings": "Единица измерения отсутствует.",
                "issue": {"quote": "укажите единицу измерения", "line": 0}, "score": 6}
        model = Mock()
        model.complete.return_value = {"content": json.dumps({"items": [item]})}
        review = analyze(self.task, {"text": work}, model)
        result, = review["items"]
        self.assertEqual(result["score"], 6)
        self.assertEqual(result["lines"], [1])
        self.assertEqual(result["comment"], f"Выполнено\nВычисление верно.\n«{work}»\n\nНедочёты\nЕдиница измерения отсутствует.")
        self.assertEqual(review["summary"], "")

    def test_teacher_can_explicitly_require_zero_for_a_partly_correct_answer(self):
        work = "v = 6 / 2 = 3"
        rubric = [{"title": "Вычисление и единица верны — 8 баллов, иначе 0", "max": 8}]
        item = {"criterion": 1, "strengths": [{"finding": "Вычисление верно.", "quote": work}],
                "shortcomings": "Единица отсутствует. По критерию без неё выставляется 0.", "score": 0}
        for explicit in (rubric, [{"title": "Без единицы ответ не засчитывается", "max": 8}]):
            with self.subTest(rubric=explicit):
                result, = _feedback({"items": [item]}, explicit, work)
                self.assertEqual(result["score"], 0)
                self.assertIn("Выполнено\nВычисление верно.", result["comment"])

        rule = "Без единицы ответ не засчитывается."
        task = f"Вычислите скорость и укажите единицу. {rule}"
        result, = _feedback({"items": [{**item, "score_rule": rule}]}, self.task["criteria"], work, task=task)
        self.assertEqual(result["score"], 0)
        with self.assertRaises(ValueError):
            _feedback({"items": [item]}, self.task["criteria"], work, task=task)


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

    def test_sql_lexer_excludes_comments_and_quoted_data_and_recognizes_equivalent_joins(self):
        body = self.task["body"]
        for fake in ("-- LEFT JOIN", "/* outer\n/* nested */ LEFT JOIN\n*/",
                     """SELECT 'LEFT JOIN', E'it\\'s LEFT JOIN', $tag$LEFT JOIN$tag$, "LEFT JOIN";"""):
            with self.subTest(fake=fake):
                facts = incomplete_joins(body, self.inner + "\n" + fake)
                self.assertEqual(facts.missing, ["LEFT JOIN"])
                self.assertEqual(list(facts.present), ["INNER JOIN"])
        for inner in (self.inner, self.inner.replace("INNER JOIN", "JOIN")):
            left = "SELECT a.id FROM a LEFT /* gap */ OUTER\nJOIN b ON b.id = a.id;"
            self.assertIsNone(incomplete_joins(body, inner + "\n" + left))

    def test_theory_and_alternatives_do_not_impose_an_additional_query(self):
        for body in ("Напишите один запрос с INNER JOIN или LEFT JOIN.", "Напишите запрос с INNER JOIN без LEFT JOIN.",
                     "Напишите объяснение различий INNER JOIN и LEFT JOIN.",
                     "Напишите запрос с INNER JOIN и объясните отличие от LEFT JOIN.",
                     "Объясните, почему у этих двух запросов с INNER JOIN и LEFT JOIN разные результаты."):
            with self.subTest(body=body):
                self.assertIsNone(incomplete_joins(body, self.inner))

    def test_model_revises_impossible_grade_to_partial_credit_for_one_correct_query(self):
        assignment = {**self.task, "criteria": self.task["criteria"][:1]}
        row = {"criterion": 1, "strengths": [{"finding": "В первом запросе соединены ключи a и b.", "quote": self.inner}],
               "score": 6, "shortcomings": ""}
        finding = "Второй запрос с LEFT JOIN отсутствует. Из двух требуемых запросов засчитан один."
        model = Mock()
        model.complete.side_effect = [{"content": json.dumps({"items": [item]})}
                                      for item in (row, {**row, "score": 3, "shortcomings": finding})]
        review = analyze(assignment, {"text": self.inner}, model)
        self.assertEqual(review["items"][0]["score"], 3)
        self.assertIn(f"Недочёты\n{finding}", review["items"][0]["comment"])
        self.assertEqual(review["items"][0]["lines"], [1, 2])
        messages = model.complete.call_args.args[0]
        self.assertEqual(json.loads(messages[-1]["content"])["sql_syntax"]["absent_required_operators"], ["LEFT JOIN"])
        self.assertEqual(model.complete.call_count, 2)

    def test_zero_grade_is_retried_when_the_model_credited_part_of_the_solution(self):
        assignment = {**self.task, "criteria": self.task["criteria"][:1]}
        row = {"criterion": 1, "strengths": [{"finding": "Первый запрос верен.", "quote": self.inner}],
               "score": 0, "shortcomings": "Отсутствует второй запрос с LEFT JOIN."}
        model = Mock()
        model.complete.side_effect = [{"content": json.dumps({"items": [item]})}
                                      for item in (row, {**row, "score": 3})]

        review = analyze(assignment, {"text": self.inner}, model)

        self.assertEqual(review["items"][0]["score"], 3)
        self.assertEqual(review["summary"], "")

    def test_model_receives_left_and_right_tables_of_the_actual_query(self):
        assignment = {**self.task, "criteria": self.task["criteria"][:1]}
        work = self.inner + "\n-- FROM a LEFT JOIN b\nSELECT c.id FROM b AS e LEFT OUTER JOIN a AS c ON c.id = e.id;"
        row = {"criterion": 1, "strengths": [{"finding": "Первый запрос верен.", "quote": self.inner}],
               "score": 3, "shortcomings": "Во втором запросе LEFT JOIN сохраняет строки b."}
        model = Mock()
        model.complete.return_value = {"content": json.dumps({"items": [row]})}

        review = analyze(assignment, {"text": work}, model)

        self.assertEqual(review["items"][0]["score"], 3)
        request = json.loads(model.complete.call_args.args[0][-1]["content"])
        self.assertEqual(request["sql_syntax"]["left_joins"], [
            {"line": 4, "keeps_unmatched_from": "b", "drops_unmatched_from": "a"},
        ])

    def test_criteria_for_other_properties_remain_independent_of_missing_query(self):
        comparison = "-- INNER JOIN отбрасывает строки без пары, LEFT JOIN сохраняет их."
        work = self.inner + "\n" + comparison
        facts = incomplete_joins(self.task["body"], work)
        for title, fragment in (("Корректность запроса с INNER JOIN", self.inner),
                                ("Сравнение результатов", comparison), ("Читаемость запроса", self.inner),
                                ("Оформление SQL-кода", self.inner)):
            row = {"criterion": 1, "strengths": [{"finding": "Обоснование по критерию.", "quote": fragment}],
                   "score": 6, "shortcomings": ""}
            with self.subTest(title=title):
                item, = _feedback({"items": [row]}, [{"title": title, "max": 6}], work, incomplete=facts)
                self.assertEqual(item["score"], 6)
                self.assertIn(fragment, item["comment"])
        for score in (3, 6):
            with self.subTest(score=score), self.assertRaises(ValueError):
                _feedback({"items": [{**row, "score": score}]}, [{"title": "Корректность запроса с LEFT JOIN", "max": 6}],
                          work, incomplete=facts)

    def test_two_unverifiable_sql_responses_leave_only_empty_manual_fields(self):
        model = Mock()
        model.complete.return_value = {"content": "Некорректный JSON"}
        review = analyze(self.task, {"text": self.inner}, model)
        self.assertEqual(review["items"], [{"comment": "", "score": None, "lines": []}] * len(self.task["criteria"]))
        self.assertIn("не удалось подтвердить", review["summary"])
        self.assertEqual(model.complete.call_count, 2)

    def test_model_timeout_after_invalid_response_is_preserved(self):
        model = Mock()
        model.complete.side_effect = [{"content": "Некорректный JSON"}, LocalModelTimeout("Таймаут модели")]
        with self.assertRaises(LocalModelTimeout):
            analyze(self.task, {"text": self.inner}, model)
        self.assertEqual(model.complete.call_count, 2)
