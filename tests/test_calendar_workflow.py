import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from unittest.mock import patch

from teaching_assistant.contest_model import AccountModels, DEFAULT_CHAT_MODEL, TOKEN_ENV
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, LocalModelError, ModelDirectory
from teaching_assistant.provision_demo import provision_demo
from web_fixture import WebWorkflowTestCase


class CalendarWorkflowTests(WebWorkflowTestCase):
    def teacher_session(self, *course_ids):
        _, account, headers = self.call("/api/account")
        guest = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}
        status, account, headers = self.call("/api/account/register",
            {"login": "teacher", "displayName": "Преподаватель", "password": token_urlsafe(24)}, guest)
        self.assertEqual(status, 200, account)
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}
        with connect(self.dsn) as db:
            for course_id in course_ids:
                db.execute("INSERT INTO catalog_course_access VALUES (%s, %s)", (account["profile"]["id"], course_id))
        return session

    def test_schedule_chat_works_when_selected_model_is_unavailable(self):
        session = self.teacher_session("db", "analytics")
        models = ModelDirectory(default_id="unavailable")
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(
            models, "_loaded", return_value={}
        ) as loaded, patch.object(LocalModel, "complete", side_effect=LocalModelError("Модель недоступна.")) as complete:
            status, result, _ = self.call("/api/ask", {
                "question": "Что у меня сегодня?", "model": "unavailable", "day": "2026-12-02",
            }, session)
            self.assertEqual(status, 200, result)
            loaded.assert_not_called()
            status, unavailable, _ = self.call("/api/ask", {
                "question": "Что сдавать по JOIN для ИС-21?", "model": "unavailable",
            }, session)
            self.assertEqual(status, 400, unavailable)
            self.assertIn("модель недоступна", unavailable["error"])
            loaded.assert_called_once()
        self.assertLess(result["answer"].index("09:00"), result["answer"].index("11:00"))
        self.assertEqual([(event["tool"], event["status"]) for event in result["trace"]], [("get_schedule", "ok")])
        complete.assert_not_called()

    def test_teacher_reads_granted_schedule_without_contest_key(self):
        session = self.teacher_session("db")
        models = AccountModels()
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.dict(os.environ, {TOKEN_ENV: ""}), \
                patch("teaching_assistant.contest_model.HTTPSConnection", side_effect=AssertionError("unexpected network")), \
                patch.object(models, "select", wraps=models.select) as select:
            status, result, _ = self.call("/api/ask", {
                "question": "Что у меня сегодня?", "model": DEFAULT_CHAT_MODEL, "day": "2026-12-02",
            }, session)
            self.assertEqual(status, 200, result)
            self.assertIn("09:00", result["answer"])
            self.assertNotIn("11:00", result["answer"])
            self.assertEqual([(e["tool"], e["status"]) for e in result["trace"]], [("get_schedule", "ok")])
            select.assert_not_called()
            status, error, _ = self.call("/api/ask", {
                "question": "Что сдавать по JOIN для ИС-21?", "model": DEFAULT_CHAT_MODEL,
            }, session)
            self.assertEqual((status, error.get("code")), (503, "model_unavailable"), error)
            select.assert_called_once_with(DEFAULT_CHAT_MODEL)

    def test_upload_preview_confirm_retry_and_read_in_chat(self):
        password = token_urlsafe(24)
        provision_demo(self.dsn, password)
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", AccountModels()))
        self.enterContext(patch("teaching_assistant.contest_model.HTTPSConnection",
                                side_effect=AssertionError("Demo must work offline")))
        status, account, headers = self.call("/api/account")
        self.assertEqual(status, 200)
        guest = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}
        status, jury, headers = self.call("/api/account/login", {"login": "demo", "password": password}, guest)
        self.assertEqual(status, 200)
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": jury["profile"]["id"]}
        data = ("Дата;Начало;Конец;Предмет;Группа;Преподаватель\n"
                "2026-12-10;10:00;11:30;Термодинамика;ИС-42;Тестова Анна Ивановна\n"
                "2026-12-10;12:00;13:30;Химия;ИС-41;Васильев Пётр Андреевич").encode()
        upload = {"filename": "расписание.csv", "content": base64.b64encode(data).decode()}
        status, _, _ = self.call("/api/calendar/import", upload)
        self.assertEqual(status, 401)
        status, prompt, _ = self.call("/api/calendar/import", upload, session)
        self.assertEqual(status, 200)
        self.assertTrue(prompt["needsTeacher"])
        self.assertEqual(prompt["calendarChanges"], [])
        status, preview, _ = self.call("/api/calendar/import", {**upload, "teacher": "Тестова Анна Ивановна"}, session)
        self.assertEqual(status, 200, preview)
        change, = preview["calendarChanges"]
        self.assertEqual(change["lesson"]["course"], "Термодинамика")
        period = "/api/calendar?start=2026-12-10&days=1"
        self.assertEqual(self.call(period, headers=session)[1]["lessons"], [])
        for expected in ({"applied": 1, "skipped": 0}, {"applied": 0, "skipped": 1}):
            status, result, _ = self.call("/api/calendar/apply", {"changes": [change]}, session)
            self.assertEqual((status, result), (200, expected))
        status, answer, _ = self.call("/api/ask", {"question": "Расписание на 10 декабря", "day": "2026-11-28"}, session)
        self.assertEqual(status, 200)
        self.assertIn("Термодинамика", answer["answer"])
        self.assertNotIn("Химия", answer["answer"])
        self.assertEqual(self.call(period)[1]["lessons"], [])

    def test_native_model_tool_proposes_without_writing_until_confirmed(self):
        calls = []

        class ToolProvider(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                tool, = payload["tools"]
                name = tool["function"]["name"]
                params = tool["function"]["parameters"]["properties"]
                calls.append((self.path, payload["model"], name))
                args = {k: spec["enum"][0] for k, spec in params.items() if "enum" in spec}
                message = {"role": "assistant", "tool_calls": [{"type": "function", "id": "change_1",
                           "function": {"name": name, "arguments": json.dumps(args)}}]}
                data = json.dumps({"choices": [{"message": message, "finish_reason": "tool_calls"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), ToolProvider) as provider:
            thread = threading.Thread(target=provider.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                models = AccountModels("fixture", local_base_url=f"http://127.0.0.1:{provider.server_port}/v1")
                with patch.object(self.server.RequestHandlerClass, "models", models):
                    session = self.teacher_session("analytics")
                    request = {"question": "Перенеси пару для ПИ-22 2 декабря на 14:00",
                               "day": "2026-11-28", "model": "fixture"}
                    status, preview, _ = self.call("/api/ask", request, session)
                    self.assertEqual(status, 200, preview)
                    change, = preview["calendarChanges"]
                    self.assertEqual((change["action"], change["lesson"]["start"]), ("update", "2026-12-02T14:00:00+09:00"))
                    period = "/api/calendar?start=2026-12-02&days=1"
                    original = self.call(period, headers=session)[1]["lessons"]
                    self.assertFalse(any(row["start"] == change["lesson"]["start"] for row in original))
                    self.assertEqual(self.call("/api/calendar/apply", {"changes": [change]}, session)[1]["applied"], 1)
                    edited = self.call(period, headers=session)[1]["lessons"]
                    self.assertTrue(any(row["start"] == change["lesson"]["start"] for row in edited))
            finally:
                provider.shutdown()
                thread.join()
        self.assertEqual(calls, [("/v1/chat/completions", "fixture", "propose_calendar_update")])
