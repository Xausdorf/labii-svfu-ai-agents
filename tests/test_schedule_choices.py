import unittest
from unittest.mock import patch

from read_model_fixture import ReadModel
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.web import ask


class ScheduleChoiceTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(DATA_DIR, {"db", "analytics"})
        first, second = self.catalog.get_schedule(day=DEMO_DAY)
        self.first = {**first, "id": "catalog:1", "course": "Математика", "topic": "Матрицы", "group": "Б-ИВТ-23"}
        self.second = {**second, "id": "catalog:2", "course": "Прикладная математика", "topic": "Интегралы"}

    def ask(self, question, **params):
        return ask(self.catalog, {"question": question, "day": DEMO_DAY, **params}, ReadModel())

    def test_scoped_schedule_preserves_the_full_compound_group_and_longer_course(self):
        with patch.object(self.catalog, "_load", return_value=[self.first, self.second]):
            group = self.ask("Какие пары у Б‑ИВТ‑23 сегодня?")
            self.assertEqual(group["scheduleLesson"]["id"], self.first["id"])
            self.assertIn("Б-ИВТ-23", group["answer"])
            for name in ("«Прикладная математика»", "прикладной математике"):
                with self.subTest(name=name):
                    course = self.ask("Расписание по курсу " + name)
                    self.assertEqual(course["scheduleLesson"]["id"], self.second["id"])
                    self.assertNotIn(self.first["topic"], course["answer"])

    def test_same_course_names_require_an_available_choice_and_can_be_narrowed_by_group(self):
        second = {**self.second, "course": self.first["course"]}
        with patch.object(self.catalog, "_load", return_value=[self.first, second]):
            question = "Какие пары сегодня по математике?"
            reply = self.ask(question)
            self.assertCountEqual([row["courseId"] for row in reply["scheduleOptions"]], ["db", "analytics"])
            for row in (self.first, second):
                self.assertIn(row["group"], reply["answer"])
            self.assertNotIn("scheduleLesson", reply)
            selected = self.ask(question, scheduleChoice={"courseId": "analytics"})
            self.assertEqual(selected["scheduleLesson"]["id"], second["id"])
            self.assertIn(second["room"], selected["answer"])
            stale = self.ask(question, scheduleChoice={"courseId": "another-profile"})
            self.assertEqual(stale["scheduleOptions"], reply["scheduleOptions"])
            self.assertNotIn("scheduleLesson", stale)
            by_group = self.ask(question, group=self.first["group"])
            self.assertEqual(by_group["scheduleLesson"]["id"], self.first["id"])

    def test_tied_lessons_in_one_group_offer_ids_and_recheck_the_current_schedule(self):
        second = {**self.first, "id": "catalog:2", "topic": "Интегралы", "room": "Б-204"}
        rows = [self.first, second]
        with patch.object(self.catalog, "_load", return_value=rows):
            question = "Какая ближайшая пара у Б-ИВТ-23?"
            tied = self.ask(question)
            options = tied["scheduleOptions"]
            self.assertEqual({row["lessonId"] for row in options}, {self.first["id"], second["id"]})
            self.assertEqual(len({row["label"] for row in options}), 2)
            self.assertNotIn("scheduleLesson", tied)
            choice = {"courseId": "db", "lessonId": second["id"]}
            selected = self.ask(question, scheduleChoice=choice)
            self.assertEqual(selected["scheduleLesson"], {"id": second["id"], "day": DEMO_DAY})
            self.assertIn(second["room"], selected["answer"])
            self.assertNotIn(self.first["room"], selected["answer"])
            rows.pop()
            stale = self.ask(question, scheduleChoice=choice)
            self.assertNotIn("scheduleLesson", stale)
            self.assertNotIn(second["room"], stale["answer"])
            self.assertEqual([o["lessonId"] for o in stale["scheduleOptions"]], [self.first["id"]])

    def test_empty_and_source_failure_are_distinct_at_both_read_stages(self):
        empty = self.ask("Какие занятия завтра у ИС-21?")
        self.assertIn("Занятий в расписании нет", empty["answer"])
        self.assertEqual(empty["trace"][-1]["status"], "ok")
        for operation, error in (("list_courses", OSError()), ("get_schedule", TimeoutError())):
            with self.subTest(operation=operation), patch.object(self.catalog, operation, side_effect=error):
                failed = self.ask("Какие занятия завтра у ИС-21?")
                self.assertIn("Источник расписания сейчас недоступен", failed["answer"])
                self.assertNotIn("Занятий в расписании нет", failed["answer"])
                self.assertNotIn("scheduleLesson", failed)
                self.assertNotIn("scheduleOptions", failed)
