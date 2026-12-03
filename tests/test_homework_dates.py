import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from teaching_assistant.local_model import LocalModelError
from teaching_assistant.account_errors import AccountError
from teaching_assistant.courses import Catalog
from teaching_assistant.homework_agent import draft_reply, homework_intent, requested_due, wants_publication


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
            {**lesson, "id": "other-group", "group": "Э-13", "start": "2026-12-03T08:00:00+09:00",
             "end": "2026-12-03T09:00:00+09:00"},
            {**lesson, "id": "other-course", "course_id": "physics", "course": "Физика",
             "start": "2026-12-03T13:00:00+09:00", "end": "2026-12-03T14:00:00+09:00"},
        ]
        materials = {"design": [
            {"source_id": "design/workbook#normalization", "document": "Задачник", "section": "Нормализация",
             "text": "Нормализация. Опишите зависимости и представьте результат в формате PDF."},
        ]}
        for filename, value in (("schedule.json", rows), ("materials.json", materials)):
            (workspace / filename).write_text(json.dumps(value), encoding="utf-8")
        self.catalog = Catalog(workspace, {"design", "physics"})
        self.saved = []

    def reply(self, question, now="2026-12-02T08:14:32+09:00", **selection):
        def save(data):
            self.saved.append(data)
            return data

        return draft_reply(self.catalog, {"question": question, **selection}, ClassroomFixtureModel(), "2026-12-02", save,
                           now=datetime.fromisoformat(now))

    def test_requests_for_homework_drafts_and_existing_coursework_take_different_routes(self):
        for question in ("Дай мне домашнее задание по нормализации", "Пожалуйста, предложи ДЗ с критериями",
                         "Нужен черновик домашнего задания для Э-12"):
            with self.subTest(question=question):
                self.assertTrue(homework_intent(question))
        for question in ("Какое ДЗ у группы Э-12?", "Что нужно сдать по домашнему заданию?",
                         "Дай мне критерии домашнего задания", "Покажи домашнее задание по нормализации"):
            with self.subTest(question=question):
                self.assertFalse(homework_intent(question))

    def test_future_lesson_without_a_deadline_keeps_the_due_date_empty(self):
        reply = self.reply("Составь план занятия по теме «Нормализация» для Э-12 на 6 декабря и сохрани задание.")

        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(assignment["sourceIds"], ["design/workbook#normalization"])
        self.assertIsNone(assignment["dueAt"])
        self.assertRegex(reply["answer"].casefold(), r"срок|дат[еу] и врем")
        self.assertEqual(sum(stage["minutes"] for stage in assignment["plan"]), 65)
        self.assertIn("План занятия (65 минут)", reply["answer"])

    def test_missing_model_cannot_generate_an_assignment(self):
        question = {"question": "Подготовь практику по нормализации для Э-12"}
        with self.assertRaisesRegex(LocalModelError, "нужна доступная"):
            draft_reply(self.catalog, question, None, "2026-12-02", self.saved.append)
        self.assertEqual(self.saved, [])

    def test_followup_uses_the_lesson_shown_even_if_it_is_on_another_day(self):
        context = {"id": "later-lesson", "day": "2026-12-06"}
        self.reply("Подготовь к ней план и практическое задание", scheduleLesson=context)
        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(sum(stage["minutes"] for stage in assignment["plan"]), 65)

    def test_new_request_and_removed_lesson_cannot_silently_reuse_a_different_slot(self):
        stale = {"id": "removed", "day": "2026-12-02"}
        result = self.reply("Составь задание по этой паре", scheduleLesson=stale)
        self.assertNotIn("homeworkId", result)
        self.assertEqual(self.saved, [])
        self.reply("Подготовь задание для Э-13 на 3 декабря", scheduleLesson=stale)
        self.assertEqual(self.saved[0]["lessonId"], "other-group")

    def test_explicit_course_name_cannot_substitute_for_an_unrelated_topic(self):
        path = self.catalog.data_dir / "schedule.json"
        row = json.loads(path.read_text(encoding="utf-8"))[0]
        row.update(course="Алгоритмы", topic="Алгоритмы сортировки")
        path.write_text(json.dumps([row]), encoding="utf-8")
        reply = self.reply("Подготовь практику по рекурсии по курсу «Алгоритмы» для Э-12")
        self.assertNotIn("homeworkId", reply)
        self.assertEqual(self.saved, [])

    def test_invalid_tool_payload_can_be_corrected_before_saving(self):
        class InvalidFirstDraft(ClassroomFixtureModel):
            def complete(self, messages, tools, **kwargs):
                reply = super().complete(messages, tools, **kwargs)
                if kwargs.get("json_mode"):
                    return reply
                function = reply["tool_calls"][0]["function"]
                if function["name"] == "save_draft" and len(messages) == 6:
                    args = json.loads(function["arguments"])
                    args["criteria"] = [{"title": "Проверка", "max": 8.0}]
                    args["body"] += "\x00"
                    function["arguments"] = json.dumps(args)
                return reply
        def save(data):
            self.saved.append(data)
            return data
        reply = draft_reply(self.catalog, {"question": "Подготовь практику по нормализации для Э-12"},
                            InvalidFirstDraft(), "2026-12-02", save)
        self.assertEqual([(event["tool"], event["status"]) for event in reply["trace"]][-2:],
                         [("save_draft", "invalid_arguments"), ("save_draft", "ok")])
        self.assertEqual(len(self.saved), 1)

    def test_plan_uses_the_selected_topic_duration_and_material_on_another_course(self):
        question = "«План и практическое задание по нормализации для Э-12 на 6 декабря»"
        self.assertTrue(homework_intent(question))
        reply = self.reply(question)
        assignment, = self.saved
        self.assertIn("План занятия (65 минут)", reply["answer"])
        self.assertIn("Опишите зависимости", reply["answer"])
        self.assertIn("PDF", reply["answer"])
        self.assertNotIn("JOIN", reply["answer"])
        self.assertEqual(assignment["criteria"], [{"title": "Обоснование решения", "max": 4}])
        self.assertEqual(reply["trace"][-1]["source_ids"], ["design/workbook#normalization"])
        self.assertFalse(homework_intent("Что сдавать по заданию?"))

    def test_rubric_is_taken_from_the_selected_teachers_material(self):
        lesson, = self.catalog.get_schedule(day="2026-12-06", group="Э-12")
        path = self.catalog.data_dir / "materials.json"
        materials = json.loads(path.read_text(encoding="utf-8"))
        personal = materials["design"][0]
        personal.update(source_id="teacher-file#exercise", section="Практикум",
                        text="Нормализация. Опишите зависимости и представьте результат в формате PDF. "
                             "Построение модели — 7 баллов, проверка — 3 балла.")
        path.write_text(json.dumps(materials), encoding="utf-8")
        reply = self.reply("план и задание по нормализации для Э-12 на 6 декабря")
        assignment, = self.saved
        self.assertEqual(assignment["criteria"], [{"title": "Построение модели", "max": 7}, {"title": "Проверка", "max": 3}])
        self.assertEqual(assignment["sourceIds"], ["teacher-file#exercise"])
        self.assertIn("source=teacher-file%23exercise", reply["answer"])
        self.assertEqual(reply["trace"][0]["lesson_id"], lesson["id"])

    def test_conflicting_handouts_require_a_choice_before_applying_rubric_and_deadline(self):
        question = "Составь задание по нормализации для Э-12 на 6 декабря"
        path = self.catalog.data_dir / "materials.json"
        book = json.loads(path.read_text(encoding="utf-8"))
        first = book["design"][0]
        first["text"] += " Срок сдачи: 8 декабря 2026 в 18:00. Обоснование — 4 балла."
        second = {**first, "source_id": "teacher/guide#variant", "section": "Вариант 2",
                  "text": "Нормализация. Опишите зависимости в формате PDF. Сдать до 9 декабря 2026 в 13:15. Обоснование — 5 баллов."}
        book["design"].append(second)
        path.write_text(json.dumps(book), encoding="utf-8")
        ambiguous = self.reply(question)
        self.assertIn("критерии оценки", ambiguous["answer"])
        self.assertIn("срок сдачи", ambiguous["answer"])
        self.assertIn("teacher%2Fguide%23variant", ambiguous["answer"])
        self.assertCountEqual([row["source"] for row in ambiguous["homeworkOptions"]], [first["source_id"], second["source_id"]])
        self.assertEqual(self.saved, [])
        chosen = self.reply(question, homeworkSource=second["source_id"])
        assignment, = self.saved
        self.assertEqual(assignment["criteria"], [{"title": "Обоснование", "max": 5}])
        self.assertEqual(assignment["dueAt"], "2026-12-09T13:15:00+09:00")
        self.assertIn("Источник срока", chosen["answer"])
        self.assertIn("Источник критериев", chosen["answer"])
        self.assertFalse(assignment.get("learningOutcomes"))
        self.assertFalse(assignment.get("plan"))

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

    def test_a_date_without_time_is_kept_for_clarification(self):
        reply = self.reply("Подготовь задание по нормализации для Э-12 до 10 декабря.")
        assignment, = self.saved
        self.assertIsNone(assignment["dueAt"])
        self.assertEqual(assignment["requestedDueDate"], "2026-12-10")
        self.assertIn("На какое время 10.12.2026", reply["answer"])

    def test_deadline_must_be_unambiguous_and_use_its_time_zone(self):
        for clause in ("до 31 февраля", "10 декабря или 6 декабря в 18:00"):
            with self.subTest(clause=clause), self.assertRaises(AccountError):
                self.reply(f"Подготовь задание для Э-12. Срок сдачи {clause}.")
        self.assertEqual(self.saved, [])

        self.reply("Подготовь задание по нормализации для Э-12 на 06.12. Срок сдачи 10 декабря в 18:00 по UTC.")
        assignment, = self.saved
        self.assertEqual(assignment["lessonId"], "later-lesson")
        self.assertEqual(assignment["dueAt"], "2026-12-11T03:00:00+09:00")

    def test_deadline_with_named_zone_crosses_midnight_in_yakutsk(self):
        day = datetime(2026, 12, 2).date()
        for zone in ("по московскому времени", "МСК", "UTC+3", "по UTC+3", "по GMT+03:00", "+03:00"):
            with self.subTest(zone=zone):
                command = f"Срок 6 декабря в 21:15 {zone}. Опубликуй."
                self.assertTrue(homework_intent(command))
                self.assertEqual(requested_due(command, day), ("2026-12-07T03:15:00+09:00", None))
        self.assertEqual(requested_due("Срок 6 декабря в 18:00 по GMT-05:00.", day),
                         ("2026-12-07T08:00:00+09:00", None))

    def test_deadline_with_an_unknown_named_zone_requests_clarification(self):
        day = datetime(2026, 12, 2).date()
        for zone in ("по Берлину", "по берлинскому времени", "по времени Берлина", "по UTC+03:90", "GMT+240"):
            with self.subTest(zone=zone), self.assertRaisesRegex(AccountError, "часовой пояс"):
                requested_due(f"Поставь срок 6 декабря в 18:00 {zone}.", day)
        self.assertEqual(requested_due("Срок 6 декабря в 18:00 по курсу «Алгебра».", day),
                         ("2026-12-06T18:00:00+09:00", None))
        revised = "Опубликуй это задание со сроком 7 декабря в 10:30 по Якутску."
        self.assertTrue(wants_publication(revised))
        self.assertEqual(requested_due(revised, day), ("2026-12-07T10:30:00+09:00", None))

    def test_relative_deadline_uses_the_day_in_the_teachers_requested_zone(self):
        night = datetime.fromisoformat("2026-12-03T02:30:00+09:00")
        for date_label, due in (("сегодня", "2026-12-03"), ("завтра", "2026-12-04")):
            with self.subTest(date_label=date_label):
                self.assertEqual(requested_due(f"Срок {date_label} в 21:15 по Москве", night),
                                 (due + "T03:15:00+09:00", None))

    def test_ambiguous_lesson_date_asks_before_saving(self):
        reply = self.reply("Подготовь практику для Э-12 на 6 или 7 декабря.")

        self.assertEqual(self.saved, [])
        self.assertIn("Уточните одну дату занятия", reply["answer"])
