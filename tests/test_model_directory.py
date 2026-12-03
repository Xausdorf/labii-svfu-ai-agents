import json
import unittest
from email.message import Message
from io import BytesIO
from unittest.mock import Mock, patch

from teaching_assistant.local_model import LocalModel, ModelDirectory


class ModelDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = ModelDirectory("http://localhost:9234/local/v1", "gigachat-teacher")
        self.connection = self.enterContext(patch("teaching_assistant.local_model.HTTPConnection"))
        self.response = self.connection.return_value.getresponse.return_value
        self.response.status = 200
        self.list_models([
            {"type": "llm", "loaded_instances": [{"id": "gigachat-teacher"}, {"id": "second-instance"}]},
            {"type": "llm", "loaded_instances": [], "key": "downloaded-only"},
            {"type": "embedding", "loaded_instances": [{"id": "vectorizer"}]},
            {"type": "llm", "loaded_instances": [{"id": "demo"}]},
        ])

    def list_models(self, rows):
        self.response.read.return_value = json.dumps({"models": rows}).encode()

    def test_only_loaded_chat_instance_ids_are_selectable(self):
        options = self.directory.options()
        self.connection.assert_called_with("127.0.0.1", 9234, timeout=1.5)
        self.connection.return_value.request.assert_called_once_with("GET", "/local/api/v1/models")
        self.assertEqual([row["id"] for row in options["models"]], ["demo", "gigachat-teacher", "second-instance"])
        self.assertEqual(options["defaultId"], "gigachat-teacher")
        selected = self.directory.select("second-instance")
        self.assertEqual((selected.host, selected.port, selected.path), ("127.0.0.1", 9234, "/local/v1/chat/completions"))
        for value in ["downloaded-only", "vectorizer", "http://example.org/v1", None, [], ""]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.directory.select(value)

    def test_failure_retains_known_instances_but_success_can_remove_one(self):
        self.response.status = 503
        self.assertEqual(self.directory.options()["defaultId"], "gigachat-teacher")
        self.response.status = 200
        self.directory.options()
        self.connection.return_value.request.side_effect = TimeoutError()
        self.assertEqual(self.directory.select("second-instance").identifier, "second-instance")
        self.assertIsNone(self.directory.select("demo"))
        self.connection.return_value.request.side_effect = None
        self.list_models([])
        self.assertEqual(self.directory.options(), {"models": [{"id": "demo", "label": "Деморежим"}], "defaultId": "demo"})
        with self.assertRaises(ValueError):
            self.directory.select("second-instance")

    def test_http_default_demo_and_explicit_local_choices(self):
        from teaching_assistant.web import Handler

        handler = Handler.__new__(Handler)
        handler.models = self.directory
        handler.json_reply = Mock()
        handler.path = "/api/models"
        handler.do_GET()
        self.assertEqual(handler.json_reply.call_args.args[1], self.directory.options())

        handler.path = "/api/ask"
        reply = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode()
        with patch.object(LocalModel, "_request_completion", autospec=True, return_value=(200, reply)) as complete:
            for selected, expected in [({}, "gigachat-teacher"), ({"model": "demo"}, None),
                                       ({"model": "second-instance"}, "second-instance")]:
                payload = json.dumps({"question": "Вопрос", **selected}).encode()
                handler.rfile = BytesIO(payload)
                handler.headers = Message()
                handler.headers["Content-Type"] = "application/json"
                handler.headers["Content-Length"] = str(len(payload))
                complete.reset_mock()
                handler.do_POST()
                status, result = handler.json_reply.call_args.args
                self.assertEqual(status, 200, result)
                if expected is None:
                    complete.assert_not_called()
                    self.assertIn("Могу показать расписание", result["answer"])
                else:
                    complete.assert_called_once()
                    self.assertEqual(complete.call_args.args[0].identifier, expected)
                    self.assertEqual(result["answer"], "ok")
