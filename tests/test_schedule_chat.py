import unittest
from unittest.mock import patch

from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.local_model import LocalModel, LocalModelError
from teaching_assistant.web import ask, workspace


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

    def test_schedule_resolves_day_of_month_against_the_selected_date(self):
        for question, selected, expected in (
            ("Какие пары есть 9-го?", "2026-12-02", "09.12.2026"),
            ("Какие пары у меня 9‑го?", "2027-01-03", "09.01.2027"),
            ("Какие пары есть 9-го ноября?", "2026-12-02", "09.11.2026"),
            ("Какие пары есть 9-го для студентов 2-го курса?", "2026-12-02", "09.12.2026"),
        ):
            with self.subTest(question=question, selected=selected):
                result = ask(self.catalog, {"question": question, "day": selected})
                self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
                self.assertIn(f"Расписание на {expected}", result["answer"])
                self.assertIn("Занятий в расписании нет", result["answer"])

    def test_schedule_asks_about_invalid_or_ambiguous_day_of_month(self):
        for question in (
            "Какие пары будут 30-го?",
            "Какие пары есть 109-го?",
            "Какие пары есть 9-го или 10-го?",
            "Какие пары есть 9-го или 10-е?",
            "Какие пары есть в среду 9-го следующего месяца?",
        ):
            with self.subTest(question=question):
                result = ask(self.catalog, {"question": question, "day": "2027-02-02"})
                self.assertTrue(result.get("calendarClarification"))
                self.assertEqual(result["trace"], [])

    def test_schedule_does_not_read_a_course_year_as_a_date(self):
        result = ask(self.catalog, {"question": "Какие пары есть для студентов 9-го курса?", "day": "2026-12-02"})
        self.assertIn("Расписание на 02.12.2026", result["answer"])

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
        with patch.object(self.catalog, "_load", return_value=[second, first]), patch.object(
            model, "complete", side_effect=LocalModelError("Модель недоступна.")
        ):
            for selected in (None, model):
                with self.subTest(selected=selected):
                    result = ask(self.catalog, {"question": "Какая следующая пара?"}, selected)
                    self.assertCountEqual(result["choices"], ["ПИ-22", "ИС-21"])
                    for label in ("А-305", "Б-204", "Анализ данных", "Базы данных"):
                        self.assertIn(label, result["answer"])
            narrowed = ask(self.catalog, {"question": "Какая следующая пара?", "group": "ИС-21"})
            self.assertEqual(narrowed["choices"], [])
            self.assertNotIn("ПИ-22", narrowed["answer"])

    def test_schedule_includes_only_the_groups_explicitly_listed_in_chat(self):
        first, second = self.catalog.get_schedule(day=DEMO_DAY)
        third = {**first, "group": "ИБ-19", "start": "2026-12-02T08:20:00+09:00"}
        model = LocalModel("test")
        for selected in (None, model):
            with self.subTest(model=selected), patch.object(
                self.catalog, "_load", return_value=[third, first, second]
            ), patch.object(model, "complete", side_effect=AssertionError("Schedule should not need a model")):
                result = ask(self.catalog, {
                    "question": "Покажи расписание только для ИС-21 и пи‑22.",
                    "group": "ИБ-19",
                }, selected)
                self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
                self.assertIn("09:00", result["answer"])
                self.assertIn("11:00", result["answer"])
                self.assertNotIn("ИБ-19", result["answer"])

                nearest = ask(self.catalog, {"question": "Какая ближайшая пара у ИС-21 и ПИ-22?"}, selected)
                self.assertEqual([event["tool"] for event in nearest["trace"]], ["get_next_lesson"])
                self.assertIn("09:00", nearest["answer"])
                self.assertNotIn("11:00", nearest["answer"])
                self.assertNotIn("ИБ-19", nearest["answer"])

                excluded = ask(self.catalog, {"question": "Какие пары у ИС-21, не ПИ-22?"}, selected)
                self.assertIn("ИС-21", excluded["answer"])
                self.assertNotIn("ПИ-22", excluded["answer"])

    def test_schedule_renders_catalog_fields_when_model_is_unavailable(self):
        model = LocalModel("test")
        for question, name, expected in [
            ("Расписание на неделю", "get_schedule",
             ["02.12.2026 09:00–10:30 · Базы данных, ИС-21\nSQL JOIN · практика · аудитория А-305",
              "02.12.2026 11:00–12:30 · Анализ данных, ПИ-22\nSQL JOIN · практика · аудитория Б-204",
              "04.12.2026 14:00–15:30 · Базы данных, ИС-21\nАгрегация · практика · аудитория А-305"]),
            ("Какая ближайшая пара?", "get_next_lesson",
             ["02.12.2026 09:00–10:30 · Базы данных, ИС-21\nSQL JOIN · практика · аудитория А-305"]),
        ]:
            with self.subTest(question=question), patch.object(
                model, "complete", side_effect=LocalModelError("Модель недоступна.")
            ) as complete:
                payload = {"question": question, "history": [{"role": "user", "content": "Материалы за 2030-12-21?"}]}
                result = ask(self.catalog, payload, model)
                complete.assert_not_called()
                self.assertEqual([step["tool"] for step in result["trace"]], [name])
                self.assertIn("Якутск", result["answer"])
                for row in expected:
                    self.assertIn(row, result["answer"])

    def test_seven_days_start_at_the_requested_date(self):
        for question, period, expected, absent in [
            ("Покажи расписание на ближайшие семь дней, начиная с сегодняшнего.",
             "02.12.2026 — 08.12.2026", "04.12.2026 14:00", None),
            ("Какие у меня пары на 7 дней с 4 декабря?",
             "04.12.2026 — 10.12.2026", "04.12.2026 14:00", "09:00"),
            ("Расписание на следующие 7 дней по анализу данных",
             "02.12.2026 — 08.12.2026", "02.12.2026 11:00", "ИС-21"),
            ("Какие ближайшие пары на 7 дней?",
             "02.12.2026 — 08.12.2026", "04.12.2026 14:00", None),
            ("Расписание на ближайшие семь дней по физике",
             "02.12.2026 — 08.12.2026", "Занятий в расписании нет", "Агрегация"),
            ("Покажи расписание за ближайшие 7 дней",
             "02.12.2026 — 08.12.2026", "04.12.2026 14:00", None),
            ("Расписание через 7 дней", "09.12.2026", "Занятий в расписании нет", "10.12.2026"),
        ]:
            with self.subTest(question=question):
                result = ask(self.catalog, {"question": question})
                self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
                self.assertIn(period, result["answer"])
                self.assertIn(expected, result["answer"])
                if absent:
                    self.assertNotIn(absent, result["answer"])
