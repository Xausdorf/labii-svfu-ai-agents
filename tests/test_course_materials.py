from base64 import b64encode
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

from teaching_assistant.account_http import COOKIE
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, ModelDirectory
from web_fixture import WebWorkflowTestCase


class CourseMaterialsTests(WebWorkflowTestCase):
    def profile(self, registered=True):
        _, snapshot, headers = self.call("/api/account")
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": snapshot["profile"]["id"]}
        if registered:
            status, state, headers = self.call("/api/account/register",
                                               {"login": "test-" + uuid4().hex, "password": "test fixture password",
                                                "displayName": "Преподаватель"}, session)
            self.assertEqual(status, 200, state)
            session["Cookie"] = headers["Set-Cookie"].split(";")[0]
            with connect(self.dsn) as db:
                db.execute("INSERT INTO catalog_course_access(course_id,profile_id) VALUES ('db',%s),('analytics',%s)",
                           (session["X-Account-Id"], session["X-Account-Id"]))
        return session

    def request(self, session, action, payload, expected=200):
        status, result, _ = self.call("/api/course-materials/" + action, payload, session)
        self.assertEqual(status, expected, result)
        return result

    def upload(self, session, course="db", filename="Лекция.md", content="Разбор квазипорядка"):
        return self.request(session, "upload", {
            "courseId": course, "filename": filename, "content": b64encode(content.encode()).decode(),
        })["material"]

    def test_upload_and_preview_are_private_even_with_a_shared_course(self):
        teacher, colleague = self.profile(), self.profile()
        initial = self.request(teacher, "list", {})
        self.assertEqual({course["id"] for course in initial["courses"]}, {"db", "analytics"})
        material = self.upload(teacher)
        self.assertEqual(self.upload(teacher)["id"], material["id"])
        detail = self.request(teacher, "detail", {"id": material["id"]})["material"]
        self.assertEqual(detail["text"], "Разбор квазипорядка")

        own = self.request(teacher, "list", {})["materials"]
        other = self.request(colleague, "list", {})["materials"]
        self.assertIn(material["id"], {row["id"] for row in own if row["courseId"] == "db"})
        self.assertNotIn(material["id"], {row["id"] for row in other})
        self.assertIn("db/practicum#practice-4", {row["id"] for row in other})
        self.request(colleague, "detail", {"id": material["id"]}, 404)

        def search(session, course):
            cookie = session["Cookie"].removeprefix(COOKIE + "=")
            return PostgresCatalog(self.dsn, cookie).search_course(course_id=course, query="квазипорядка")

        source, = search(teacher, "db")
        token = teacher["Cookie"].removeprefix(COOKIE + "=")
        self.assertEqual(PostgresCatalog(self.dsn, token).get_source(source["source_id"])["text"], "Разбор квазипорядка")
        self.assertEqual(search(teacher, "analytics"), [])
        self.assertEqual(search(colleague, "db"), [])
        self.assertIsNone(PostgresCatalog(self.dsn, colleague["Cookie"].removeprefix(COOKIE + "=")).get_source(source["source_id"]))
        status, saved, _ = self.call("/api/homework/save", {
            "id": str(uuid4()), "version": 0, "title": "Упражнение", "body": "Разобрать пример",
            "courseId": "db", "group": "ИС-21", "sourceIds": [source["source_id"]],
        }, teacher)
        self.assertEqual(status, 200, saved)

    def test_personal_subject_keeps_its_material_after_rename(self):
        teacher = self.profile()
        subject = str(uuid4())
        self.assertEqual(self.call("/api/subjects/create", {"id": subject, "name": "Алгебра"}, teacher)[0], 200)
        course = "subject:" + subject
        material = self.upload(teacher, course=course)
        self.assertEqual(self.call("/api/subjects/rename", {"id": subject, "name": "Линейная алгебра", "expectedName": "Алгебра"}, teacher)[0], 200)
        result = self.request(teacher, "list", {})
        self.assertIn({"id": course, "name": "Линейная алгебра"}, result["courses"])
        self.assertEqual(self.request(teacher, "detail", {"id": material["id"]})["material"]["courseId"], course)
        self.request(self.profile(), "upload", {"courseId": course, "filename": "Лекция.md", "content": "YQ=="}, 404)

    def test_assignment_question_finds_join_in_personal_calendar_course(self):
        teacher = self.profile()
        lesson = {"id": "personal:" + str(uuid4()), "revision": 0, "course": "ИИ агенты",
                  "group": "ИС-21", "topic": "Практика № 4. SQL JOIN",
                  "start": "2026-12-11T14:00:00+09:00", "end": "2026-12-11T15:00:00+09:00"}
        self.assertEqual(self.call("/api/calendar/save", lesson, teacher)[0], 200)
        course = "personal:ИИ агенты"
        material = self.upload(teacher, course=course, filename="demo-sql-join.md",
                               content="# SQL JOIN — практикум\n\nСдайте оба запроса в одном файле .sql.")
        self.upload(teacher, course=course, filename="practice.md", content="Практика по агрегатным функциям.")

        status, result, _ = self.call("/api/ask", {
            "model": "demo", "question": "Что сдавать по JOIN?", "day": "2026-12-11",
        }, teacher)
        self.assertEqual(status, 200, result)
        self.assertIn("в одном файле .sql", result["answer"])
        self.assertEqual([source["source_id"] for source in result["sources"]], [material["id"] + "#1"])

        calls = [
            {"name": "get_schedule", "arguments": '{"day":"2026-12-11","group":"ИС-21"}'},
            {"name": "search_course", "arguments": '{"course_id":"personal:ИИ агенты","query":"Практика № 4. SQL JOIN"}'},
        ]

        def complete(messages, tools):
            if calls:
                call = calls.pop(0)
                return {"tool_calls": [{"id": call["name"], "type": "function", "function": call}]}
            evidence = next(message["content"] for message in reversed(messages) if message["role"] == "tool")
            self.assertIn("в одном файле .sql", evidence)
            return {"content": "Сдайте оба запроса в одном файле .sql."}

        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), \
                patch.object(LocalModel, "complete", side_effect=complete):
            status, result, _ = self.call("/api/ask", {
                "model": "fixture", "question": "Что сдавать по JOIN?", "day": "2026-12-11",
            }, teacher)
        self.assertEqual(status, 200, result)
        self.assertIn("в одном файле .sql", result["answer"])
        self.assertEqual([source["source_id"] for source in result["sources"]], [material["id"] + "#1"])

    def test_calendar_course_material_remains_after_last_lesson_is_deleted(self):
        teacher = self.profile()
        lesson = {"id": "personal:" + str(uuid4()), "revision": 0, "course": "Алгоритмы",
                  "start": "2026-12-09T14:00:00+09:00", "end": "2026-12-09T15:00:00+09:00"}
        status, saved, _ = self.call("/api/calendar/save", lesson, teacher)
        self.assertEqual(status, 200, saved)
        course = "personal:Алгоритмы"
        material = self.upload(teacher, course=course)
        self.assertEqual(self.call("/api/calendar/delete", saved, teacher)[0], 200)
        result = self.request(teacher, "list", {})
        self.assertIn({"id": course, "name": "Алгоритмы"}, result["courses"])
        self.assertEqual(self.request(teacher, "detail", {"id": material["id"]})["material"]["courseId"], course)

    def test_subject_chat_can_search_materials_without_a_calendar_lesson(self):
        teacher = self.profile()
        subject = str(uuid4())
        self.assertEqual(self.call("/api/subjects/create", {"id": subject, "name": "Алгебра"}, teacher)[0], 200)
        course = "subject:" + subject
        self.upload(teacher, course=course)

        def complete(messages, tools):
            if messages[-1]["role"] == "tool":
                self.assertIn("квазипорядка", messages[-1]["content"])
                return {"content": "В «Лекция.md» есть разбор квазипорядка."}
            self.assertIn(course, messages[0]["content"])
            return {"tool_calls": [{"id": "materials", "type": "function", "function": {
                "name": "search_course", "arguments": '{"course_id":"' + course + '","query":"квазипорядка"}',
            }}]}

        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), \
                patch.object(LocalModel, "complete", side_effect=complete):
            status, result, _ = self.call("/api/ask", {
                "model": "fixture", "subjectId": subject, "question": "Что в материалах предмета про разбор квазипорядка?",
            }, teacher)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["sources"][0]["course_id"], course)

    def test_readable_file_and_signed_in_profile_are_required(self):
        teacher, guest = self.profile(), self.profile(registered=False)
        self.request(guest, "list", {}, 401)
        self.request(teacher, "upload", {"courseId": "db", "filename": "notes.txt", "content": "???"}, 400)
        self.request(teacher, "upload", {"courseId": "db", "filename": "notes.pdf", "content": "YQ=="}, 400)
        self.request(teacher, "upload", {"courseId": "db", "filename": "image.png", "content": "YQ=="}, 415)
        self.assertEqual(len(self.request(teacher, "list", {})["materials"]), 2)

    def test_markdown_edits_in_place_and_preserves_cited_revisions(self):
        teacher, colleague = self.profile(), self.profile()
        original = self.upload(teacher, content="# Первый раздел\n\nРазбор квазипорядка")
        token = teacher["Cookie"].removeprefix(COOKIE + "=")
        catalog = PostgresCatalog(self.dsn, token)
        old_source, = catalog.search_course(course_id="db", query="квазипорядка")
        edit = {"id": original["id"], "version": 1, "text": "# Новый раздел\n\nРазбор изоморфизма"}
        updated = self.request(teacher, "edit", edit)["material"]
        self.assertEqual((updated["id"], updated["version"], updated["text"]), (original["id"], 2, edit["text"]))
        self.assertEqual(self.request(teacher, "detail", {"id": original["id"]})["material"], updated)
        self.assertEqual(self.request(teacher, "edit", edit)["material"], updated)
        self.assertEqual(self.upload(teacher, content=original["text"]), updated)
        self.assertEqual(catalog.search_course(course_id="db", query="квазипорядка"), [])
        self.assertEqual(catalog.get_source(old_source["source_id"])["text"], original["text"])
        new_source, = catalog.search_course(course_id="db", query="изоморфизма")
        self.assertNotEqual(new_source["source_id"], old_source["source_id"])
        self.assertTrue(catalog.has_visible_sources([old_source["source_id"], new_source["source_id"]]))

        stale = self.request(teacher, "edit", {**edit, "text": "Перезапись"}, 409)
        self.assertEqual(stale["code"], "material_conflict")
        self.request(colleague, "edit", {**edit, "version": 2}, 404)
        self.request(teacher, "edit", {"id": "db/practicum#practice-4", "version": 1, "text": "Подмена"}, 404)
        plain = self.upload(teacher, filename="Лекция.txt")
        self.request(teacher, "edit", {"id": plain["id"], "version": 1, "text": "Новая версия"}, 415)

    def test_pdf_with_text_is_available_for_viewing(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(300, 240)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 14 Tf 20 180 Td (SQL JOIN checklist) Tj ET")
        page.replace_contents(stream)
        output = BytesIO()
        writer.write(output)
        teacher = self.profile()
        material = self.request(teacher, "upload", {
            "courseId": "db", "filename": "guide.pdf", "content": b64encode(output.getvalue()).decode(),
        })["material"]
        detail = self.request(teacher, "detail", {"id": material["id"]})["material"]
        self.assertEqual(detail["text"].strip(), "SQL JOIN checklist")
