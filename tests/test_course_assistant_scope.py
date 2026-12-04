import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from read_model_fixture import ReadModel, tool_message
from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from teaching_assistant.announcement_agent import announcement_reply
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DEMO_DAY
from teaching_assistant.homework_agent import draft_reply
from teaching_assistant.web import ask


SUBJECT = "6d029353-fd34-4249-af86-1442afa007ef"
PRIVATE_COURSE = "subject:" + SUBJECT


class TeacherCatalog(Catalog):
    def subject_course(self, subject_id):
        return PRIVATE_COURSE if subject_id == SUBJECT else None

    def canonical_course(self, course_id):
        return PRIVATE_COURSE if course_id == "personal:Прежнее название" else None


class CourseAssistantScopeTests(unittest.TestCase):
    def setUp(self):
        workspace = Path(self.enterContext(TemporaryDirectory()))
        lesson = {"group": "Э-12", "topic": "Нормализация", "room": "404", "kind": "практика",
                  "start": DEMO_DAY + "T09:00:00+09:00", "end": DEMO_DAY + "T10:30:00+09:00", "revision": 0}
        private = {**lesson, "id": "private-lesson", "course_id": PRIVATE_COURSE, "course": "Архитектура данных"}
        shared = {**lesson, "id": "shared-lesson", "course_id": "shared", "course": "Хранилища данных"}
        private_source = {"source_id": "private-source", "document": "Пособие по архитектуре", "section": "Нормализация",
                          "text": "Сдайте диаграмму в формате PDF."}
        shared_source = {"source_id": "shared-source", "document": "Пособие по хранилищам", "section": "Нормализация",
                         "text": "Сдайте таблицу в формате CSV."}
        (workspace / "schedule.json").write_text(json.dumps([private, shared]), encoding="utf-8")
        (workspace / "materials.json").write_text(json.dumps({PRIVATE_COURSE: [private_source],
                                                               "shared": [shared_source]}), encoding="utf-8")
        self.catalog = TeacherCatalog(workspace, {PRIVATE_COURSE, "shared"})

    def request(self, question, model=None, **context):
        return ask(self.catalog, {"question": question, "day": DEMO_DAY, "subjectId": SUBJECT, **context},
                   model or ReadModel())

    def test_schedule_in_subject_uses_its_lesson_when_group_is_shared(self):
        reply = self.request("Какие пары у Э-12 сегодня?")
        self.assertEqual(reply.get("scheduleLesson"), {"id": "private-lesson", "day": DEMO_DAY})
        self.assertNotIn("Хранилища данных", reply["answer"])

    def test_explicit_schedule_course_cannot_conflict_with_subject(self):
        reply = self.request("Покажи расписание по курсу «Хранилища данных».")
        self.assertNotIn("scheduleLesson", reply)
        self.assertEqual(reply["trace"], [])
        self.assertIn("предмет", reply["answer"].casefold())

    def test_active_course_is_used_for_submission_question_with_group(self):
        reply = self.request("Что сдавать по нормализации для Э-12?")
        self.assertEqual([source["course_id"] for source in reply["sources"]], [PRIVATE_COURSE])
        self.assertIn("PDF", reply["answer"])

    def test_material_choice_cannot_conflict_with_active_course(self):
        reply = self.request("Что сдавать по нормализации?", materialCourse="shared")
        self.assertEqual(reply["sources"], [])
        self.assertIn("предмет", reply["answer"].casefold())

    def test_existing_material_choice_resolves_a_linked_legacy_course(self):
        reply = self.request("Что сдавать по нормализации?", materialCourse="personal:Прежнее название")
        self.assertEqual([source["course_id"] for source in reply["sources"]], [PRIVATE_COURSE])

    def test_a_search_tool_call_uses_server_resolved_course(self):
        class WrongCourseModel(ReadModel):
            def complete(self, messages, tools, **options):
                if not any(item["role"] == "tool" for item in messages):
                    return tool_message("search_course", {"course_id": "shared", "query": "Нормализация"})
                return super().complete(messages, tools, **options)

        reply = self.request("Найди материалы про нормализацию.", WrongCourseModel())
        self.assertEqual([source["source_id"] for source in reply["sources"]], ["private-source"])

    def test_group_and_workspace_date_do_not_become_required_words_in_material_search(self):
        class SearchWithScopeModel(ReadModel):
            def complete(self, messages, tools, **options):
                if not any(item["role"] == "tool" for item in messages):
                    return tool_message("search_course", {"course_id": PRIVATE_COURSE,
                                                          "query": f"Нормализация Э-12 {DEMO_DAY}"})
                return super().complete(messages, tools, **options)

        reply = self.request("Что сдавать по нормализации для Э-12? Ответь кратко.", SearchWithScopeModel())
        self.assertEqual([source["source_id"] for source in reply["sources"]], ["private-source"])

    def test_active_course_scopes_lesson_for_homework_draft(self):
        saved = []

        def save(data):
            saved.append(data)
            return data

        payload = {"question": "Подготовь практическое задание по нормализации для Э-12", "subjectId": SUBJECT}
        reply = draft_reply(self.catalog, payload, ClassroomFixtureModel(), DEMO_DAY, save)
        self.assertIn("homeworkId", reply)
        self.assertEqual([(draft["courseId"], draft["lessonId"], draft["sourceIds"]) for draft in saved],
                         [(PRIVATE_COURSE, "private-lesson", ["private-source"])])

    def test_active_course_scopes_announcement_recipient_and_source(self):
        saved = []

        def save(data):
            saved.append(data)
            return data

        payload = {"question": "Составь объявление для Э-12 по материалам «Нормализация».", "subjectId": SUBJECT}
        reply = announcement_reply(self.catalog, payload, ClassroomFixtureModel, save, today=date.fromisoformat(DEMO_DAY))
        self.assertIn("homeworkId", reply)
        self.assertEqual([(draft["courseId"], draft["group"], draft["sourceIds"]) for draft in saved],
                         [(PRIVATE_COURSE, "Э-12", ["private-source"])])

    def test_calendar_proposes_active_course_id_when_adding_a_lesson(self):
        model = Mock()

        def propose(messages, tools):
            function = tools[0]["function"]
            args = {key: value["enum"][0] for key, value in function["parameters"]["properties"].items() if "enum" in value}
            return tool_message(function["name"], args)

        model.complete.side_effect = propose
        result = self.request("Добавь пару для Э-12 3 декабря с 10:00 до 11:30", model)
        change, = result.get("calendarChanges", [])
        self.assertEqual((change["action"], change["lesson"]["courseId"], change["lesson"]["course"]),
                         ("create", PRIVATE_COURSE, "Архитектура данных"))

    def test_calendar_cannot_move_a_lesson_from_a_different_subject(self):
        result = self.request("Перенеси пару по курсу «Хранилища данных» 2 декабря на 14:00", Mock())
        self.assertNotIn("calendarChanges", result)
        self.assertIn("предмет", result["answer"].casefold())

    def test_slides_cannot_reuse_lesson_that_conflicts_with_active_course(self):
        result = self.request("Сделай слайды к этому занятию", ReadModel(),
                              scheduleLesson={"id": "shared-lesson", "day": DEMO_DAY})
        self.assertNotIn("presentation", result)
        self.assertEqual(result["trace"], [])
        self.assertIn("предмет", result["answer"].casefold())

    def test_slides_read_the_course_of_a_validated_lesson_reference(self):
        class SlideModel(ReadModel):
            def complete(self, messages, tools, **options):
                names = {tool["function"]["name"] for tool in tools}
                if names == {"search_course"}:
                    return tool_message("search_course", {"course_id": "shared", "query": "Нормализация"})
                if names == {"get_schedule"}:
                    return tool_message("get_schedule", {"day": "2026-12-03", "course_id": "shared"})
                return {"content": "Уточните число слайдов?"}

        payload = {"question": "Сделай слайды к этому занятию", "day": "2026-12-03", "subjectId": SUBJECT,
                   "scheduleLesson": {"id": "private-lesson", "day": DEMO_DAY}}
        result = ask(self.catalog, payload, SlideModel(), save_presentation=lambda *_: None)
        self.assertEqual([source["source_id"] for source in result["sources"]], ["private-source"])

    def test_slides_can_use_subject_materials_without_a_scheduled_lesson(self):
        (self.catalog.data_dir / "schedule.json").write_text("[]", encoding="utf-8")

        class SlideModel(ReadModel):
            def complete(self, messages, tools, **options):
                names = {tool["function"]["name"] for tool in tools}
                if names == {"search_course"}:
                    return tool_message("search_course", {"course_id": PRIVATE_COURSE, "query": "Нормализация"})
                if names == {"get_schedule"}:
                    return tool_message("get_schedule", {"day": DEMO_DAY})
                return {"content": "Уточните число слайдов?"}

        payload = {"question": "Сделай слайды по материалам предмета о нормализации", "subjectId": SUBJECT, "day": DEMO_DAY}
        result = ask(self.catalog, payload, SlideModel(), save_presentation=lambda *_: None)
        self.assertEqual([source["source_id"] for source in result["sources"]], ["private-source"])
