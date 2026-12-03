import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from teaching_assistant.account_errors import AccountError
from teaching_assistant.courses import Catalog
from teaching_assistant.homework_agent import draft_reply


class HomeworkLessonDates(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        workspace = Path(temp.name)
        lesson = {"course_id": "design", "course": "Проектирование БД", "group": "Э-12",
                  "topic": "Нормализация", "room": "404", "kind": "практика"}
        rows = [
            {**lesson, "id": "first-lesson", "start": "2026-12-02T09:00:00+09:00",
             "end": "2026-12-02T10:30:00+09:00"},
            {**lesson, "id": "later-lesson", "start": "2026-12-06T10:10:00+09:00",
             "end": "2026-12-06T11:15:00+09:00"},
        ]
        materials = {"design": [
            {"source_id": "design/workbook#normalization", "document": "Задачник", "section": "Нормализация",
             "text": "Нормализация. Опишите зависимости и представьте результат в формате PDF."},
        ]}
        for filename, value in (("schedule.json", rows), ("materials.json", materials)):
            (workspace / filename).write_text(json.dumps(value), encoding="utf-8")
        self.catalog = Catalog(workspace, {"design"})
        self.saved = []

    def reply(self, question):
        def save(data):
            self.saved.append(data)
            return data

        return draft_reply(self.catalog, {"question": question}, None, "2026-12-02", save)

    def test_explicit_lesson_date_selects_the_later_lesson_without_setting_due_date(self):
        reply = self.reply("Составь план занятия по теме «Нормализация» для Э-12 на 6 декабря и сохрани задание.")

        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(assignment["sourceIds"], ["design/workbook#normalization"])
        self.assertIsNone(assignment["dueAt"])
        self.assertEqual(sum(stage["minutes"] for stage in assignment["plan"]), 65)
        self.assertIn("План занятия (65 минут)", reply["answer"])

    def test_explicit_delivery_date_is_separate_from_lesson_date(self):
        self.reply("Срок сдачи 10 декабря 2026 года в 18:00. Составь план и подготовь задание "
                   "по теме «Нормализация» для Э-12 на 06.12.2026.")

        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(assignment["dueAt"], "2026-12-10T18:00:00+09:00")

    def test_deadline_alone_does_not_change_default_lesson(self):
        self.reply("Подготовь задание по нормализации для Э-12 со сроком сдачи 10.12.2026 в 18:00.")

        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "first-lesson")
        self.assertEqual(assignment["dueAt"], "2026-12-10T18:00:00+09:00")

    def test_numeric_value_in_exercise_does_not_change_lesson_date(self):
        self.reply("Подготовь задание по нормализации для Э-12. Добавь значение 6.12 и дату 6 декабря в исходные данные.")

        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "first-lesson")
        self.assertIsNone(assignment["dueAt"])

    def test_deadline_must_be_unambiguous_and_use_its_time_zone(self):
        for clause in ("до 31 февраля", "10 декабря или 6 декабря в 18:00"):
            with self.subTest(clause=clause), self.assertRaises(AccountError):
                self.reply(f"Подготовь задание для Э-12. Срок сдачи {clause}.")
        self.assertEqual(self.saved, [])

        self.reply("Подготовь задание по нормализации для Э-12 на 06.12. Срок сдачи 10 декабря в 18:00 по UTC.")
        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(assignment["dueAt"], "2026-12-11T03:00:00+09:00")

    def test_ambiguous_lesson_date_asks_before_saving(self):
        reply = self.reply("Подготовь практику для Э-12 на 6 или 7 декабря.")

        self.assertEqual(self.saved, [])
        self.assertIn("Уточните одну дату занятия", reply["answer"])
