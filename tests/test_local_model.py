import json
import unittest
from unittest.mock import patch

from teaching_assistant.local_model import TOOL_EXAMPLE, LocalModel, LocalModelError
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.web import ask, workspace

CATALOG = Catalog(DATA_DIR, {"db", "analytics"})


def tool_call(identifier, name, arguments):
    return {
        "id": identifier, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


class LocalModelTests(unittest.TestCase):
    def test_parallel_calls_keep_message_and_return_each_tool_id(self):
        model = LocalModel("gigachat-local")
        request = {"role": "assistant", "content": None, "tool_calls": [
            tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ПИ-22"}),
            tool_call("material", "search_course", {"course_id": "analytics", "query": "JOIN"}),
        ]}

        def complete(messages, tools):
            exchange = messages[1 + len(TOOL_EXAMPLE):]
            if len(exchange) == 1:
                self.assertIn("ПИ-22", exchange[0]["content"])
                self.assertEqual({tool["function"]["name"] for tool in tools}, {"get_schedule", "search_course"})
                return request
            self.assertEqual(exchange[1], request)
            self.assertEqual([m["tool_call_id"] for m in exchange[2:]], ["schedule", "material"])
            self.assertEqual(json.loads(exchange[2]["content"])[0]["group"], "ПИ-22")
            self.assertIn("CSV", json.loads(exchange[3]["content"])[0]["text"])
            return {"role": "assistant", "content": "Сдайте результат в формате CSV."}

        with patch.object(model, "complete", side_effect=complete):
            result = ask(CATALOG, {"question": "Что сдавать по JOIN?", "group": "ПИ-22"}, model)
        self.assertEqual(result["sources"][0]["source_id"], "analytics/guide#topic-4")
        self.assertEqual([e["status"] for e in result["trace"]], ["ok", "ok"])
        self.assertEqual(workspace(CATALOG, DEMO_DAY, model)["mode"], "local")

    def test_model_failure_is_surfaced(self):
        model = LocalModel("gigachat-local")
        with patch.object(model, "complete", side_effect=LocalModelError("LM Studio недоступна")):
            with self.assertRaisesRegex(LocalModelError, "LM Studio недоступна"):
                ask(CATALOG, {"question": "Что сдавать по JOIN для ИС-21?"}, model)

    def test_only_accepts_loopback(self):
        with self.assertRaises(ValueError):
            LocalModel("gigachat-local", "http://example.org/v1")

    def test_follow_up_includes_only_dialogue_before_current_question(self):
        model = LocalModel("gigachat-local")
        history = [{"role": "user", "content": "Что сдавать у ПИ-22?"},
                   {"role": "assistant", "content": "Группа сдаёт CSV."}]
        payload = {"question": "Какую группу я упоминал?", "history": history}
        with patch.object(model, "complete", return_value={"content": "ПИ-22."}) as complete:
            ask(CATALOG, payload, model)
            sent = complete.call_args.args[0]
            self.assertEqual(sent[0]["role"], "system")
            self.assertEqual(sent[1 + len(TOOL_EXAMPLE):-1], history)
            self.assertEqual(sent[-1]["role"], "user")
            self.assertIn(DEMO_DAY, sent[-1]["content"])
            self.assertIn(payload["question"], sent[-1]["content"])
            for invalid in ([{"role": "tool", "content": "result"}], [history[0]] * 7,
                            [{"role": "assistant", "content": "text", "tool_calls": []}]):
                with self.assertRaises(ValueError):
                    ask(CATALOG, dict(payload, history=invalid), model)
            self.assertEqual(complete.call_count, 1)

    def test_deadline_requires_search_after_selecting_one_course(self):
        model = LocalModel("gigachat-local")
        call = tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ПИ-22"})
        responses = [{"role": "assistant", "tool_calls": [call]}, {"content": "Сдать сегодня."}]
        with patch.object(model, "complete", side_effect=responses):
            with self.assertRaisesRegex(LocalModelError, "проверки материалов"):
                ask(CATALOG, {"question": "Какой дедлайн у ПИ-22?"}, model)
