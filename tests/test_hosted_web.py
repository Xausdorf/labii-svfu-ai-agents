import json
import os
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from pptx import Presentation

from read_model_fixture import ReadModel
from teaching_assistant.account_http import https_origin
from teaching_assistant.accounts import AccountError
from teaching_assistant.contest_model import (
    DEFAULT_CHAT_MODEL, TOKEN_ENV, WORKSTATION_MODEL, AccountModels, ContestHTTPError, ContestModel,
)
from teaching_assistant.local_model import LocalModel
from teaching_assistant.web import Handler


LARGE_MODEL = "GigaChat/GigaChat-4-708B-A41"


class HostedWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class PublicHandler(Handler):
            public_origin = https_origin("https://TEACHER.example:443/")
            models = AccountModels()
            clock_mode = "live"

            def log_message(self, *args):
                pass

        cls.handler = PublicHandler
        server = ThreadingHTTPServer(("127.0.0.1", 0), PublicHandler)
        cls.port = server.server_port
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)

    def request(self, path, headers, data=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            if data is None:
                connection.request("GET", path, headers=headers)
            else:
                connection.request("POST", path, json.dumps(data), {**headers, "Content-Type": "application/json"})
            response = connection.getresponse()
            content = response.read()
            if response.headers.get_content_type() == "application/json":
                content = json.loads(content)
            return response.status, response.headers, content
        finally:
            connection.close()

    def setUp(self):
        self.gateway = self.enterContext(patch("teaching_assistant.contest_model.HTTPSConnection",
                                               side_effect=AssertionError("unexpected network call")))
        self.enterContext(patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}))
        self.catalog = self.enterContext(patch.object(self.handler, "catalog")).return_value
        self.catalog.get_schedule.return_value = []
        self.catalog.list_courses.return_value = []
        self.catalog.list_materials.return_value = []
        self.catalog.memory_context.return_value = []
        self.good = {"Host": "teacher.example", "Origin": "https://teacher.example"}

    def profile(self, *, demo=False, guest=False):
        self.catalog.request_profile.return_value = {"demo": demo, "guest": guest}

    def test_gateway_errors_explain_what_to_do(self):
        self.profile()
        for upstream, expected, message in [(401, 503, "доступе"), (403, 503, "доступе"),
                                            (400, 502, "параметры"), (422, 502, "параметры"),
                                            (404, 503, "другую модель"), (429, 429, "лимит"),
                                            (500, 503, "позже"), (503, 503, "позже")]:
            with self.subTest(upstream=upstream), patch.object(ContestModel, "ask", side_effect=ContestHTTPError(upstream)):
                status, _, reply = self.request("/api/ask", self.good, {"question": "Объясни логистическую регрессию"})
                self.assertEqual(status, expected)
                self.assertIn(message, reply["error"])
                expected_code = "provider_unavailable" if upstream in (404, 500, 503) else None
                self.assertEqual(reply.get("code"), expected_code)

    def test_schedule_tool_is_logged_once_before_the_next_model_response(self):
        self.profile()
        question = "Что у меня сегодня? Маркер только для теста."
        for fail in (True, False):
            with self.subTest(fail=fail), patch.object(self.handler, "log_message") as journal:
                reader = ReadModel()
                def complete(messages, tools, **options):
                    if messages[-1]["role"] == "tool":
                        self.assertEqual(journal.call_count, 1)
                        if fail:
                            raise ContestHTTPError(502)
                    return reader.complete(messages, tools, **options)

                with patch.object(ContestModel, "complete", side_effect=complete):
                    status, _, reply = self.request("/api/ask", self.good, {"question": question})
                self.assertEqual(status, 503 if fail else 200)
                events = [entry.args[1:] for entry in journal.call_args_list
                          if entry.args[0] == "request_id=%s trace_id=%s tool=%s status=%s"]
                self.assertEqual(len(events), 1)
                request_id, trace_id, tool, outcome = events[0]
                self.assertRegex(request_id + trace_id, r"^[0-9a-f]{64}$")
                self.assertEqual((tool, outcome), ("get_schedule", "ok"))
                self.assertNotIn(question, repr(journal.call_args_list))
                if not fail:
                    self.assertEqual(reply["trace"], [{"request_id": request_id, "trace_id": trace_id,
                                                       "tool": tool, "status": outcome}])

    def test_health_workspace_and_private_model_directory(self):
        self.assertEqual(self.request("/healthz", {})[2], {"status": "ok"})
        for mode, expected, clock in [("guest", [], "live"), ("demo", [DEFAULT_CHAT_MODEL], "demo"),
                                      ("contest", [DEFAULT_CHAT_MODEL, LARGE_MODEL], "live")]:
            self.profile(demo=mode == "demo", guest=mode == "guest")
            status, _, options = self.request("/api/models", self.good)
            self.assertEqual(status, 200)
            self.assertEqual([m["id"] for m in options["models"]], expected)
            self.assertEqual(options["defaultId"], expected[0] if expected else None)
            status, _, state = self.request("/api/workspace", self.good)
            self.assertEqual((status, state["mode"], state["clockMode"]), (200, "contest" if mode == "demo" else mode, clock))

    def test_closed_registration_rejects_direct_requests_before_storage_and_preserves_login(self):
        with patch("teaching_assistant.account_http.AccountStore") as store, patch("teaching_assistant.account_http.database_url"):
            status, headers, result = self.request("/api/account/register", self.good, {"registrationOpen": True})
            self.assertEqual((status, result["code"]), (403, "registration_closed"))
            self.assertIsNone(headers.get("Set-Cookie"))
            store.assert_not_called()
            store.return_value.request.return_value = ({"profile": {"guest": True}}, None)
            status, _, account = self.request("/api/account", self.good)
            self.assertEqual(status, 200)
            self.assertIs(account["registrationOpen"], False)
            store.return_value.request.return_value = ({"profile": {"guest": False}}, "test-session")
            status, headers, account = self.request("/api/account/login", self.good,
                                                     {"login": "teacher", "password": "test fixture password"})
            self.assertEqual((status, account["profile"]["guest"]), (200, False))
            self.assertIs(account["registrationOpen"], False)
            self.assertIn("teaching_session=", headers["Set-Cookie"])
            self.assertEqual(store.return_value.request.call_args.args[0], "login")

    def test_guest_and_stale_owner_cannot_reach_generation_or_create(self):
        self.profile(guest=True)
        for path in ("/api/ask", "/api/calendar/import", "/api/presentations/generate",
                     "/api/presentation-chats/create", "/api/presentation-chats/turn"):
            status, _, error = self.request(path, self.good, {"question": "Привет", "model": LARGE_MODEL, "demo": True})
            self.assertEqual((status, error["code"]), (401, "login_required"), path)
        self.catalog.request_profile.side_effect = AccountError("Профиль изменился", 409, "account_changed")
        status, _, error = self.request("/api/ask", {**self.good, "X-Account-Id": "other"}, {"question": "Привет"})
        self.assertEqual((status, error["code"]), (409, "account_changed"))
        self.catalog.request_profile.assert_called_with("other")
        self.gateway.assert_not_called()

    def test_jury_uses_the_contest_without_a_workstation_or_prepared_replies(self):
        self.profile(demo=True)
        with (patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}),
              patch.object(ContestModel, "ask", autospec=True, return_value={"answer": "результат модели"}) as inference):
            status, _, reply = self.request("/api/ask", self.good, {"question": "Привет", "model": LARGE_MODEL})
            self.assertEqual((status, reply["answer"]), (200, "результат модели"))
            self.assertEqual(inference.call_args.args[0].identifier, DEFAULT_CHAT_MODEL)
        with patch.dict(os.environ, {TOKEN_ENV: ""}):
            for path, body in [("/api/presentations/generate", {"brief": "SQL JOIN"}), ("/api/ask", {"question": "Привет"})]:
                status, _, error = self.request(path, self.good, {**body, "model": LARGE_MODEL})
                self.assertEqual((status, error["code"]), (503, "model_unavailable"))
            self.profile()
            status, _, error = self.request("/api/ask", self.good, {"question": "Привет", "model": "demo"})
            self.assertEqual((status, error["code"]), (503, "model_unavailable"))
        self.gateway.assert_not_called()

    def test_registered_chat_attachment_import_and_memory_use_assigned_transport(self):
        self.profile()
        headers = {**self.good, "X-Account-Id": "teacher"}
        with (patch.object(ContestModel, "ask", autospec=True, return_value={"answer": "Да"}) as ask,
              patch("teaching_assistant.web.extract_memories", return_value=[]) as remember):
            for requested, expected in [(LARGE_MODEL, LARGE_MODEL), ("demo", DEFAULT_CHAT_MODEL),
                                        ("arbitrary", DEFAULT_CHAT_MODEL)]:
                status, _, _ = self.request("/api/ask", headers, {"question": "Объясни формулу.", "model": requested})
                self.assertEqual(status, 200)
                model = ask.call_args.args[0]
                self.assertEqual(model.identifier, expected)
                self.assertIs(remember.call_args.kwargs["model"], model)
        with patch.object(self.handler, "ask_about_attachment", return_value={"answer": "Да"}) as attachment:
            self.assertEqual(self.request("/api/ask", headers, {"attachmentId": "a", "model": LARGE_MODEL})[0], 200)
            self.assertEqual(attachment.call_args.args[2].identifier, LARGE_MODEL)
        with patch("teaching_assistant.web.import_schedule", return_value={}) as importer:
            self.assertEqual(self.request("/api/calendar/import", headers, {"model": LARGE_MODEL})[0], 200)
            self.assertEqual(importer.call_args.kwargs["model"].identifier, LARGE_MODEL)

    def test_local_routes_keep_account_boundaries_and_use_the_pc_for_chat_and_memory(self):
        self.profile()
        headers = {**self.good, "X-Account-Id": "teacher"}
        for mode, requested in (("local", LARGE_MODEL), ("mixed", WORKSTATION_MODEL)):
            with (self.subTest(mode=mode, requested=requested), patch.dict(os.environ, {
                    "TA_INFERENCE_MODE": mode, "TA_LOCAL_MODEL": "workstation-37b"}, clear=True)):
                models = AccountModels.configured()
                with (patch.object(self.handler, "models", models),
                      patch.object(LocalModel, "ask", autospec=True, return_value={"answer": "Да"}) as ask,
                      patch("teaching_assistant.web.extract_memories", return_value=[]) as remember):
                    self.assertEqual(self.request("/api/workspace", headers)[2]["model"], models.default_id)
                    self.assertEqual(self.request("/api/models", headers)[2]["defaultId"], models.default_id)
                    status, _, _ = self.request("/api/ask", headers, {"question": "Объясни формулу.", "model": requested})
                    self.assertEqual(status, 200)
                    self.assertIs(ask.call_args.args[0], models.local)
                    self.assertIs(remember.call_args.kwargs["model"], models.local)
                    self.profile(demo=True)
                    self.assertEqual(self.request("/api/models", headers)[2]["defaultId"], models.default_id)
                    self.profile(guest=True)
                    self.assertEqual(self.request("/api/models", headers)[2]["models"], [])
                    self.profile()
        self.gateway.assert_not_called()

    def test_local_socket_timeout_has_a_distinct_public_response_and_duration(self):
        self.profile()
        with (patch.dict(os.environ, {"TA_INFERENCE_MODE": "mixed", "TA_LOCAL_MODEL": "workstation-37b"}),
              patch.object(self.handler, "models", AccountModels.configured()),
              patch("teaching_assistant.local_model.HTTPConnection") as tunnel,
              patch.object(self.handler, "log_message") as access_log):
            tunnel.return_value.getresponse.side_effect = TimeoutError("private transport detail")
            status, _, reply = self.request("/api/ask", self.good, {"question": "Сколько будет восемь плюс девять?", "model": WORKSTATION_MODEL})
            self.assertEqual((status, reply["code"]), (504, "model_timeout"))
            self.assertIn("Локальная модель на ПК", reply["error"])
            self.assertNotIn("private transport detail", reply["error"])
            entry, = access_log.call_args_list
            self.assertRegex(entry.args[0] % entry.args[1:], r'^"POST /api/ask HTTP/1\.1" 504 - duration_ms=\d+$')
            self.gateway.assert_not_called()

    def test_only_client_disconnects_are_handled_when_writing_the_response(self):
        for stage, error in (("headers", BrokenPipeError()), ("body", ConnectionAbortedError()),
                             ("body", ConnectionResetError())):
            with self.subTest(stage=stage, error=type(error).__name__):
                handler = Mock(close_connection=False)
                target = handler.end_headers if stage == "headers" else handler.wfile.write
                target.side_effect = error
                Handler.reply(handler, 200, b"reply", "text/plain")
                target.assert_called_once()
                self.assertTrue(handler.close_connection)
                handler.send_response.assert_called_once_with(200)
        handler = Mock()
        handler.wfile.write.side_effect = OSError("unexpected response writer failure")
        with self.assertRaisesRegex(OSError, "unexpected response writer failure"):
            Handler.reply(handler, 200, b"reply", "text/plain")

    def test_closed_pc_tunnel_returns_an_error_without_using_the_contest_key(self):
        self.profile()
        with (patch.dict(os.environ, {"TA_INFERENCE_MODE": "mixed", "TA_LOCAL_MODEL": "workstation-37b"}),
              patch.object(self.handler, "models", AccountModels.configured()),
              patch("teaching_assistant.local_model.HTTPConnection") as tunnel):
            tunnel.return_value.request.side_effect = ConnectionRefusedError()
            status, _, reply = self.request("/api/ask", self.good, {"question": "Объясни формулу.", "model": WORKSTATION_MODEL})
            self.assertEqual((status, reply["code"]), (503, "provider_unavailable"))
            self.assertNotIn("127.0.0.1", reply["error"])
            self.assertIn("ПК", reply["error"])
        self.gateway.assert_not_called()

    def test_attachments_schedule_slides_and_homework_share_the_selected_local_route(self):
        self.profile()
        headers = {**self.good, "X-Account-Id": "teacher"}
        with (patch.dict(os.environ, {"TA_INFERENCE_MODE": "mixed", "TA_LOCAL_MODEL": "workstation-37b"}),
              patch.object(self.handler, "models", AccountModels.configured()) as models):
            with patch.object(self.handler, "ask_about_attachment", return_value={"answer": "Да"}) as attachment:
                status, _, _ = self.request("/api/ask", headers, {"attachmentId": "a", "model": WORKSTATION_MODEL})
                self.assertEqual(status, 200)
                self.assertIs(attachment.call_args.args[2], models.local)
            with patch("teaching_assistant.web.import_schedule", return_value={}) as importer:
                self.assertEqual(self.request("/api/calendar/import", headers, {"model": WORKSTATION_MODEL})[0], 200)
                self.assertIs(importer.call_args.kwargs["model"], models.local)
            with patch.object(LocalModel, "complete", autospec=True, return_value={"content": json.dumps({"slides": [
                    {"title": "Введение", "body": "Вопрос"}, {"title": "Задача", "body": "Решение"}]})}) as complete:
                status, _, deck = self.request("/api/presentations/generate", headers, {"brief": "Алгебра", "model": WORKSTATION_MODEL})
                self.assertEqual((status, len(deck["slides"])), (200, 2))
                self.assertIs(complete.call_args.args[0], models.local)
            with (patch.object(self.handler, "homework_action", return_value={"assignment": {"version": 1}}),
                  patch("teaching_assistant.web.analyze", return_value={}) as analyze):
                payload = {"id": "test", "version": 1, "model": WORKSTATION_MODEL}
                self.assertEqual(self.request("/api/homework/analyze", headers, payload)[0], 200)
                self.assertIs(analyze.call_args.args[2], models.local)
                status, _, error = self.request("/api/homework/analyze", headers, {**payload, "model": LARGE_MODEL})
                self.assertEqual((status, error["code"]), (422, "synthetic_work_required"))
                analyze.assert_called_once()
        self.gateway.assert_not_called()

    def test_registered_presentation_chat_reuses_selected_model_and_legacy_deck_falls_back(self):
        self.profile()
        headers = {**self.good, "X-Account-Id": "teacher"}
        key = str(uuid4())
        with (patch("teaching_assistant.account_http.AccountStore") as store,
              patch("teaching_assistant.account_http.database_url", return_value="test")):
            store.return_value.request.return_value = ({}, None)
            status, _, _ = self.request("/api/presentation-chats/create", headers, {
                "chatId": key, "brief": "SQL JOIN", "model": LARGE_MODEL})
            self.assertEqual(status, 200)
            self.assertEqual(store.return_value.request.call_args.args[2]["model"], LARGE_MODEL)
        with (patch("teaching_assistant.web.AccountStore") as store,
              patch("teaching_assistant.web.database_url", return_value="test"),
              patch.object(ContestModel, "complete", autospec=True) as complete):
            complete.return_value = {"content": json.dumps({"slides": [
                {"title": "Первый", "body": "Введение"}, {"title": "Второй", "body": "Пример"}]})}
            status, _, deck = self.request("/api/presentations/generate", headers, {"brief": "Алгебра", "model": "demo"})
            self.assertEqual((status, len(deck["slides"])), (200, 2))
            self.assertEqual(complete.call_args.args[0].identifier, DEFAULT_CHAT_MODEL)
            state = {"chat": {"id": key, "subjectId": None, "modelId": LARGE_MODEL},
                     "presentation": None, "done": False, "subjectName": None}
            store.return_value.request.side_effect = [(state, None), ({}, None)]
            status, _, _ = self.request("/api/presentation-chats/turn", headers, {"chatId": key, "question": "Алгебра"})
            self.assertEqual(status, 200)
            for call in complete.call_args_list:
                self.assertTrue(call.kwargs["require_tool"])
            self.assertEqual(complete.call_args.args[0].identifier, LARGE_MODEL)

    def test_editor_downloads_its_current_revision_with_an_active_session(self):
        path = "/api/presentations/export"
        headers = {"Host": "teacher.example", "Origin": "https://teacher.example"}
        edited = {"theme": "cobalt", "slides": [{"title": "Заголовок после правки", "body": "Сравните оба результата."}]}
        with patch.object(self.handler, "catalog") as catalog:
            catalog.return_value.has_active_session.return_value = False
            self.assertEqual(self.request(path, headers, edited)[0], 401)
            catalog.return_value.has_active_session.return_value = True
            self.assertEqual(self.request(path, {**headers, "Origin": "https://other.example"}, edited)[0], 403)
            self.assertEqual(self.request(path, headers, {**edited, "slides": []})[0], 400)
            status, response_headers, file = self.request(path, headers, edited)
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["Content-Disposition"], 'attachment; filename="presentation.pptx"')
        slide = Presentation(BytesIO(file)).slides[0]
        self.assertEqual(slide.shapes.title.text, edited["slides"][0]["title"])
        self.assertIn(edited["slides"][0]["body"], [shape.text for shape in slide.shapes if shape.has_text_frame])

    def test_cookie_uses_configured_https_and_host_even_behind_proxy(self):
        with (patch("teaching_assistant.account_http.database_url", return_value="test"),
              patch("teaching_assistant.account_http.AccountStore") as store):
            store.return_value.request.return_value = ({"profile": {}}, "session")
            status, headers, _ = self.request("/api/account", {"Host": "teacher.example", "X-Forwarded-Proto": "http"})
            self.assertEqual(status, 200)
            self.assertIn("; Secure", headers["Set-Cookie"])
            self.assertIn("; HttpOnly", headers["Set-Cookie"])
            self.assertIn("; SameSite=Strict", headers["Set-Cookie"])
            for invalid in (
                {"Host": "other.example", "X-Forwarded-Host": "teacher.example"},
                {"Host": "teacher.example", "Origin": "https://other.example"},
                {"Host": "teacher.example", "Origin": "http://teacher.example"},
                {"Host": "teacher.example", "Sec-Fetch-Site": "cross-site"},
            ):
                with self.subTest(invalid=invalid):
                    status, _, body = self.request("/api/account", invalid)
                    self.assertEqual((status, body["code"]), (403, "origin_mismatch"))
            with patch.object(self.handler, "public_origin", None):
                status, headers, _ = self.request("/api/account", {"Host": "localhost", "X-Forwarded-Proto": "https"})
                self.assertEqual(status, 200)
                self.assertNotIn("; Secure", headers["Set-Cookie"])
