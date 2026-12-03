import unittest
from datetime import date, datetime
from unittest.mock import patch

from read_model_fixture import ReadModel
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.local_model import LocalModel, LocalModelError
from teaching_assistant.schedule_chat import schedule_call
from teaching_assistant.web import ask, workspace


class ScheduleChatTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(DATA_DIR, {"db", "analytics"})

    def ask(self, payload, model=None):
        return ask(self.catalog, payload, model or ReadModel())

    def test_workspace_and_next_lesson_share_the_selected_reference_time(self):
        for day in [DEMO_DAY, "2027-01-01"]:
            with self.subTest(day=day), patch.object(self.catalog, "get_next_lesson", wraps=self.catalog.get_next_lesson) as lookup:
                state = workspace(self.catalog, day)
                self.assertEqual(state["now"], f"{day}T08:00:00+09:00")
                self.ask({"question": "Какая ближайшая пара?", "day": day})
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
                result = self.ask({"question": question})
                self.assertEqual([row["tool"] for row in result["trace"]], [tool])
                for word in expected:
                    self.assertIn(word, result["answer"])
                for word in absent:
                    self.assertNotIn(word, result["answer"])
        result = self.ask({"question": "Какая следующая пара?", "day": "2026-12-03"})
        self.assertIn("04.12.2026 14:00", result["answer"])

    def test_schedule_resolves_day_of_month_against_the_selected_date(self):
        for question, selected, expected in (
            ("Какие пары есть 9-го?", "2026-12-02", "09.12.2026"),
            ("Какие пары у меня 9‑го?", "2027-01-03", "09.01.2027"),
            ("Какие пары есть 9-го ноября?", "2026-12-02", "09.11.2026"),
            ("Какие пары есть 9-го для студентов 2-го курса?", "2026-12-02", "09.12.2026"),
        ):
            with self.subTest(question=question, selected=selected):
                result = self.ask({"question": question, "day": selected})
                self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
                self.assertIn(f"Расписание на {expected}", result["answer"])
                self.assertIn("Занятий в расписании нет", result["answer"])

    def test_explicit_ranges_filter_each_row_before_describing_the_schedule(self):
        for expression in ("со 2 по 4 декабря", "2–4 декабря.", "с 2026-12-02 по 2026-12-04",
                           "с 02.12. по 04.12.2026"):
            with self.subTest(expression=expression):
                result = self.ask({"question": "Покажи расписание по базам данных для ИС-21 " + expression})
                self.assertIn("02.12.2026 — 04.12.2026", result["answer"])
                self.assertIn("Агрегация", result["answer"])
                self.assertNotIn("ПИ-22", result["answer"])
        for expression, expected in (("с 30 декабря по 2 января 2027", ("2026-12-30", 4)),
                                     ("за декабрь", ("2026-12-01", 31)), ("на следующий месяц", ("2027-01-01", 31)),
                                     ("с сегодня по завтра", ("2026-12-02", 2))):
            with self.subTest(expression=expression):
                lookup = schedule_call("Расписание " + expression, date(2026, 12, 2), None, self.catalog)
                self.assertEqual(lookup.arguments, dict(day=expected[0], days=expected[1]))
        for invalid in ("с 4 декабря по 2 декабря", "с 1 января 2026 по 1 января 2028"):
            self.assertTrue(self.ask({"question": "Расписание " + invalid})["calendarClarification"])

    def test_nearest_lesson_within_a_day_or_range_cannot_select_a_later_date(self):
        for period in ("сегодня", "завтра", "с 1 по 3 декабря"):
            selected = "2026-12-02" if period == "завтра" else "2026-12-03"
            group = "ИС-21" if period != "с 1 по 3 декабря" else "НЕ-01"
            with self.subTest(period=period):
                result = self.ask({"question": f"Какая ближайшая пара {period} у {group}?", "day": selected})
                self.assertIn("Занятий в расписании нет", result["answer"])
                self.assertNotIn("04.12.2026", result["answer"])
                self.assertNotIn("scheduleLesson", result)
        next_day = self.ask({"question": "Какая ближайшая пара завтра у ИС-21?", "day": "2026-12-03"})
        self.assertIn("04.12.2026 14:00", next_day["answer"])
        unbounded = self.ask({"question": "Какая ближайшая пара у ИС-21?", "day": "2026-12-03"})
        self.assertIn("04.12.2026 14:00", unbounded["answer"])

    def test_schedule_asks_about_invalid_or_ambiguous_day_of_month(self):
        for question in (
            "Какие пары будут 30-го?",
            "Какие пары есть 109-го?",
            "Какие пары есть 9-го или 10-го?",
            "Какие пары есть 9-го или 10-е?",
            "Какие пары есть в среду 9-го следующего месяца?",
        ):
            with self.subTest(question=question):
                result = self.ask({"question": question, "day": "2027-02-02"})
                self.assertTrue(result.get("calendarClarification"))
                self.assertEqual(result["trace"], [])

    def test_schedule_does_not_read_a_course_year_as_a_date(self):
        result = self.ask({"question": "Какие пары есть для студентов 9-го курса?", "day": "2026-12-02"})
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
        for days in (True, 0, 367, "7"):
            with self.subTest(days=days), self.assertRaises(ValueError):
                catalog.get_schedule(day=DEMO_DAY, days=days)
        with self.assertRaises(ValueError):
            catalog.get_schedule(day="9999-12-31", days=7)

    def test_explicit_clock_and_timezone_control_the_next_lesson_lookup(self):
        for expression, expected in (
            ("после 10:45 по Якутску", "02.12.2026 11:00"),
            ("не раньше 11:00", "02.12.2026 11:00"),
            ("после 11:00", "04.12.2026 14:00"),
            ("после 11", "04.12.2026 14:00"),
            ("после 12 для ИС-21", "04.12.2026 14:00"),
            ("для ИС-21 после 12", "04.12.2026 14:00"),
            ("не раньше 11 часов", "02.12.2026 11:00"),
            ("после 04:45 UTC+3", "02.12.2026 11:00"),
            ("начиная с 05:00 МСК", "02.12.2026 11:00"),
            ("после 01:45 UTC", "02.12.2026 11:00"),
            ("1 декабря после 23:59 по Москве", "02.12.2026 09:00"),
            ("после 10:45 по базам данных", "04.12.2026 14:00"),
        ):
            with self.subTest(expression=expression):
                reply = self.ask({"question": "Какая ближайшая пара " + expression + "?"})
                self.assertIn(expected, reply["answer"].split("\n\n")[1])
        for clock in ("26:10", "10:61", "09:3", "08:00 или после 16:00", "08:00 или 16:00", "09:00 по Берлину"):
            with self.subTest(clock=clock):
                reply = self.ask({"question": f"Какая ближайшая пара после {clock}?"})
                self.assertTrue(reply.get("calendarClarification"))
                self.assertEqual(reply["trace"], [])

    def test_explicit_course_does_not_hide_an_unknown_timezone(self):
        for expression in ("по базам данных после 09:00 по Берлину",
                           "после 09:00 по Берлину по курсу «Базы данных»"):
            with self.subTest(expression=expression):
                reply = self.ask({"question": "Какая ближайшая пара " + expression + "?"})
                self.assertTrue(reply.get("calendarClarification"), reply)
                self.assertIn("часовой пояс", reply["answer"])
                self.assertEqual(reply["trace"], [])

    def test_spoken_hours_before_and_after_the_date(self):
        first = date(2026, 12, 1)
        for expression, expected in (("после 10 завтра", "10:00"), ("завтра после 10", "10:00"),
                                     ("после 10 утра завтра", "10:00"), ("после 2 часов дня в среду", "14:00"),
                                     ("после 7:15 вечера завтра", "19:15"), ("после 12 ночи завтра", "00:00")):
            with self.subTest(expression=expression):
                call = schedule_call("Какая ближайшая пара " + expression + "?", first, None, self.catalog)
                self.assertEqual(call.arguments["after"], "2026-12-02T" + expected + ":00.000001+09:00")
        for choice in ("после 10 или 11 часов", "после 10:45 либо в 11"):
            result = self.ask({"question": "Какая ближайшая пара завтра " + choice + "?"})
            self.assertTrue(result.get("calendarClarification"), result)
            self.assertEqual(result["trace"], [])

    def test_bare_time_resolves_a_clarification_without_reusing_the_two_old_cutoffs(self):
        question = "Какая ближайшая пара после 09:00 или после 16:00?"
        clarify = self.ask({"question": question})
        history = [{"role": "user", "content": question}, {"role": "assistant", "content": clarify["answer"]}]
        reply = self.ask({"question": "10:45", "history": history})
        self.assertIn("ПИ-22", reply["answer"])
        self.assertEqual([step["tool"] for step in reply["trace"]], ["get_next_lesson"])

    def test_explicit_today_in_moscow_when_yakutsk_already_entered_tomorrow(self):
        night = datetime.fromisoformat("2026-12-03T02:30:00+09:00")
        call = schedule_call("Какая ближайшая пара сегодня после 21:00 по Москве?", night.date(), None,
                             self.catalog, now=night)
        self.assertEqual(call.arguments["after"], "2026-12-03T03:00:00.000001+09:00")

    def test_time_only_refinement_keeps_lookup_date_group_and_timezone(self):
        history = []
        selected = date.fromisoformat(DEMO_DAY)
        for question, cutoff in (
            ("Какая ближайшая пара для ПИ-22 после 23:59 по Москве 1 декабря?", "2026-12-02T05:59"),
            ("А если после 23:45?", "2026-12-02T05:45"),
            ("А если после 04:45 по Якутску?", "2026-12-01T04:45"),
        ):
            call = schedule_call(question, selected, None, self.catalog, history=history)
            self.assertEqual(call.arguments, {"after": cutoff + ":00.000001+09:00", "group": "ПИ-22"})
            reply = self.ask({"question": question, "history": history})
            self.assertIn("ПИ-22", reply["answer"])
            self.assertIn("11:00", reply["answer"])
            history += [{"role": "user", "content": question}, {"role": "assistant", "content": reply["answer"]}]
        unrelated = history[:2] + [{"role": "user", "content": "Как написать рецензию?"},
                                   {"role": "assistant", "content": "Опишите сильные стороны работы."}]
        self.assertIsNone(schedule_call("А если после 12:45?", date.fromisoformat(DEMO_DAY), None, self.catalog,
                                        history=unrelated))

    def test_nearest_tie_offers_actual_choices(self):
        first, second = self.catalog.get_schedule(day=DEMO_DAY)
        second = {**second, "start": first["start"], "end": first["end"]}
        with patch.object(self.catalog, "_load", return_value=[second, first]):
            result = self.ask({"question": "Какая следующая пара?"})
            self.assertCountEqual(result["choices"], ["ПИ-22", "ИС-21"])
            for label in ("А-305", "Б-204", "Анализ данных", "Базы данных"):
                self.assertIn(label, result["answer"])
            narrowed = self.ask({"question": "Какая следующая пара?", "group": "ИС-21"})
            self.assertEqual(narrowed["choices"], [])
            self.assertNotIn("ПИ-22", narrowed["answer"])

    def test_schedule_includes_only_the_groups_explicitly_listed_in_chat(self):
        first, second = self.catalog.get_schedule(day=DEMO_DAY)
        third = {**first, "group": "ИБ-19", "start": "2026-12-02T08:20:00+09:00"}
        with patch.object(self.catalog, "_load", return_value=[third, first, second]):
            result = self.ask({
                "question": "Покажи расписание только для ИС-21 и пи‑22.",
                "group": "ИБ-19",
            })
            self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
            self.assertIn("09:00", result["answer"])
            self.assertIn("11:00", result["answer"])
            self.assertNotIn("ИБ-19", result["answer"])

            nearest = self.ask({"question": "Какая ближайшая пара у ИС-21 и ПИ-22?"})
            self.assertEqual([event["tool"] for event in nearest["trace"]], ["get_next_lesson"])
            self.assertIn("09:00", nearest["answer"])
            self.assertNotIn("11:00", nearest["answer"])
            self.assertNotIn("ИБ-19", nearest["answer"])

            excluded = self.ask({"question": "Какие пары у ИС-21, не ПИ-22?"})
            self.assertIn("ИС-21", excluded["answer"])
            self.assertNotIn("ПИ-22", excluded["answer"])

    def test_unavailable_model_cannot_supply_a_schedule_answer(self):
        model = LocalModel("test")
        with patch.object(model, "complete", side_effect=LocalModelError("Модель недоступна.")) as complete:
            with self.assertRaises(LocalModelError):
                self.ask({"question": "Какая ближайшая пара?"}, model)
            complete.assert_called_once()
        with self.assertRaises(LocalModelError):
            ask(self.catalog, {"question": "Какая ближайшая пара?"})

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
                result = self.ask({"question": question})
                self.assertEqual([event["tool"] for event in result["trace"]], ["get_schedule"])
                self.assertIn(period, result["answer"])
                self.assertIn(expected, result["answer"])
                if absent:
                    self.assertNotIn(absent, result["answer"])
