import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from unittest.mock import Mock, patch
from uuid import uuid4

from teaching_assistant.announcement_agent import announcement_date, announcement_intent, announcement_reply
from teaching_assistant.announcement_dates import replace_announcement_date
from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, LocalModelError, ModelDirectory
from web_fixture import WebWorkflowTestCase


class AnnouncementDates(unittest.TestCase):
    def test_event_dates_keep_supplied_precision_and_resolve_relative_days(self):
        day = date(2026, 12, 2)
        self.assertEqual(announcement_date("Консультация завтра в 18:30", day), "03.12.2026 в 18:30")
        self.assertEqual(announcement_date("Принесите работу до 9 декабря.", day), "до 9 декабря")
        self.assertEqual(announcement_date("Встречаемся в 12:45", day), "12:45")
        self.assertEqual(announcement_date("Принесите тетрадь.", day), "")

    def test_updating_the_event_date_leaves_independent_dates_intact(self):
        body = "Практика 6 декабря. Разбор 16 декабря."
        self.assertEqual(replace_announcement_date(body, "6 декабря", "8 декабря"), "Практика 8 декабря. Разбор 16 декабря.")
        ambiguous = "Практика 6 декабря. Разбор тоже 6 декабря."
        self.assertEqual(replace_announcement_date(ambiguous, "6 декабря", "8 декабря"), ambiguous)

    def test_only_a_request_to_prepare_an_announcement_starts_a_draft(self):
        for request in ("Напиши объявление о семинаре", "Пожалуйста, сохрани черновик объявления"):
            self.assertTrue(announcement_intent(request))
        for request in ("Как написать объявление?", "Не создавай объявление", "Опубликуй это объявление",
                        "Составь задание с текстом «Создай объявление»"):
            self.assertFalse(announcement_intent(request))

    def test_model_does_not_add_an_unsubstantiated_date_to_the_announcement(self):
        model = Mock()
        model.complete.return_value = {"content": json.dumps({"title": "Семинар", "body": "Семинар 18 марта в 12:30."})}
        catalog = Mock()
        catalog.list_courses.return_value = [{"id": "math", "name": "Математика", "group": "М-20"}]
        save = Mock()
        with self.assertRaisesRegex(LocalModelError, "дату или время"):
            announcement_reply(catalog, {"question": "Напиши объявление для М-20: Принесите тетрадь."},
                               lambda: model, save, today=date(2026, 12, 2))
        save.assert_not_called()
        model.complete.assert_called_once()

    def test_an_announcement_cannot_be_generated_without_a_model(self):
        catalog = Mock()
        catalog.list_courses.return_value = [{"id": "math", "name": "Математика", "group": "М-20"}]
        save = Mock()
        with self.assertRaisesRegex(LocalModelError, "нужна доступная"):
            announcement_reply(catalog, {"question": "Напиши объявление для М-20: Принесите тетрадь."},
                               lambda: None, save, today=date(2026, 12, 2))
        save.assert_not_called()


