import json
import re
import unittest
from base64 import b64encode
from http.client import HTTPConnection
from io import BytesIO
from secrets import token_urlsafe
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from read_model_fixture import ReadModel
from teaching_assistant.account_http import COOKIE
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.contest_model import AccountModels
from teaching_assistant.courses import submission_formats
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, ModelDirectory
from teaching_assistant.provision_demo import provision_demo
from web_fixture import WebWorkflowTestCase


class SubmissionFormatTests(unittest.TestCase):
    def test_explicit_format_notation_allows_prepositions_and_punctuation(self):
        cases = {
            "Сохраните результат практики по SQL JOIN в PDF.": {"pdf"},
            "Сдайте отчёт в PDF.": {"pdf"},
            "Экспортируйте результаты в CSV.": {"csv"},
            "Формат сдачи — PDF.": {"pdf"},
            "Формат сдачи: `CSV`.": {"csv"},
            "Сдайте работу в формате PDF.": {"pdf"},
            "Представьте результат в формате PDF.": {"pdf"},
            "Работа должна быть представлена в формате PDF.": {"pdf"},
            "Отчёт в формате PDF.": {"pdf"},
            "Сдайте отчёт report.pdf.": {"pdf"},
            "Приложите solution.sql.": {"sql"},
            "solution.sql": {"sql"},
            "Сдайте `.sql`.": {"sql"},
            "SQL JOIN. Разберитесь в SQL JOIN.": set(),
            "В курсе есть примеры в SQL.": set(),
        }
        for content, expected in cases.items():
            with self.subTest(content=content):
                self.assertEqual(submission_formats(content), expected)

    def test_reading_a_pdf_does_not_make_it_a_submission_format(self):
        self.assertEqual(submission_formats("Прочитайте условие в PDF."), set())
        self.assertEqual(submission_formats("Прочитайте условие в формате PDF."), set())
        self.assertEqual(submission_formats("Прочитайте условие в методичке handout.pdf."), set())
        self.assertEqual(submission_formats("Сдайте SQL-файл и прочитайте условие в PDF."), {"sql"})
        self.assertEqual(submission_formats("Сдайте SQL-файл и прочитайте условие в формате PDF."), {"sql"})
        self.assertEqual(submission_formats("Прочитайте .pdf и сдайте отчёт в формате CSV."), {"csv"})


