import unittest
from pathlib import Path
from unittest.mock import Mock

from teaching_assistant.courses import Catalog, course_tools
from teaching_assistant.harness import Call, Tool, ToolSpec, run


DEMO = Path(__file__).resolve().parents[1] / "demo"
LOOKUP = ToolSpec("lookup", "Найти материал", {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
})


class HarnessTests(unittest.TestCase):
    def test_call_limit_stops_repeated_tool_execution(self):
        handler = Mock(return_value="материал")
        call = Call("lookup", {"query": "JOIN"})
        with self.assertRaises(RuntimeError):
            run("Найди пример", Mock(return_value=call), [Tool(LOOKUP, handler)], max_calls=2)
        self.assertEqual(handler.call_count, 2)

    def test_invalid_calls_return_errors_to_the_model(self):
        unknown, malformed = Call("unknown", {}), Call("lookup", {"typo": "JOIN"})
        model = Mock(side_effect=[unknown, malformed, "Инструмент недоступен"])
        result = run("Найди пример", model, [Tool(LOOKUP, lambda query: query)])

        self.assertEqual(result, "Инструмент недоступен")
        observations = model.call_args.args[2]
        self.assertEqual([(entry.call, entry.error) for entry in observations], [
            (unknown, "unknown_tool"), (malformed, "invalid_arguments"),
        ])

    def test_schema_rejects_wrong_type_before_dispatch(self):
        searches = []

        def lookup(query):
            searches.append(query)

        model = Mock(side_effect=[Call("lookup", {"query": ["JOIN"]}), "Нужна строка поиска."])
        trace = []

        run("Найди пример", model, [Tool(LOOKUP, lookup)], on_trace=trace.append)

        self.assertEqual(searches, [])
        self.assertEqual(model.call_args.args[2][0].error, "invalid_arguments")
        self.assertEqual(trace[0]["status"], "invalid_arguments")

    def test_schema_checks_declared_date_and_timestamp_formats(self):
        examples = [
            ("date", "20261202", "2026-12-02"),
            ("date-time", "2026-12-02 08:00:00+09:00", "2026-12-02T08:00:00+09:00"),
        ]
        for value_format, invalid, valid in examples:
            with self.subTest(value_format=value_format):
                dates = []

                def record(value):
                    dates.append(value)

                spec = ToolSpec("record", "Проверить дату", {
                    "type": "object", "properties": {"value": {"type": "string", "format": value_format}},
                })
                model = Mock(side_effect=[Call("record", {"value": invalid}), Call("record", {"value": valid}), "Готово"])
                trace = []

                run("Проверить дату", model, [Tool(spec, record)], on_trace=trace.append)

                self.assertEqual(dates, [valid])
                self.assertEqual([entry["status"] for entry in trace], ["invalid_arguments", "ok"])

    def test_trace_contains_metadata_and_omits_content(self):
        prompt, query, material = "текст запроса", "искомый фрагмент", "содержимое материала"
        model = Mock(side_effect=[Call("lookup", {"query": query}), "ответ модели"])
        events = []
        run(prompt, model, [Tool(LOOKUP, Mock(return_value=material))], on_trace=events.append)

        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), {"request_id", "trace_id", "tool", "status"})
        self.assertEqual((events[0]["tool"], events[0]["status"]), ("lookup", "ok"))
        for content in (prompt, query, material, "ответ модели"):
            self.assertNotIn(content, repr(events))

    def test_catalog_only_exposes_allowed_courses(self):
        catalog = Catalog(DEMO, {"db"})
        lessons = catalog.get_schedule(day="2026-12-02")
        self.assertEqual({lesson["course_id"] for lesson in lessons}, {"db"})
        with self.assertRaises(ValueError):
            catalog.search_course(course_id="analytics", query="JOIN")

    def test_join_requirements_follow_the_course_from_the_schedule(self):
        tools = course_tools(Catalog(DEMO, {"db", "analytics"}))
        cases = [
            ("ИС-21", ".sql", "db/practicum#practice-4", "analytics/guide#topic-4"),
            ("ПИ-22", "CSV", "analytics/guide#topic-4", "db/practicum#practice-4"),
        ]
        for group, file_format, expected, other in cases:
            with self.subTest(group=group):
                events = []
                def model(_, _tools, history):
                    if not history:
                        return Call("get_schedule", {"day": "2026-12-02", "group": group})
                    if len(history) == 1:
                        return Call("search_course", {"course_id": history[0].value[0]["course_id"], "query": "JOIN"})
                    return " ".join(s["text"] + " " + s["source_id"] for s in history[-1].value)

                answer = run("Что сдавать по JOIN?", model, tools, on_trace=events.append)
                self.assertIn(file_format, answer)
                self.assertIn(expected, answer)
                self.assertNotIn(other, answer)
                self.assertEqual([e["tool"] for e in events], ["get_schedule", "search_course"])
                self.assertEqual(len({e["trace_id"] for e in events}), 1)
