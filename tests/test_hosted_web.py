import json
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from unittest.mock import patch

from pptx import Presentation

from teaching_assistant.account_http import https_origin
from teaching_assistant.local_model import LocalModel, LocalModelError, ModelDirectory
from teaching_assistant.web import Handler


class HostedWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class PublicHandler(Handler):
            public_origin = https_origin("https://TEACHER.example:443/")
            models = ModelDirectory(default_id="gigachat-teacher", discover=False)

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

    def test_health_and_private_model_directory(self):
        self.assertEqual(self.request("/healthz", {})[2], {"status": "ok"})
        good = {"Host": "teacher.example", "Origin": "https://teacher.example"}
        with patch.object(self.handler.models, "_loaded") as discover:
            status, _, options = self.request("/api/models", good)
            self.assertEqual(status, 200)
            self.assertEqual([m["id"] for m in options["models"]], ["demo", "gigachat-teacher"])
            self.assertEqual(options["defaultId"], "gigachat-teacher")
            status, _, _ = self.request("/api/ask", good, {"question": "Вопрос", "model": "unlisted"})
            self.assertEqual(status, 400)
            discover.assert_not_called()

    def test_generate_presentation_for_guest(self):
        headers = {"Host": "teacher.example", "Origin": "https://teacher.example"}
        path = "/api/presentations/generate"
        status, _, deck = self.request(path, headers, {"brief": "SQL JOIN", "model": "demo"})
        self.assertEqual(status, 200)
        self.assertEqual(set(deck), {"title", "slides"})
        self.assertEqual(len(deck["slides"]), 5)
        status, _, error = self.request(path, headers, {"brief": "Алгебра", "model": "demo"})
        self.assertEqual(status, 400)
        self.assertIn("выберите языковую модель", error["error"])
        with patch.object(LocalModel, "complete", side_effect=LocalModelError("transport details")):
            status, _, error = self.request(path, headers, {"brief": "SQL JOIN", "model": "gigachat-teacher"})
            self.assertEqual(status, 502)
            self.assertNotIn("transport details", error["error"])
        with patch.object(LocalModel, "complete", return_value={"content": "{}"}):
            status, _, error = self.request(path, headers, {"brief": "SQL JOIN", "model": "gigachat-teacher"})
            self.assertEqual(status, 502)
            self.assertIn("некорректные слайды", error["error"])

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