class CourseMaterialsTests(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        models = ModelDirectory(default_id="read-fixture", discover=False)
        models.select = lambda _identifier: ReadModel()
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", models))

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

    def followup_model(self, decision):
        class FollowupModel(ReadModel):
            def complete(self, messages, tools, **kwargs):
                if kwargs.get("json_mode") and "previous" in json.loads(messages[-1]["content"]):
                    return {"content": json.dumps(decision, ensure_ascii=False)}
                return super().complete(messages, tools, **kwargs)

        self.enterContext(patch.object(self.server.RequestHandlerClass.models, "select", return_value=FollowupModel()))

    def test_requirements_clarify_the_course_off_day_and_link_to_the_selected_section(self):
        models = AccountModels("read-fixture", hosted_mode="local")
        models.local = ReadModel()
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", models))
        self.enterContext(patch("teaching_assistant.contest_model.HTTPSConnection", side_effect=AssertionError))
        password = token_urlsafe(24)
        provision_demo(self.dsn, password)
        status, account, headers = self.call("/api/account/login", {"login": "demo", "password": password}, self.profile(False))
        self.assertEqual(status, 200, account)
        teacher = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}
        first = {"question": "Что сдавать по JOIN?", "day": "2026-12-03", "model": "demo"}
        status, clarify, _ = self.call("/api/ask", first, teacher)
        self.assertEqual(status, 200, clarify)
        self.assertEqual({o["name"] for o in clarify["materialOptions"]}, {"Базы данных", "Анализ данных"})
        self.assertFalse(clarify["sources"])
        self.assertEqual([e["tool"] for e in clarify["trace"]], ["find_material_courses"])
        history = [{"role": "user", "content": first["question"]}, {"role": "assistant", "content": clarify["answer"]}]
        for choice, source, expected in (({"question": "По анализу данных, пожалуйста"}, "analytics/guide#topic-4", "CSV"),
                                          ({"question": "Выбираю «Анализ данных» для ПИ-22. Что сдавать по JOIN?"},
                                           "analytics/guide#topic-4", "Тема 4"),
                                          ({"materialCourse": "db"}, "db/practicum#practice-4", ".sql")):
            status, result, _ = self.call("/api/ask", {**first, **choice, "history": history}, teacher)
            self.assertEqual(status, 200, result)
            self.assertEqual([s["source_id"] for s in result["sources"]], [source])
            self.assertEqual([e["tool"] for e in result["trace"]], (["search_course"] if "materialCourse" in choice else ["find_material_courses", "search_course"]))
            self.assertIn(expected, result["answer"])
            link = re.search(r"\]\((/api/materials\?source=[^)]*)\)", result["answer"])
            self.assertIsNotNone(link, result)
            connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
            try:
                connection.request("GET", link[1], headers=teacher)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(expected, response.read().decode())
            finally:
                connection.close()

    def test_material_followup_uses_new_group_and_fresh_evidence_after_clarification(self):
        teacher = self.profile()
        history = [{"role": "user", "content": "Что сдавать по JOIN для ПИ-22?"},
                   {"role": "assistant", "content": "Для ПИ-22 сдайте CSV."}]
        previous = {"question": history[0]["content"], "topic": "JOIN", "course_id": "analytics"}
        decision = {"status": "continue", "question": "Что сдавать по JOIN для ИС-21?"}
        self.followup_model(decision)
        for question, inferred_course in (
            # One explicit group takes precedence over stale inference.
            ("Я перепутал группу: интересует ИС-21.", "analytics"),
            # When both are mentioned the first group must not override the model's resolution.
            ("Не ПИ-22, я перепутал: всё-таки ИС-21. Что сдавать им?", "db"),
        ):
            with self.subTest(question=question):
                decision["course_id"] = inferred_course
                status, reply, _ = self.call("/api/ask", {"question": question, "model": "demo",
                                             "history": history, "materialContext": previous}, teacher)
                self.assertEqual(status, 200, reply)
                self.assertEqual(reply["materialContext"]["course_id"], "db")
                self.assertEqual([s["source_id"] for s in reply["sources"]], ["db/practicum#practice-4"])

        decision["course_id"] = None
        status, reply, _ = self.call("/api/ask", {"question": "А если рассматривать ИС-21 и ПИ-22?",
                                     "model": "demo", "history": history,
                                     "materialContext": previous}, teacher)
        self.assertEqual(status, 200, reply)
        self.assertEqual({o["id"] for o in reply.get("materialOptions", [])}, {"db", "analytics"})

    def test_material_followup_in_subject_cannot_switch_to_an_unrelated_group_course(self):
        teacher = self.profile()
        subject = str(uuid4())
        self.assertEqual(self.call("/api/subjects/create", {"id": subject, "name": "Открытый предмет"}, teacher)[0], 200)
        self.upload(teacher, course="subject:" + subject, content="По теме JOIN сдайте отчёт в формате PDF.")
        self.followup_model({"status": "continue", "question": "Что сдавать по JOIN для ИС-21?", "course_id": "db"})
        status, reply, _ = self.call("/api/ask", {
            "question": "Я перепутал группу: интересует ИС-21.", "model": "demo", "subjectId": subject,
            "history": [{"role": "assistant", "content": "Для ПИ-22 сдайте CSV."}],
            "materialContext": {"question": "Что сдавать по JOIN для ПИ-22?", "topic": "JOIN", "course_id": "analytics"},
        }, teacher)
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply["sources"], [])
        self.assertIn("Уточните курс и группу", reply["answer"])

    def test_calendar_question_after_material_answer_uses_calendar(self):
        teacher = self.profile()
        self.followup_model({"status": "other"})
        status, reply, _ = self.call("/api/ask", {
            "model": "demo", "question": "Что у меня сегодня?", "day": "2026-12-02",
            "history": [{"role": "assistant", "content": "Сдайте CSV."}],
            "materialContext": {"topic": "JOIN", "question": "Что сдавать по JOIN?", "course_id": "analytics"},
        }, teacher)
        self.assertEqual(status, 200, reply)
        self.assertIn("get_schedule", [e["tool"] for e in reply["trace"]])
        self.assertNotIn("materialContext", reply)

    def test_group_with_multiple_courses_requires_explicit_course_choice(self):
        teacher = self.profile()
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_groups VALUES ('analytics', 'ИС-21')")
        self.followup_model({"status": "continue", "question": "Что сдать по JOIN?", "course_id": "analytics"})
        context = {"topic": "JOIN", "question": "Что сдать по JOIN?", "course_id": None}
        for question, selected in (("Имею в виду ИС-21.", None),
                                   ("Мне нужен предмет «Анализ данных» для ИС-21.", "analytics")):
            with self.subTest(question=question):
                status, reply, _ = self.call("/api/ask", {"question": question, "model": "demo",
                                             "history": [{"role": "assistant", "content": "Какой курс?"}],
                                             "materialContext": context}, teacher)
                self.assertEqual(status, 200, reply)
                if selected:
                    self.assertEqual([s["source_id"] for s in reply["sources"]], ["analytics/guide#topic-4"])
                else:
                    self.assertEqual({o["id"] for o in reply["materialOptions"]}, {"db", "analytics"})

    def test_source_followups_recheck_selected_section_and_clear_it_when_scope_changes(self):
        teacher = self.profile()
        alternative = self.upload(teacher, course="db", filename="Вариант.md", content="По JOIN сдайте один PDF-файл (.pdf).")
        source = "db/practicum#practice-4"
        status, selected, _ = self.call("/api/ask", {"question": "Что сдавать по JOIN?", "model": "demo",
                                        "materialCourse": "db", "materialSource": source}, teacher)
        self.assertEqual(status, 200, selected)
        context = selected["materialContext"]
        self.assertEqual(context["source_id"], source)
        decision = {"status": "continue", "course_id": "db", "question": "Какой срок по JOIN?", "keep_source": True}
        self.followup_model(decision)

        def follow(question, **overrides):
            status, reply, _ = self.call("/api/ask", {"question": question, "model": "demo",
                                         "history": [{"role": "assistant", "content": selected["answer"][:500]}],
                                         "materialContext": {**context, **overrides}}, teacher)
            self.assertEqual(status, 200, reply)
            return reply

        self.assertEqual([s["source_id"] for s in follow("А срок в этой методичке указан?")["sources"]], [source])
        self.assertEqual([s["source_id"] for s in follow("Какой срок сдачи по JOIN?")["sources"]], [source])
        self.assertEqual([s["source_id"] for s in follow("Какой срок по JOIN для ПИ-22?")["sources"]], ["analytics/guide#topic-4"])
        self.assertFalse(follow("Какой срок по энтропии?")["sources"])
        self.assertFalse(follow("А срок в этой методичке указан?", source_id="missing-section")["sources"])
        self.assertEqual([s["source_id"] for s in follow("А что у ПИ-22?")["sources"]], ["analytics/guide#topic-4"])
        decision.update(keep_source=False)
        again = follow("Давай сверимся с другими методичками.")
        self.assertEqual({o["source"] for o in again["materialOptions"]}, {source, alternative["id"] + "#1"})

    def test_requirement_lookup_only_sees_current_user_materials_even_without_lessons(self):
        teacher, colleague = self.profile(), self.profile()
        source = None
        for owner in (teacher, colleague):
            subject = str(uuid4())
            self.assertEqual(self.call("/api/subjects/create", {"id": subject, "name": "Алгебра"}, owner)[0], 200)
            upload = self.upload(owner, course="subject:" + subject, filename="Семинар.md",
                                 content="По теме графы сдайте рисунок." if owner == teacher else "Графы: сдайте отчёт.")
            if owner == teacher:
                source = upload["id"] + "#1"
        question = {"question": "Что нужно сдать по теме графы?", "model": "demo"}
        status, result, _ = self.call("/api/ask", question, teacher)
        self.assertEqual(status, 200, result)
        self.assertNotIn("materialOptions", result)
        self.assertEqual([s["source_id"] for s in result["sources"]], [source])
        self.assertIn("рисунок", result["answer"])
        status, denied, _ = self.call("/api/ask", {**question, "materialCourse": "subject:" + subject}, teacher)
        self.assertEqual(status, 200)
        self.assertFalse(denied["sources"])

    def test_conflicting_submission_formats_require_a_visible_section_of_the_chosen_course(self):
        teacher, colleague = self.profile(), self.profile()
        alternative = self.upload(teacher, course="db", filename="Дополнение.md",
                                  content="# Вариант практики по JOIN\n\nСохраните результат практики по JOIN в PDF.")
        self.upload(teacher, course="db", filename="Условие.md", content="SQL JOIN. Прочитайте условие в handout.pdf.")
        private = self.upload(colleague, course="db", content="SQL JOIN. Сдайте файл .docx.")
        pdf_id = alternative["id"] + "#1"
        sql_id = "db/practicum#practice-4"
        prompt = {"day": "2026-12-03", "model": "demo", "question": "Что сдавать по JOIN?"}

        def ask(**fields):
            status, reply, _ = self.call("/api/ask", {**prompt, **fields}, teacher)
            self.assertEqual(status, 200, reply)
            return reply

        self.assertEqual({o["id"] for o in ask()["materialOptions"]}, {"db", "analytics"})
        for choice in ({"materialCourse": "db"}, {"question": "Что сдавать по JOIN для ИС-21?"},
                       {"question": "Что нужно сдать группе ИС-21 по SQL JOIN?"}):
            with self.subTest(choice=choice):
                reply = ask(**choice)
                self.assertIn("Какой источник использовать?", reply["answer"])
                self.assertEqual({o["source"] for o in reply["materialOptions"]}, {sql_id, pdf_id})
                self.assertEqual({s["source_id"] for s in reply["sources"]}, {sql_id, pdf_id})
                self.assertEqual(len(re.findall(r"\]\(/api/materials\?source=", reply["answer"])), 2)
                self.assertNotIn(".docx", reply["answer"])
        for selected, expected in ((pdf_id, "PDF"), (sql_id, ".sql")):
            reply = ask(materialCourse="db", materialSource=selected)
            self.assertEqual([s["source_id"] for s in reply["sources"]], [selected])
            self.assertIn(expected, reply["answer"])
            self.assertNotIn("materialOptions", reply)
        for unowned in ("analytics/guide#topic-4", private["id"] + "#1"):
            self.assertFalse(ask(materialCourse="db", materialSource=unowned)["sources"])
        self.assertIn("[Дополнение.md, Вариант практики по JOIN](/api/materials?source=",
                      ask(materialCourse="db", materialSource=pdf_id)["answer"])
        catalog = PostgresCatalog(self.dsn, teacher["Cookie"].removeprefix(COOKIE + "="))
        self.assertNotIn(pdf_id, {s["source_id"] for s in catalog.search_course(course_id="db", query="SQL")})

    def test_quoted_question_clarifies_course_in_chat_and_asks_about_conflicting_dates(self):
        teacher = self.profile()
        for question in ('«Что сдавать по JOIN?»', '“Что сдавать по JOIN?”', '"Что сдавать по JOIN?"'):
            with self.subTest(question=question):
                turn = {"question": question, "day": "2026-12-03", "model": "demo"}
                status, result, _ = self.call("/api/ask", turn, teacher)
                self.assertEqual(status, 200, result)
                self.assertEqual({course["id"] for course in result["materialOptions"]}, {"db", "analytics"})
                history = [{"role": "user", "content": question}, {"role": "assistant", "content": result["answer"]}]
                status, result, _ = self.call("/api/ask", {**turn, "question": "По анализу данных", "history": history}, teacher)
                self.assertEqual(status, 200, result)
                self.assertEqual([source["source_id"] for source in result["sources"]], ["analytics/guide#topic-4"])

        status, result, _ = self.call("/api/ask", {**turn, "question": "«Что сдавать по JOIN на 6 или 7 декабря?»"}, teacher)
        self.assertEqual(status, 200, result)
        self.assertIn("Уточните одну дату занятия", result["answer"])
        self.assertTrue(result["calendarClarification"])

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
            "model": "demo", "question": "Что сдавать по JOIN на занятии 11 декабря?", "day": "2026-12-11",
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
                "model": "fixture", "question": "Что сдавать по JOIN на занятии 11 декабря?", "day": "2026-12-11",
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
        self.assertIn({"id": material["courseId"], "name": "Алгоритмы"}, result["courses"])
        self.assertEqual(self.request(teacher, "detail", {"id": material["id"]})["material"]["courseId"],
                         material["courseId"])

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
        original = self.upload(teacher, content="Пример Markdown:\r\n```md\r\n# Пример\r\n```\r\n"
                               "\r\n# Первый раздел ###\r\n\r\nРазбор квазипорядка")
        token = teacher["Cookie"].removeprefix(COOKIE + "=")
        catalog = PostgresCatalog(self.dsn, token)
        old_source, = catalog.search_course(course_id="db", query="квазипорядка")
        self.assertEqual((old_source["source_id"], old_source["section"]), (original["id"] + "#1", "Первый раздел"))
        edit = {"id": original["id"], "version": 1, "text": "# Новый раздел\n\nРазбор изоморфизма"}
        updated = self.request(teacher, "edit", edit)["material"]
        self.assertEqual((updated["id"], updated["version"], updated["text"]), (original["id"], 2, edit["text"]))
        self.assertEqual(self.request(teacher, "detail", {"id": original["id"]})["material"], updated)
        self.assertEqual(self.request(teacher, "edit", edit)["material"], updated)
        self.assertEqual(self.upload(teacher, content=original["text"]), updated)
        self.assertEqual(catalog.search_course(course_id="db", query="квазипорядка"), [])
        cited_revision = catalog.get_source(old_source["source_id"])
        self.assertEqual((cited_revision["section"], cited_revision["text"]), ("Первый раздел", original["text"]))
        new_source, = catalog.search_course(course_id="db", query="изоморфизма")
        self.assertEqual((new_source["source_id"], new_source["section"]), (original["id"] + "#v2-1", "Новый раздел"))
        for source in (old_source, new_source):
            source_id = source["source_id"]
            detail = self.request(teacher, "detail", {"id": source_id})["material"]
            self.assertEqual(detail["section"], source["section"])
            self.request(colleague, "detail", {"id": source_id}, 404)
        self.assertTrue(catalog.has_visible_sources([old_source["source_id"], new_source["source_id"]]))
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            path = "/api/materials?" + urlencode({"source": old_source["source_id"]})
            connection.request("GET", path, headers=teacher)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn("<h1>Первый раздел</h1>", response.read().decode())
            connection.request("GET", path, headers=colleague)
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
        finally:
            connection.close()

        stale = self.request(teacher, "edit", {**edit, "text": "Перезапись"}, 409)
        self.assertEqual(stale["code"], "material_conflict")
        self.request(colleague, "edit", {**edit, "version": 2}, 404)
        self.request(teacher, "edit", {"id": "db/practicum#practice-4", "version": 1, "text": "Подмена"}, 404)
        plain = self.upload(teacher, filename="Лекция.txt", content="# Текст без разметки")
        self.assertEqual(catalog.get_source(plain["id"] + "#1")["section"], "Текст документа")
        self.request(teacher, "edit", {"id": plain["id"], "version": 1, "text": "Новая версия"}, 415)

    def test_fragment_starting_inside_fenced_code_keeps_its_numbered_label(self):
        teacher = self.profile()
        material = self.upload(teacher, content=(
            "# Методичка\n\n```python\n" + "print('x')\n" * 320 + "# Комментарий квазипорядка\n```\n"
        ))
        catalog = PostgresCatalog(self.dsn, teacher["Cookie"].removeprefix(COOKIE + "="))
        first, = catalog.search_course(course_id="db", query="методичка")
        self.assertEqual((first["source_id"], first["section"]), (material["id"] + "#1", "Методичка"))
        second, = catalog.search_course(course_id="db", query="квазипорядка")
        self.assertEqual((second["source_id"], second["section"]), (material["id"] + "#2", "Фрагмент 2"))
        self.assertEqual(catalog.get_source(second["source_id"])["section"], "Фрагмент 2")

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
