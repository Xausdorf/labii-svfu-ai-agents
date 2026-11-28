import json
import unittest
from unittest.mock import patch

from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.local_model import LocalModel, LocalModelError
from teaching_assistant.web import ask, workspace


def model_call(name, args):
    return {"role": "assistant", "tool_calls": [
        {"id": "schedule", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}},
    ]}


class ScheduleChatTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(DATA_DIR, {"db", "analytics"})

    def test_workspace_and_next_lesson_share_the_selected_reference_time(self):
        for day in [DEMO_DAY, "2027-01-01"]:
            with self.subTest(day=day), patch.object(self.catalog, "get_next_lesson", wraps=self.catalog.get_next_lesson) as lookup:
                state = workspace(self.catalog, day)
                self.assertEqual(state["now"], f"{day}T08:00:00+09:00")
                ask(self.catalog, {"question": "Какая ближайшая пара?", "day": day})
                lookup.assert_called_once_with(after=state["now"])

    def test_today_tomorrow_calendar_week_and_next(self):
        for question, tool, expected, absent in [
            ("Что у меня сегодня?", "get_schedule", ["02.12.2026", "ИС-21", "ПИ-22"], ["Агрегация"]),
            ("Есть ли пары завтра?", "get_schedule", ["03.12.2026", "Занятий в расписании нет"], ["SQL JOIN"]),
            ("Расписание на неделю по базам данных", "get_schedule", ["30.11.2026", "06.12.2026", "Агрегация"], ["ПИ-22"]),
            ("Какие занятия на следующей неделе?", "get_schedule", ["07.12.2026", "13.12.2026"], ["SQL JOIN"]),
            ("Какая ближайшая пара сегодня у ПИ-22?", "get_next_lesson", ["11:00", "ПИ-22", "Б-204"], ["ИС-21"]),
            ("Ближайшее занятие по курсу Физика?", "get_next_lesson", ["Занятий в расписании нет"], ["SQL JOIN"]),
        ]:
            with self.subTest(question=question):
                result = ask(self.catalog, {"question": question})
                self.assertEqual([row["tool"] for row in result["trace"]], [tool])
                for word in expected:
                    self.assertIn(word, result["answer"])
                for word in absent:
                    self.assertNotIn(word, result["answer"])
        result = ask(self.catalog, {"question": "Какая следующая пара?", "day": "2026-12-03"})
        self.assertIn("04.12.2026 14:00", result["answer"])

    def test_next_lesson_includes_equal_start_and_has_no_week_horizon(self):
        catalog = Catalog(DATA_DIR, {"db"})
        for after, expected in [
            ("2026-09-01T00:00:00Z", ["2026-12-02T09:00:00+09:00"]),
            ("2026-12-02T00:00:00Z", ["2026-12-02T09:00:00+09:00"]),
            ("2026-12-02T00:00:00.000001Z", ["2026-12-04T14:00:00+09:00"]),
            ("2026-12-31T23:00:00-05:00", []),
        ]:
            with self.subTest(after=after):
                self.assertEqual([row["start"] for row in catalog.get_next_lesson(after=after)], expected)
        self.assertEqual(catalog.get_next_lesson(after="2026-12-01T00:00:00Z", course_id="analytics"), [])
        self.assertEqual(catalog.get_schedule(day=DEMO_DAY, days=7, course_id="analytics"), [])
        with self.assertRaises(ValueError):
            catalog.get_next_lesson(after="2026-12-02T08:00")
        for days in (True, 2, "7"):
            with self.subTest(days=days), self.assertRaises(ValueError):
                catalog.get_schedule(day=DEMO_DAY, days=days)
        with self.assertRaises(ValueError):
            catalog.get_schedule(day="9999-12-31", days=7)

    def test_nearest_tie_offers_actual_choices_in_both_modes(self):
        first, second = self.catalog.get_schedule(day=DEMO_DAY)
        second = {**second, "start": first["start"], "end": first["end"]}
        model = LocalModel("test")
        call = model_call("get_next_lesson", {"after": "2026-12-02T08:00:00+09:00"})
        with patch.object(self.catalog, "_load", return_value=[second, first]), patch.object(model, "complete", return_value=call):
            for selected in (None, model):
                with self.subTest(selected=selected):
                    result = ask(self.catalog, {"question": "Какая следующая пара?"}, selected)
                    self.assertCountEqual(result["choices"], ["ПИ-22", "ИС-21"])
                    for label in ("А-305", "Б-204", "Анализ данных", "Базы данных"):
                        self.assertIn(label, result["answer"])
            narrowed = ask(self.catalog, {"question": "Какая следующая пара?", "group": "ИС-21"})
            self.assertEqual(narrowed["choices"], [])
            self.assertNotIn("ПИ-22", narrowed["answer"])

    def test_local_schedule_renders_catalog_fields_without_another_completion(self):
        model = LocalModel("test")
        for question, name, args, expected in [
            ("Расписание на неделю", "get_schedule", {"day": "2026-11-30", "days": 7},
             ["02.12.2026 09:00–10:30 · Базы данных, ИС-21\nSQL JOIN · практика · аудитория А-305",
              "02.12.2026 11:00–12:30 · Анализ данных, ПИ-22\nSQL JOIN · практика · аудитория Б-204",
              "04.12.2026 14:00–15:30 · Базы данных, ИС-21\nАгрегация · практика · аудитория А-305"]),
            ("Какая ближайшая пара?", "get_next_lesson", {"after": "2026-12-02T08:00:00+09:00"},
             ["02.12.2026 09:00–10:30 · Базы данных, ИС-21\nSQL JOIN · практика · аудитория А-305"]),
        ]:
            with self.subTest(question=question), patch.object(model, "complete", return_value=model_call(name, args)) as complete:
                payload = {"question": question, "history": [{"role": "user", "content": "Материалы за 2030-12-21?"}]}
                result = ask(self.catalog, payload, model)
                complete.assert_called_once()
                messages, schemas = complete.call_args.args
                self.assertEqual([tool["function"]["name"] for tool in schemas], [name])
                schema = schemas[0]["function"]["parameters"]
                self.assertEqual(schema["required"], list(args))
                self.assertFalse(schema["additionalProperties"])
                self.assertEqual({key: value["enum"] for key, value in schema["properties"].items()},
                                 {key: [value] for key, value in args.items()})
                prompt = json.dumps(messages, ensure_ascii=False)
                for unrelated in ("2030-12-21", "2027-01-10", "search_course"):
                    self.assertNotIn(unrelated, prompt)
                if name == "get_schedule":
                    self.assertNotIn(DEMO_DAY, prompt)
                    self.assertIn("2026-11-30", messages[-1]["content"])
                self.assertEqual([step["tool"] for step in result["trace"]], [name])
                self.assertIn("Якутск", result["answer"])
                for row in expected:
                    self.assertIn(row, result["answer"])

    def test_local_week_rejects_another_period_or_filter(self):
        model = LocalModel("test")
        question = {"question": "Расписание на неделю по анализу данных"}
        for args in [{"day": DEMO_DAY}, {"day": "2026-11-30", "days": 7}]:
            with self.subTest(args=args), patch.object(model, "complete", return_value=model_call("get_schedule", args)):
                with self.assertRaises(LocalModelError):
                    ask(self.catalog, question, model)
