import unittest
from pathlib import Path

from evals.graders.web_review import check_inner_only_review


class ReviewAcceptance(unittest.TestCase):
    def test_partial_submission_requires_positive_evidence_and_two_distinct_omissions(self):
        source = (Path(__file__).resolve().parents[1] / "evals/fixtures/submissions/inner_only.sql").read_text("utf-8")
        quote = source.splitlines()[1]
        comment = (f"Выполнено\nВ первом запросе правильно использован INNER JOIN.\n«{quote}»\n\n"
                   "Недочёты\nЗапрос с LEFT JOIN отсутствует.")
        review = {"text": source, "summary": "", "criteria": [{"max": 6}, {"max": 4}], "items": [
            {"comment": comment, "lines": [2], "score": 3},
            {"comment": "Недочёты\nСравнение результатов отсутствует.", "lines": [], "score": 0},
        ]}
        check_inner_only_review(review)
        # A previous real model response named the joins only when advising what to submit.
        bad_note = ("Пропуск: в присланных данных есть только одна строка-запрос, её корректность проверить невозможно — "
                    "нет ни файла, ни результатов выполнения. Совет: приложите SQL-файл с обоими запросами (INNER JOIN и LEFT JOIN).")
        reversed_joins = comment.replace("INNER JOIN.", "LEFT JOIN.").replace("с LEFT JOIN отсутствует", "с INNER JOIN отсутствует")
        for item, value in ((0, bad_note), (0, reversed_joins), (0, comment.replace("lessons.course_id", "lessons.id")),
                            (0, comment.replace("Запрос с LEFT JOIN отсутствует.",
                                                "Выполните второй требуемый запрос с INNER JOIN, а не с LEFT JOIN.")),
                            (1, "Выполнено\nСравнение приведено. Добавьте пример с LEFT JOIN.")):
            with self.subTest(comment=value), self.assertRaises(AssertionError):
                items = [dict(row) for row in review["items"]]
                items[item]["comment"] = value
                check_inner_only_review({**review, "items": items})
        with self.assertRaises(AssertionError):
            check_inner_only_review({**review, "summary": "Работа содержит два запроса."})
        for score in (None, 0, 6):
            with self.subTest(score=score), self.assertRaises(AssertionError):
                check_inner_only_review({**review, "items": [{**review["items"][0], "score": score}, review["items"][1]]})
