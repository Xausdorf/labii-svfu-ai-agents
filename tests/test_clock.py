import json
import unittest
from datetime import datetime
from email.message import Message
from io import BytesIO
from unittest.mock import Mock, patch

from read_model_fixture import ReadModel
from teaching_assistant.local_model import LocalModel
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR
from teaching_assistant.web import Handler, ask, workspace

CATALOG = Catalog(DATA_DIR, {"db", "analytics"})


class ClockTests(unittest.TestCase):
    def handler(self, mode):
        handler = Handler.__new__(Handler)
        handler.catalog = lambda: CATALOG
        handler.clock_mode = mode
        handler.models = Mock(default=ReadModel())
        handler.models.options.return_value = {"defaultId": "read-fixture"}
        handler.models.select.return_value = handler.models.default
        handler.jury_request = False
        handler.json_reply = Mock()
        return handler

    def test_demo_clock_is_independent_of_model(self):
        for model in [None, LocalModel("test")]:
            state = workspace(CATALOG, model=model)
            self.assertEqual((state["day"], state["now"], state["clockMode"]),
                             ("2026-12-02", "2026-12-02T08:00:00+09:00", "demo"))
            self.assertEqual(workspace(CATALOG, "2026-12-04", model, clock_mode="demo")["now"],
                             "2026-12-04T08:00:00+09:00")

    def test_live_workspace_rolls_over_at_yakutsk_midnight(self):
        handler = self.handler("live")
        handler.path = "/api/workspace"
        instants = iter(map(datetime.fromisoformat, [
            "2026-12-01T14:59:59.900000Z", "2026-12-01T15:00:00Z", "2026-12-01T15:00:20Z",
        ]))
        with patch("teaching_assistant.web.datetime") as clock:
            clock.now.side_effect = lambda zone: next(instants).astimezone(zone)
            for local_now in ["2026-12-01T23:59:59+09:00", "2026-12-02T00:00:00+09:00"]:
                handler.do_GET()
                status, state = handler.json_reply.call_args.args
                self.assertEqual((status, state["clockMode"], state["day"], state["now"]),
                                 (200, "live", local_now[:10], local_now))
            handler.path = "/api/workspace?day=2026-12-04"
            handler.do_GET()
            state = handler.json_reply.call_args.args[1]
            self.assertEqual((state["day"], state["now"]), ("2026-12-04", "2026-12-02T00:00:20+09:00"))
            self.assertEqual([row["topic"] for row in state["lessons"]], ["Агрегация"])

    def test_live_ask_resolves_the_current_minute_and_respects_another_selected_day(self):
        handler = self.handler("live")
        handler.path = "/api/ask"
        instant = datetime.fromisoformat("2026-12-02T01:05:54Z")
        with patch("teaching_assistant.web.datetime") as clock, patch.object(CATALOG, "get_next_lesson", wraps=CATALOG.get_next_lesson) as lookup:
            clock.now.side_effect = instant.astimezone
            for extras, after in [
                ({}, "2026-12-02T10:05:00+09:00"),
                ({"day": "2026-12-02"}, "2026-12-02T10:05:00+09:00"),
                ({"day": "2026-12-04"}, "2026-12-04T08:00:00+09:00"),
            ]:
                body = json.dumps({"question": "Какая ближайшая пара?", **extras}).encode()
                handler.headers = Message()
                handler.headers["Content-Type"] = "application/json"
                handler.headers["Content-Length"] = str(len(body))
                handler.rfile = BytesIO(body)
                handler.do_POST()
                self.assertEqual(handler.json_reply.call_args.args[0], 200)
                lookup.assert_called_with(after=after)

            model = LocalModel("test")
            with patch.object(model, "complete", return_value={"content": "Ответ"}) as complete:
                ask(CATALOG, {"question": "Объясни формулу площади круга."}, model, clock_mode="live")
                self.assertIn("2026-12-02 10:05", complete.call_args.args[0][0]["content"])
            after = "2026-12-02T10:05:00+09:00"
            tool_call = {"id": "next", "function": {"name": "get_next_lesson", "arguments": json.dumps({"after": after})}}
            with patch.object(model, "complete", side_effect=[{"role": "assistant", "tool_calls": [tool_call]}, {"content": "11:00"}]):
                result = ask(CATALOG, {"question": "Какая ближайшая пара?"}, model, clock_mode="live")
                self.assertIn("11:00", result["answer"])
                lookup.assert_called_with(after=after)
