from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from json import dumps, loads
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from teaching_assistant.contest_model import AccountModels, DEFAULT_CHAT_MODEL
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, ModelDirectory
from web_fixture import WebWorkflowTestCase


class HomeworkWorkflow(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.profile()
        self.other = self.profile()

    def profile(self, *, registered=True):
        _, state, headers = self.call("/api/account")
        owner = state["profile"]["id"]
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": owner}
        if registered:
            status, state, headers = self.call("/api/account/register",
                                               {"login": "test-" + uuid4().hex, "password": "test fixture password",
                                                "displayName": "Преподаватель"}, session)
            self.assertEqual(status, 200, state)
            session["Cookie"] = headers["Set-Cookie"].split(";")[0]
            with connect(self.dsn) as db:
                db.execute("INSERT INTO catalog_course_access(course_id, profile_id) VALUES ('db', %s), ('analytics', %s)",
                           (owner, owner))
        return session

    def post(self, action, data, status=200, session=None):
        code, result, _ = self.call("/api/" + action, data, session or self.owner)
        self.assertEqual(code, status, result)
        return result

    def draft(self, **fields):
        return self.post("homework/save", {
            "id": str(uuid4()), "version": 0, "title": "JOIN", "courseId": "db", "group": "ИС-21",
            "body": "Два запроса", "format": ".sql", "criteria": [{"title": "Запросы", "max": 6}],
            **fields,
        })["assignment"]

    def test_scoped_preview_cancel_revise_and_replay(self):
        draft = self.draft()
        self.assertEqual(self.post("homework/list", {}, session=self.other)["assignments"], [])
        self.post("homework/detail", {"id": draft["id"]}, 404, self.other)
        self.post("homework/preview", {"id": draft["id"], "version": draft["version"]}, 422)
        revised = self.post("homework/save", {**draft, "dueAt": "2026-12-06T09:00:00Z"})["assignment"]
        ref = {"id": revised["id"], "version": revised["version"]}
        first = self.post("homework/preview", ref)
        self.assertEqual(first["assignment"]["dueAt"], "2026-12-06T18:00:00+09:00")
        self.post("homework/cancel", {**ref, "token": first["token"]})
        self.post("homework/confirm", {**ref, "token": first["token"]}, 409)
        fresh = self.post("homework/preview", ref)
        edited = self.post("homework/save", {**revised, "body": "Актуальное условие"})["assignment"]
        self.post("homework/confirm", {**ref, "token": fresh["token"]}, 409)
        self.post("homework/save", {**revised, "body": "Старая версия"}, 409)
        ref["version"] = edited["version"]
        current = self.post("homework/preview", ref)
        payload = {**ref, "token": current["token"]}
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: self.post("homework/confirm", payload), range(2)))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0]["assignment"]["publicationId"], draft["id"])
        self.assertEqual(outcomes[0]["assignment"]["body"], "Актуальное условие")
        self.post("homework/save", edited, 409)

    def test_chat_publishes_existing_homework_with_explicit_deadline(self):
        draft = self.draft()
        chat = {"model": "demo", "day": "2026-12-02", "homeworkId": draft["id"]}
        mismatch = self.post("ask", {**chat, "question": "Опубликуй для ПИ-22, срок сдачи 6 декабря 2026 в 18:00"})
        self.assertIn("ИС-21", mismatch["answer"])
        self.assertNotIn("publicationId", mismatch)
        self.assertIsNone(self.post("homework/detail", {"id": draft["id"]})["assignment"]["dueAt"])

        request = {**chat, "question": "Опубликуй это задание для ИС-21, дата сдачи 6 декабря 2026, 18:00"}
        self.post("ask", request, 404, self.other)
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.post("ask", request), range(2)))
        for response in responses:
            self.assertEqual(response["publicationId"], draft["id"])
            self.assertNotIn("homeworkPreviewVersion", response)
            self.assertIn("06.12.2026 в 18:00", response["answer"])
        assignment = self.post("homework/detail", {"id": draft["id"]})["assignment"]
        self.assertEqual(assignment["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertEqual(assignment["publicationId"], draft["id"])
        self.assertEqual(assignment["version"], draft["version"] + 1)

    def test_chat_uses_next_lesson_of_the_same_course_and_group(self):
        self.server.RequestHandlerClass.clock_mode = "demo"
        result = self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21",
                                   "model": "demo", "day": "2026-12-02"})
        self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Другая дисциплина", "group": "ИС-21", "start": "2026-12-03T11:00:00+09:00",
            "end": "2026-12-03T12:30:00+09:00"})
        self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ПИ-22", "start": "2026-12-03T13:00:00+09:00",
            "end": "2026-12-03T14:30:00+09:00"})
        self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ис-21", "start": "2026-12-03T15:00:00+09:00",
            "end": "2026-12-03T16:30:00+09:00"})
        chat = {"model": "demo", "homeworkId": result["homeworkId"],
                "question": "Опубликуй это задание для ИС-21"}
        published = self.post("ask", chat)
        self.assertEqual(published["publicationId"], result["homeworkId"])
        self.assertIn("03.12.2026 в 15:00", published["answer"])
        saved = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(saved["dueAt"], "2026-12-03T15:00:00+09:00")

    def test_chat_preserves_saved_due_and_asks_if_there_is_no_next_lesson(self):
        self.server.RequestHandlerClass.clock_mode = "demo"
        chat = {"model": "demo", "question": "Опубликуй это задание для ПИ-22"}
        with connect(self.dsn) as db:
            lesson = db.execute("SELECT id FROM catalog_lessons WHERE course_id='analytics'").fetchone()["id"]
        draft = self.draft(courseId="analytics", group="ПИ-22", lessonId=f"catalog:{lesson}")
        pending = self.post("ask", {**chat, "homeworkId": draft["id"]})
        self.assertIn("нет следующего занятия", pending["answer"])
        self.assertNotIn("publicationId", pending)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)
        due = "2026-12-08T15:00:00+09:00"
        self.post("homework/save", {**draft, "dueAt": due})
        result = self.post("ask", {**chat, "homeworkId": draft["id"]})
        self.assertEqual(result["publicationId"], draft["id"])
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"]["dueAt"], due)

    def test_chat_leaves_incomplete_draft_unchanged(self):
        draft = self.draft(criteria=[])
        result = self.post("ask", {"question": "Опубликуй это задание до 6 декабря 2026 в 18:00",
                                   "model": "demo", "homeworkId": draft["id"]})
        self.assertIn("Критерии", result["answer"])
        self.assertNotIn("publicationId", result)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_chat_can_prepare_and_publish_in_one_request(self):
        result = self.post("ask", {
            "question": "Подготовь практику по JOIN для ИС-21 до 6 декабря 2026 в 18:00 и опубликуй задание",
            "model": "demo", "day": "2026-12-02", "homeworkRequestId": str(uuid4()),
        })
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(result["publicationId"], draft["id"])
        self.assertEqual(draft["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertEqual(draft["publicationId"], draft["id"])

    def test_chat_requires_an_immediate_command_for_the_referenced_draft(self):
        draft = self.draft(title="Агрегация", dueAt="2026-12-08T15:00:00+09:00")
        for question in (
            "«Опубликуй это задание до 6 декабря 2026 в 18:00» — так правильно написать?",
            "Опубликуй это задание только после моего подтверждения",
            "Опубликуй задание по JOIN",
        ):
            with self.subTest(question=question):
                result = self.post("ask", {"question": question, "model": "demo", "homeworkId": draft["id"]})
                self.assertNotIn("publicationId", result)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_chat_keeps_publication_words_in_assignment_text_as_data(self):
        for instructions in (" с текстом «Сравни результаты и опубликуй задание»",
                             ". Студенту скажи: сравни результаты и опубликуй отчёт"):
            result = self.post("ask", {
                "question": "Подготовь практику по JOIN для ИС-21" + instructions,
                "model": "demo", "day": "2026-12-02",
            })
            draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
            self.assertIsNone(draft["publicationId"])

    def test_chat_does_not_publish_an_edit_made_during_generation(self):
        identifier = str(uuid4())
        original_action = self.server.RequestHandlerClass.homework_action

        def action(handler, name, data):
            if name == "publish_chat":
                draft = self.post("homework/detail", {"id": identifier})["assignment"]
                self.post("homework/save", {**draft, "body": "Изменённое условие"})
            return original_action(handler, name, data)

        with patch.object(self.server.RequestHandlerClass, "homework_action", action):
            self.post("ask", {
                "question": "Подготовь задание по JOIN для ИС-21 до 6 декабря 2026 в 18:00 и опубликуй",
                "model": "demo", "day": "2026-12-02", "homeworkRequestId": identifier,
            }, 409)
        draft = self.post("homework/detail", {"id": identifier})["assignment"]
        self.assertEqual(draft["body"], "Изменённое условие")
        self.assertIsNone(draft["publicationId"])

    def test_delete_is_versioned_and_invalidates_submission_links(self):
        draft = self.draft(dueAt=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat())
        ref = {"id": draft["id"], "version": draft["version"]}
        self.post("homework/delete", {**ref, "published": False}, 404, self.other)
        self.post("homework/delete", {**ref, "published": False, "version": 0}, 409)
        token = self.post("homework/preview", ref)["token"]
        self.post("homework/confirm", {**ref, "token": token})
        self.post("homework/delete", {**ref, "published": False}, 409)
        ref["published"] = True
        link = self.post("homework/create-link", {"id": draft["id"], "label": "Студент"})
        student = {"token": link["token"]}
        self.post("submit/view", student)
        self.post("homework/delete", ref)
        self.post("homework/delete", ref, 404)
        self.assertEqual(self.post("homework/list", {})["assignments"], [])
        self.post("homework/detail", {"id": draft["id"]}, 404)
        self.post("homework/confirm", {**ref, "token": token}, 404)
        self.post("submit/view", student, 404)
        self.post("submit/work", {**student, "text": "SELECT 1"}, 404)

    def test_delete_still_works_after_removing_the_last_lesson(self):
        lesson = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Физкультура", "group": "ИС-21", "start": "2026-12-10T09:00:00+09:00",
            "end": "2026-12-10T10:30:00+09:00"})
        draft = self.draft(courseId="personal:Физкультура")
        self.post("calendar/delete", lesson)
        self.assertIn(draft["id"], {row["id"] for row in self.post("homework/list", {})["assignments"]})
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"]["course"], "Физкультура")
        ref = {"id": draft["id"], "version": draft["version"]}
        self.post("homework/preview", ref, 404)
        self.post("homework/delete", {**ref, "published": False})
        self.post("homework/detail", {"id": draft["id"]}, 404)

    def test_chat_draft_and_review(self):
        chat = {"question": "Подготовь практику по JOIN для ИС-21", "model": "demo", "day": "2026-12-02",
                "homeworkRequestId": str(uuid4())}
        result = self.post("ask", chat)
        self.assertEqual(result["homeworkId"], self.post("ask", chat)["homeworkId"])
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertIn("90 минут", result["answer"])
        self.assertEqual([criterion["max"] for criterion in draft["criteria"]], [6, 4])
        self.assertEqual(draft["sourceIds"], ["db/practicum#practice-4"])
        source = "SELECT * FROM a INNER JOIN b ON a.id=b.id;"
        review = self.post("homework/analyze", {"id": draft["id"], "version": draft["version"],
                                               "model": "demo", "text": source, "filename": "test.sql"})["review"]
        self.assertEqual(review["items"][0]["lines"], [1])
        self.assertIn("LEFT JOIN", review["items"][0]["comment"])
        self.assertIsNone(review["items"][0]["score"])
        review["items"][0]["score"] = 3
        saved = self.post("homework/save-review", {**review, "summary": "Добавьте второй запрос."})["review"]
        self.assertEqual(saved["items"][0]["score"], 3)
        self.assertEqual(saved["assignmentVersion"], 1)
        self.assertEqual([item["id"] for item in self.post("homework/detail", {"id": draft["id"]})["reviews"]],
                         [saved["id"]])
        self.assertEqual(self.post("homework/get-review", {"assignmentId": draft["id"], "id": saved["id"]})["review"],
                         saved)

    def test_chat_finds_group_lesson_outside_selected_day(self):
        result = self.post("ask", {"question": "Подготовь практику по JOIN для ПИ-22",
                                   "model": "demo", "day": "2026-12-03"})
        self.assertIn("homeworkId", result, result)
        self.assertIn("02.12.2026", result["answer"])
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual((draft["courseId"], draft["group"]), ("analytics", "ПИ-22"))
        self.assertEqual(draft["sourceIds"], ["analytics/guide#topic-4"])
        self.assertIsNone(draft["dueAt"])
        self.assertIsNone(draft["publicationId"])

    def test_chat_offers_dated_options_and_keeps_chosen_lesson(self):
        future = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ИС-21", "topic": "SQL JOIN",
            "start": "2026-12-07T10:00:00+09:00", "end": "2026-12-07T11:05:00+09:00"})
        prompt = {"question": "Подготовь практику по JOIN для ИС-21 до 8 декабря в 18:00",
                  "model": "demo", "day": "2026-12-04"}
        options = self.post("ask", prompt)
        self.assertNotIn("homeworkId", options)
        self.assertEqual(len(options["homeworkOptions"]), 2, options)
        old, new = options["homeworkOptions"]
        self.assertIn("02.12.2026", old["label"])
        self.assertIn("07.12.2026", new["label"])
        self.assertEqual(new["lesson"], future["id"])
        result = self.post("ask", {**prompt, "homeworkLesson": new["lesson"]})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["lessonId"], future["id"])
        self.assertEqual(draft["dueAt"], "2026-12-08T18:00:00+09:00")
        self.assertIn("65 минут", result["answer"])

    def test_chat_respects_explicit_lesson_date_and_group(self):
        prompt = {"model": "demo", "day": "2026-12-03"}
        dated = self.post("ask", {**prompt, "question": "Подготовь практику по JOIN для ИС-21 на 2 декабря"})
        self.assertIn("homeworkId", dated, dated)
        for question in (
            "Подготовь практику по JOIN для ИС-21 на завтра",
            "Подготовь практику по JOIN для ПИ-22 в пятницу",
            "Подготовь практику по JOIN для ИС-21 на следующей неделе",
            "Подготовь практику по JOIN для ИС-21 и ПИ-22",
            "Подготовь практику по JOIN для ИС-22",
        ):
            with self.subTest(question=question):
                result = self.post("ask", {**prompt, "question": question})
                self.assertNotIn("homeworkId", result)
                self.assertEqual(result["homeworkOptions"], [])

    def test_chat_prefers_requested_topic_to_an_unrelated_lesson_today(self):
        lesson = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ИС-21", "topic": "Нормализация",
            "start": "2026-12-07T10:00:00+09:00", "end": "2026-12-07T11:05:00+09:00"})
        condition = {"title": "Нормализация", "body": "Разложите таблицу на две и укажите ключи.",
                     "format": "", "criteria": []}
        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), patch.object(
            LocalModel, "complete", return_value={"content": dumps(condition)},
        ):
            result = self.post("ask", {"question": "Подготовь практику по нормализации для ИС-21",
                                       "model": "fixture", "day": "2026-12-04"})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["lessonId"], lesson["id"])
        self.assertIn("65 минут", result["answer"])

    def test_chat_searches_only_the_named_course_on_other_dates(self):
        result = self.post("ask", {"question": "Подготовь практику по JOIN по курсу «Анализ данных»",
                                   "model": "demo", "day": "2026-12-03"})
        self.assertIn("homeworkId", result, result)
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual((draft["courseId"], draft["group"]), ("analytics", "ПИ-22"))

    def test_join_without_materials_replaces_a_model_planning_note_with_an_exercise(self):
        lesson = {"id": "personal:" + str(uuid4()), "revision": 0, "course": "Учебный курс", "group": "ИС-21",
                  "topic": "JOIN", "room": "404", "start": "2026-12-03T23:51:00+09:00",
                  "end": "2026-12-04T01:21:00+09:00"}
        self.post("calendar/save", lesson)
        planned = {"title": "Практика по JOIN", "body": "Подготовить черновик практического задания по теме JOIN. "
                    "Конкретные материалы будут добавлены после согласования источников.",
                    "format": "", "criteria": []}
        models = ModelDirectory(default_id="fixture", discover=False)
        prompt = {"question": "Подготовь практику\nпо JOIN для ИС-21", "day": "2026-12-03"}
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(
            LocalModel, "complete", return_value={"content": dumps(planned)},
        ) as generation:
            result = self.post("ask", {**prompt, "model": "fixture"})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertIn("INNER JOIN", draft["body"])
        self.assertIn("LEFT JOIN", draft["body"])
        self.assertIn("customers", draft["body"])
        self.assertIn("orders", draft["body"])
        self.assertNotIn("черновик", draft["body"])
        self.assertIn("учебный пример", result["answer"])
        self.assertEqual(draft["lessonId"], lesson["id"])
        self.assertEqual(draft["sourceIds"], [])
        self.assertEqual(draft["criteria"], [])
        self.assertNotIn("room", loads(generation.call_args.args[0][-1]["content"]).get("lesson", {}))
        demo = self.post("ask", {**prompt, "model": "demo"})
        demo_draft = self.post("homework/detail", {"id": demo["homeworkId"]})["assignment"]
        self.assertEqual(demo_draft["body"], draft["body"])

    def test_student_facing_model_condition_is_kept(self):
        condition = "Напишите INNER JOIN и LEFT JOIN для таблиц из практикума и сравните результаты."
        ready = {"title": "Практика SQL", "body": condition, "format": "Один файл .sql",
                 "criteria": [{"title": "Корректность запросов", "max": 6}, {"title": "Сравнение результатов", "max": 4}]}
        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), patch.object(
            LocalModel, "complete", return_value={"content": dumps(ready)},
        ):
            result = self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21", "day": "2026-12-02",
                                       "model": "fixture"})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["body"], condition)
        self.assertEqual(draft["criteria"], ready["criteria"])
        self.assertEqual(draft["sourceIds"], ["db/practicum#practice-4"])

    def test_wrong_recipient_and_conflicting_sources(self):
        self.post("homework/save", {"id": str(uuid4()), "version": 0, "title": "JOIN", "courseId": "db",
                                    "group": "ПИ-22", "body": "Текст", "format": ".sql", "criteria": []}, 404)
        choice = self.post("ask", {"question": "Подготовь задание по JOIN", "model": "demo", "day": "2026-12-02"})
        self.assertEqual(choice["choices"], ["ИС-21", "ПИ-22"])
        self.assertNotIn("homeworkId", choice)

    def test_guest_and_conflict_with_methodical_source(self):
        self.post("homework/list", {}, 401, self.profile(registered=False))
        with connect(self.dsn) as db:
            document = db.execute("SELECT id FROM catalog_documents WHERE course_id='db'").fetchone()["id"]
            db.execute("INSERT INTO catalog_sections(source_id, document_id, heading, content) VALUES (%s,%s,%s,%s)",
                       ("db/practicum#pdf", document, "Версия PDF", "SQL JOIN. Сдайте работу в формате PDF."))
        prompt = {"question": "Подготовь практику по JOIN для ИС-21 на 02.12.2026 в 09:00",
                  "model": "demo", "day": "2026-12-02"}
        pending = self.post("ask", prompt)
        self.assertNotIn("homeworkId", pending)
        self.assertEqual(len(pending["sources"]), 2)
        saved = self.post("ask", {**prompt, "homeworkSource": "db/practicum#practice-4"})
        draft = self.post("homework/detail", {"id": saved["homeworkId"]})["assignment"]
        self.assertIsNone(draft["dueAt"])
        change = self.post("ask", {
            "question": "Назначь срок сдачи 06.12.2026 в 18:00 и опубликуй задание",
            "model": "demo", "homeworkId": draft["id"],
        })
        self.assertEqual(change["homeworkId"], draft["id"])
        self.assertEqual(change["publicationId"], draft["id"])
        draft = self.post("homework/detail", {"id": draft["id"]})["assignment"]
        self.assertEqual(draft["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertEqual(draft["publicationId"], draft["id"])

    def test_hosted_reviews_do_not_forward_submission_to_contest_model(self):
        draft = self.draft()
        models = AccountModels()
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(models, "select") as select:
            self.post("homework/analyze", {"id": draft["id"], "version": draft["version"],
                                          "text": "SELECT 1;", "model": DEFAULT_CHAT_MODEL}, 422)
            self.post("homework/analyze", {"id": draft["id"], "version": draft["version"],
                                          "text": "SELECT 1;", "model": "demo"})
            select.assert_not_called()

    def published(self, **fields):
        due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        draft = self.draft(dueAt=due, **fields)
        ref = {"id": draft["id"], "version": draft["version"]}
        token = self.post("homework/preview", ref)["token"]
        return self.post("homework/confirm", {**ref, "token": token})["assignment"]

    def test_student_link_is_scoped_single_use_and_visible_only_to_owner(self):
        draft = self.draft()
        self.post("homework/create-link", {"id": draft["id"], "label": "ИС-21-01"}, 409)
        assignment = self.published()
        other_assignment = self.published()
        data = {"id": assignment["id"], "label": "ИС-21-01"}
        self.post("homework/create-link", data, 404, self.other)
        created = self.post("homework/create-link", data)
        token = created["token"]
        code, result, headers = self.call("/api/submit/view", {"token": token}, self.other)
        self.assertEqual(code, 200, result)
        self.assertEqual(set(result["assignment"]), {"title", "body", "format", "dueAt", "criteria"})
        self.assertEqual(result["status"], "ready")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn(data["label"], str(result))
        record = {"token": token, "text": "SELECT 1;", "filename": "example.sql"}
        code, _, _ = self.call("/api/submit/work", record, {"Origin": "https://example.invalid"})
        self.assertEqual(code, 403)
        self.assertEqual(self.call("/api/submit/work", {**record, "filename": "example.html"})[0], 400)
        self.assertEqual(self.call("/api/submit/work", {**record, "id": other_assignment["id"]})[0], 400)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.call("/api/submit/work", record)[:2], range(2)))
        self.assertEqual(results, [(200, {"status": "submitted"})] * 2)
        self.assertEqual(self.call("/api/submit/work", {**record, "text": "SELECT 2;"})[0], 409)
        self.assertEqual(self.call("/api/submit/view", {"token": token})[1], {"status": "submitted"})
        links = self.post("homework/links", {"id": assignment["id"]})["links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["status"], "submitted")
        self.assertNotIn("token", links[0])
        self.assertNotIn("text", links[0])
        ref = {"id": assignment["id"], "linkId": links[0]["id"]}
        self.post("homework/submission", ref, 404, self.other)
        self.post("homework/submission", {**ref, "id": other_assignment["id"]}, 404)
        self.assertEqual(self.post("homework/submission", ref)["submission"]["text"], "SELECT 1;")

    def test_revoked_and_expired_links_have_no_public_payload(self):
        assignment = self.published()
        ref = {"id": assignment["id"], "label": "ИС-21-02"}
        issued = self.post("homework/create-link", ref)
        self.post("homework/revoke-link", {"id": assignment["id"], "linkId": issued["link"]["id"]})
        expired = self.post("homework/create-link", ref)
        with connect(self.dsn) as db:
            db.execute("UPDATE homework_submission_links SET expires_at = now() - interval '1 minute' WHERE id=%s",
                       (expired["link"]["id"],))
        failure = self.call("/api/submit/view", {"token": "invalid"})[:2]
        self.assertEqual(failure[0], 404)
        for token in (issued["token"], expired["token"]):
            self.assertEqual(self.call("/api/submit/view", {"token": token})[:2], failure)
            self.assertEqual(self.call("/api/submit/work", {"token": token, "text": "SELECT 1;"})[:2], failure)
        third = self.post("homework/create-link", {**ref, "label": "ИС-21-03"})
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s AND course_id='db'",
                       (self.owner["X-Account-Id"],))
        self.assertEqual(self.call("/api/submit/view", {"token": third["token"]})[:2], failure)

    def test_student_page_has_own_entry_point_and_strict_response_headers(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "submit"
            path.mkdir()
            (path / "index.html").write_text("<!doctype html><title>Студенческая форма</title>", encoding="utf-8")
            with patch("teaching_assistant.web.STATIC", Path(directory)):
                connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
                try:
                    connection.request("GET", "/submit/")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
                    self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
                    self.assertIsNone(response.getheader("Set-Cookie"))
                    self.assertIn("Студенческая форма", response.read().decode("utf-8"))
                finally:
                    connection.close()