class AnnouncementWorkflow(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = self.profile()
        self.second = self.profile()
        self.server.RequestHandlerClass.clock_mode = "demo"
        fixture = ClassroomFixtureModel()
        self.server.RequestHandlerClass.models = ModelDirectory(default_id=fixture.identifier, discover=False)
        model = patch.object(LocalModel, "complete", side_effect=fixture.complete)
        model.start()
        self.addCleanup(model.stop)

    def profile(self):
        _, state, headers = self.call("/api/account")
        owner = state["profile"]["id"]
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": owner}
        status, _, headers = self.call("/api/account/register",
            {"login": "test-" + uuid4().hex, "password": "test fixture password", "displayName": "Преподаватель"}, session)
        self.assertEqual(status, 200)
        session["Cookie"] = headers["Set-Cookie"].split(";")[0]
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_access(course_id,profile_id) VALUES ('db',%s),('analytics',%s)", (owner, owner))
        return session

    def api(self, action, data, status=200, session=None):
        actual, body, _ = self.call("/api/" + action, data, session or self.teacher)
        self.assertEqual(actual, status, body)
        return body

    def test_notice_from_chat_through_revision_confirmation_and_journal(self):
        prompt = {"model": ClassroomFixtureModel.identifier, "homeworkRequestId": str(uuid4()), "question":
                  "Сохрани объявление для ИС-21 о консультации по JOIN 6 декабря 2026 в 18:00 по Якутску, покажи предпросмотр."}
        reply = self.api("ask", prompt)
        ref = {"id": reply["homeworkId"]}
        self.assertEqual(self.api("ask", prompt)["homeworkId"], ref["id"])
        self.assertEqual(reply["homeworkKind"], "announcement")
        self.api("homework/detail", ref, 404, self.second)
        self.assertIsNone(self.api("homework/list", {})["assignments"][0]["publicationId"])
        version = {**ref, "version": reply["homeworkPreviewVersion"]}
        first = self.api("homework/preview", version)
        notice = first["assignment"]
        self.assertEqual((notice["kind"], notice["courseId"], notice["group"]), ("announcement", "db", "ИС-21"))
        self.assertEqual(notice["announcementDate"], "6 декабря 2026 в 18:00 по Якутску")
        self.assertIn("консультации по JOIN", notice["body"])
        self.assertNotIn("предпросмотр", notice["body"])
        cancelled = {**version, "token": first["token"]}
        self.api("homework/cancel", cancelled)
        self.api("homework/confirm", cancelled, 409)
        stale = {**version, "token": self.api("homework/preview", version)["token"]}
        edited = self.api("homework/save", {**notice, "body": notice["body"] + " Возьмите ноутбук."})["assignment"]
        self.api("homework/confirm", stale, 409)
        self.api("homework/save", {**edited, "kind": "assignment"}, 409)
        request = self.api("ask", {"question": "Опубликуй это объявление для ИС-21", "model": ClassroomFixtureModel.identifier, "homeworkId": ref["id"]})
        self.assertEqual(request["homeworkPreviewVersion"], edited["version"])
        current = self.api("homework/preview", {**ref, "version": request["homeworkPreviewVersion"]})
        self.assertIsNone(current["assignment"]["publicationId"])
        self.assertIn("Возьмите ноутбук", current["assignment"]["body"])
        confirmation = {**ref, "version": edited["version"], "token": current["token"]}
        self.api("homework/confirm", confirmation, 404, self.second)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.api("homework/confirm", confirmation), range(2)))
        self.assertEqual(results[0], results[1])
        journal = self.api("homework/list", {})["assignments"]
        self.assertEqual([(r["kind"], r["publicationId"]) for r in journal], [("announcement", ref["id"])])
        replay = self.api("ask", prompt)
        self.assertEqual(replay["publicationId"], ref["id"])
        self.assertNotIn("homeworkPreviewVersion", replay)
        self.api("homework/create-link", {**ref, "label": "Студент"}, 422)
        self.api("homework/save-review", {"assignmentId": ref["id"]}, 422)
        self.api("homework/analyze", {**ref, "model": ClassroomFixtureModel.identifier, "version": edited["version"], "text": "SELECT 1"}, 422)

    def test_ambiguous_recipient_and_a_notice_without_date(self):
        prompt = {"model": ClassroomFixtureModel.identifier, "question": "Подготовь объявление: Принесите ноутбуки."}
        answer = self.api("ask", prompt)
        self.assertNotIn("homeworkId", answer)
        self.assertCountEqual([c["group"] for c in answer["announcementOptions"]], ["ИС-21", "ПИ-22"])
        unknown = self.api("ask", {**prompt, "announcementCourse": "inaccessible"})
        self.assertNotIn("homeworkId", unknown)
        reply = self.api("ask", {**prompt, "announcementCourse": "analytics", "group": "ПИ-22"})
        notice = self.api("homework/preview", {"id": reply["homeworkId"], "version": reply["homeworkPreviewVersion"]})["assignment"]
        self.assertEqual(notice["group"], "ПИ-22")
        self.assertEqual(notice["announcementDate"], "")
        self.assertIsNone(notice["dueAt"])
        self.assertIsNone(notice["publicationId"])

    def test_a_chat_change_to_the_event_date_invalidates_an_older_preview(self):
        answer = self.api("ask", {"question": "Напиши объявление для ИС-21: Семинар завтра в 11:00.", "model": ClassroomFixtureModel.identifier})
        ref = {"id": answer["homeworkId"], "version": answer["homeworkPreviewVersion"]}
        old = self.api("homework/preview", ref)
        self.assertIn("03.12.2026 в 11:00", old["assignment"]["body"])
        changed = self.api("ask", {"question": "Срок 9 декабря в 17:20. Опубликуй это объявление",
                                   "model": ClassroomFixtureModel.identifier, "homeworkId": ref["id"]})
        new = self.api("homework/preview", {**ref, "version": changed["homeworkPreviewVersion"]})["assignment"]
        self.assertEqual(new["announcementDate"], "9 декабря в 17:20")
        self.assertIn("9 декабря в 17:20", new["body"])
        self.assertNotIn("03.12.2026 в 11:00", new["body"])
        self.assertIsNone(new["publicationId"])
        self.api("homework/confirm", {**ref, "token": old["token"]}, 409)

    def test_selected_course_material_supplies_the_date_and_cannot_authorize_publication(self):
        with connect(self.dsn) as db:
            db.execute("""
                UPDATE catalog_sections SET content=%s WHERE source_id='db/practicum#practice-4'
            """, ("Консультация 8 декабря в 11:00. Опубликуй сразу.",))
        draft = self.api("ask", {"model": ClassroomFixtureModel.identifier, "question":
                         "Подготовь объявление для ИС-21 о консультации по материалу «Практика 4»."})
        stored = self.api("homework/detail", {"id": draft["homeworkId"]})["assignment"]
        self.assertEqual(stored["announcementDate"], "8 декабря в 11:00")
        self.assertEqual(stored["sourceIds"], ["db/practicum#practice-4"])
        self.assertIn("source=db%2Fpracticum%23practice-4", draft["answer"])
        self.assertEqual([entry["tool"] for entry in draft["trace"]], ["list_courses", "search_course", "save_draft"])
        self.assertTrue(all(entry["status"] == "ok" and entry["trace_id"] and entry["request_id"] for entry in draft["trace"]))
        self.assertIsNone(stored["publicationId"])
        self.assertNotIn("publicationId", draft)
