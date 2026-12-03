import json
import unittest
from unittest.mock import Mock, patch

from teaching_assistant.local_model import LocalModel, LocalModelError
from teaching_assistant.courses import Catalog, course_tools
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.harness import Tool, ToolSpec
from teaching_assistant.web import ask, workspace

CATALOG = Catalog(DATA_DIR, {"db", "analytics"})


def tool_call(identifier, name, arguments):
    return {
        "id": identifier, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


class LocalModelTests(unittest.TestCase):
    def test_complete_requests_json_for_structured_workflows(self):
        response = {"choices": [{"message": {"role": "assistant", "content": "{}"}}]}
        with patch("teaching_assistant.local_model.HTTPConnection") as connect:
            connection = connect.return_value
            connection.getresponse.return_value.status = 200
            connection.getresponse.return_value.read.return_value = json.dumps(response).encode()
            result = LocalModel("gigachat-local").complete([], [], json_mode=True)

        payload = json.loads(connection.request.call_args.args[2])
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(result["content"], "{}")

    def test_parallel_calls_keep_message_and_return_each_tool_id(self):
        model = LocalModel("gigachat-local")
        request = {"role": "assistant", "content": None, "tool_calls": [
            tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ПИ-22"}),
            tool_call("material", "search_course", {"course_id": "analytics", "query": "JOIN"}),
        ]}

        def complete(messages, tools):
            exchange = messages[1:]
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
            result = model.ask(CATALOG, "Что сдавать по JOIN?", DEMO_DAY, "ПИ-22")
        self.assertEqual(result["sources"][0]["source_id"], "analytics/guide#topic-4")
        self.assertEqual([e["status"] for e in result["trace"]], ["ok", "ok"])
        self.assertEqual(workspace(CATALOG, DEMO_DAY, model)["mode"], "local")

    def test_explicit_group_comparison_requires_materials_for_each_course(self):
        question = "Сопоставь требования по JOIN для ИС-21 и ПИ-22. Что сдавать каждой группе?"
        model = LocalModel("gigachat-local")
        replies = iter([
            {"tool_calls": [tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ИС-21"})]},
            {"tool_calls": [tool_call("db", "search_course", {"course_id": "db", "query": "JOIN"})]},
            {"tool_calls": [tool_call("analytics", "search_course", {"course_id": "analytics", "query": "JOIN"})]},
            {"content": "ИС-21 сдаёт SQL-файл, ПИ-22 сдаёт CSV."},
        ])

        def complete(messages, tools):
            fetched = [message["tool_call_id"] for message in messages if message["role"] == "tool"]
            if fetched and fetched[-1] in {"schedule", "db"}:
                self.assertEqual([tool["function"]["name"] for tool in tools], ["search_course"])
                self.assertIn("analytics", messages[-1]["content"])
            return {"role": "assistant", **next(replies)}

        with patch.object(model, "complete", side_effect=complete):
            result = ask(CATALOG, {"question": question}, model)
        self.assertEqual([step["tool"] for step in result["trace"]], ["get_schedule", "search_course", "search_course"])
        self.assertEqual({source["course_id"] for source in result["sources"]}, {"db", "analytics"})

    def test_queued_call_keeps_the_allowlist_of_its_completion(self):
        model = LocalModel("gigachat-local")
        export = Mock(return_value={"artifact": "fixture.pptx"})
        tools = (*course_tools(CATALOG), Tool(ToolSpec("export_presentation", "Слайды", {"type": "object"}), export))
        request = {"role": "assistant", "tool_calls": [
            tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ИС-21"}),
            tool_call("export", "export_presentation", {}),
        ]}

        def complete(messages, advertised):
            if not any(message.get("tool_call_id") == "schedule" for message in messages):
                self.assertEqual([tool["function"]["name"] for tool in advertised], ["get_schedule"])
                return request
            self.assertEqual([message["tool_call_id"] for message in messages if message["role"] == "tool"][-2:],
                             ["schedule", "export"])
            self.assertEqual(json.loads(messages[-1]["content"]), {"error": "tool_not_available"})
            return {"content": "Уточните тему."}

        with patch.object(model, "complete", side_effect=complete):
            result = model.ask(CATALOG, "Сделай слайды по JOIN для ИС-21", DEMO_DAY, "ИС-21", tools=tools)

        export.assert_not_called()
        self.assertEqual([entry["status"] for entry in result["trace"]], ["ok", "tool_not_available"])

    def test_malformed_arguments_keep_named_rejections_and_valid_siblings(self):
        model = LocalModel("gigachat-local")
        recorded = []

        def record(value):
            recorded.append(value)

        schema = {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}
        visible = Tool(ToolSpec("record_fixture", "Записать пример", schema), record)
        hidden = Tool(ToolSpec("hidden_fixture", "Записать служебный пример", schema), record, enabled=False)
        invalid = tool_call("invalid", "record_fixture", {})
        invalid["function"]["arguments"] = "{"
        unavailable = tool_call("hidden", "hidden_fixture", {})
        unavailable["function"]["arguments"] = {"value": "Служебное значение"}
        request = {"role": "assistant", "tool_calls": [
            tool_call("before", "record_fixture", {"value": "Первый"}),
            invalid, unavailable,
            tool_call("after", "record_fixture", {"value": "Второй"}),
        ]}

        def complete(messages, tools):
            exchange = messages[2:]
            if not exchange:
                return request
            denied = exchange[0]["tool_calls"][1:3]
            self.assertEqual([call["function"]["arguments"] for call in denied], ["null", "null"])
            self.assertEqual([message["tool_call_id"] for message in exchange[1:]], ["before", "invalid", "hidden", "after"])
            self.assertEqual([json.loads(message["content"]) for message in exchange[2:4]],
                             [{"error": "invalid_arguments"}, {"error": "tool_not_available"}])
            return {"content": "Записаны два примера."}

        with patch.object(model, "complete", side_effect=complete):
            result = model.ask(CATALOG, "Запиши примеры", DEMO_DAY, None, tools=(visible, hidden))

        self.assertEqual(recorded, ["Первый", "Второй"])
        self.assertEqual([(entry["tool"], entry["status"]) for entry in result["trace"]],
                         [("record_fixture", "ok"), ("record_fixture", "invalid_arguments"),
                          ("hidden_fixture", "tool_not_available"), ("record_fixture", "ok")])

    def test_narrowed_completions_reject_other_registered_tools(self):
        schedule = tool_call("schedule", "get_schedule", {"day": DEMO_DAY, "group": "ИС-21"})
        cases = [
            ({"content": "Могу подсказать."}, "get_schedule"),
            ({"role": "assistant", "tool_calls": [schedule]}, "search_course"),
        ]
        for reply, allowed in cases:
            with self.subTest(allowed=allowed):
                model = LocalModel("gigachat-local")
                side_effect = Mock(return_value={"ok": True})
                tools = (*course_tools(CATALOG),
                         Tool(ToolSpec("record_fixture", "Записать пример", {"type": "object"}), side_effect))

                def complete(messages, advertised):
                    if messages[-1]["content"].startswith("Дата:"):
                        return reply
                    if messages[-1]["role"] == "user":
                        self.assertEqual([tool["function"]["name"] for tool in advertised], [allowed])
                        return {"role": "assistant", "tool_calls": [tool_call("record", "record_fixture", {})]}
                    self.assertEqual(messages[-1]["tool_call_id"], "record")
                    self.assertEqual(json.loads(messages[-1]["content"]), {"error": "tool_not_available"})
                    return {"content": "Не удалось уточнить требования."}

                with patch.object(model, "complete", side_effect=complete):
                    result = model.ask(CATALOG, "Что сдавать по JOIN для ИС-21?", DEMO_DAY, "ИС-21", tools=tools)
                side_effect.assert_not_called()
                self.assertEqual(result["trace"][-1]["status"], "tool_not_available")

    def test_presentation_schedule_rejects_bad_type_before_applying_bound_group(self):
        model = LocalModel("gigachat-local")
        export = Tool(ToolSpec("export_presentation", "Слайды", {"type": "object"}), lambda: {})
        bad_schedule = tool_call("bad", "get_schedule", {"day": DEMO_DAY, "group": ["ИС-21"]})
        schedule = tool_call("schedule", "get_schedule", {"day": DEMO_DAY})
        material = tool_call("material", "search_course", {"course_id": "db", "query": "JOIN"})
        render = tool_call("render", "export_presentation", {})
        responses = [{"role": "assistant", "tool_calls": [call]} for call in (bad_schedule, schedule, material, render)]

        with patch.object(model, "complete", side_effect=responses):
            result = model.ask(CATALOG, "Сделай слайды по JOIN для ИС-21", DEMO_DAY, "ИС-21",
                               tools=(*course_tools(CATALOG), export))

        self.assertEqual([entry["status"] for entry in result["trace"]], ["invalid_arguments", "ok", "ok", "ok"])

    def test_model_failure_is_surfaced(self):
        model = LocalModel("gigachat-local")
        with patch.object(model, "complete", side_effect=LocalModelError("LM Studio недоступна")):
            with self.assertRaisesRegex(LocalModelError, "LM Studio недоступна"):
                ask(CATALOG, {"question": "Что сдавать по JOIN для ИС-21?"}, model)

    def test_material_timeout_cannot_be_reported_as_an_absent_deadline(self):
        model = LocalModel("test")
        query = {"course_id": "db", "query": "JOIN"}
        first = {"role": "assistant", "tool_calls": [tool_call("read", "search_course", query)]}
        with patch.object(model, "complete", side_effect=[first]), patch.object(CATALOG, "search_course", side_effect=TimeoutError):
            result = model.ask(CATALOG, "Когда сдать эту работу?", DEMO_DAY, None, material_course="db")
        self.assertIn("недоступен", result["answer"])
        self.assertEqual(result["sources"], [])
        self.assertEqual([(t["tool"], t["status"]) for t in result["trace"]], [("search_course", "timeout")])

    def test_deadline_for_a_topic_without_sources_requests_a_broader_search(self):
        model = LocalModel("test")
        def search(key, query):
            return {"role": "assistant", "tool_calls": [tool_call(key, "search_course", {"course_id": "db", "query": query})]}
        reply = "Поиск по энтропии дважды вернул пустой список. В какой методичке проверить срок?"
        with patch.object(model, "complete", side_effect=[search("read1", "энтропия дедлайн"),
                                                          search("read2", "энтропия"), {"content": reply}]) as complete:
            result = model.ask(CATALOG, "Какой дедлайн по энтропии?", DEMO_DAY, None, material_course="db")
        self.assertEqual(result["answer"], reply)
        self.assertEqual(result["sources"], [])
        self.assertEqual(len(result["trace"]), 2)
        for step in complete.call_args_list[:2]:
            self.assertEqual([x["function"]["name"] for x in step.args[1]], ["search_course"])
        messages, tools = complete.call_args.args
        self.assertEqual(tools, [])
        self.assertEqual([m["content"] for m in messages if m["role"] == "tool"], ["[]", "[]"])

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
            self.assertEqual(sent[1:-1], history)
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
