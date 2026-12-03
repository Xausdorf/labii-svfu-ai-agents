import json
import unittest
from datetime import date, datetime
from unittest.mock import Mock, patch

from teaching_assistant.calendar_agent import calendar_mutation
from teaching_assistant.calendar_dates import CalendarDateQuestion
from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR
from teaching_assistant.local_model import LocalModelError
from teaching_assistant.schedule_chat import schedule_call
from read_model_fixture import ReadModel
from teaching_assistant.web import ask


class CalendarAgentTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 1)
        self.catalog = Catalog(DATA_DIR, {"analytics", "db"})
        rows = self.catalog._load("schedule.json")
        for index, row in enumerate(rows):
            row.update(id=f"catalog:{index + 1}", revision=0)
        loader = patch.object(self.catalog, "_load", return_value=rows)
        loader.start()
        self.addCleanup(loader.stop)
        self.model = Mock()
        def propose_change(messages, tools):
            function = tools[0]["function"]
            fixed = {field: prop["enum"][0] for field, prop in function["parameters"]["properties"].items()
                     if "enum" in prop}
            return {"tool_calls": [{"function": {"name": function["name"], "arguments": json.dumps(fixed)}}]}
        self.model.complete.side_effect = propose_change

    def propose(self, text, **kwargs):
        kwargs.setdefault("model", self.model)
        return calendar_mutation(text, self.day, self.catalog, **kwargs)

    def test_named_date_reference_and_weekday(self):
        for label, expected in (
            ("2 декабря", "2026-12-02"), ("02.01.2027", "2027-01-02"), ("2027-01-02", "2027-01-02"),
            ("следующую среду", "2026-12-09"), ("вчера", "2026-11-30"), ("послезавтра", "2026-12-03"),
            ("пятницу", "2026-12-04"), ("через 7 дней", "2026-12-08"), ("пятницу следующей недели", "2026-12-11"),
        ):
            with self.subTest(label=label):
                call = schedule_call("Расписание на " + label, self.day, None, self.catalog)
                self.assertEqual(call.name, "get_schedule")
                self.assertEqual(call.arguments["day"], expected)

    def test_read_ambiguous_dates_prompt_then_use_new_date_and_original_group(self):
        previous = "Покажи расписание у ИС-21 на 2 или 3 декабря"
        for phrase in (previous, "Расписание на 31 февраля", "Расписание на 02/03/26", "Расписание на 2-е",
                       "Расписание на 2 декабря или 4 декабря"):
            with self.subTest(phrase=phrase), self.assertRaises(CalendarDateQuestion):
                schedule_call(phrase, self.day, None, self.catalog)
        response = ask(self.catalog, {"question": previous, "day": self.day.isoformat()})
        history = [{"role": "user", "content": previous}, {"role": "assistant", "content": response["answer"]}]
        result = ask(self.catalog, {"question": "2 декабря", "day": self.day.isoformat(), "history": history}, ReadModel())
        self.assertIn("02.12.2026", result["answer"])
        self.assertIn("ИС-21", result["answer"])
        self.assertNotIn("ПИ-22", result["answer"])

    def test_move_and_delete_match_real_revisions(self):
        result = self.propose("Перенеси завтрашнюю пару с ИС-21 на 14:00")
        change, = result["calendarChanges"]
        self.assertEqual(change["action"], "update")
        self.assertEqual((change["lesson"]["id"], change["lesson"]["revision"]), ("catalog:1", 0))
        self.assertEqual(change["before"]["start"], "2026-12-02T09:00:00+09:00")
        self.assertEqual(change["lesson"]["end"], "2026-12-02T15:30:00+09:00")
        now = datetime.fromisoformat("2026-12-02T10:40:00+09:00")
        change, = calendar_mutation("Отмени ближайшую пару по базам данных", now.date(),
                                    self.catalog, self.model, now=now)["calendarChanges"]
        self.assertEqual((change["action"], change["lesson"]["id"]), ("delete", "catalog:3"))

    def test_calendar_cannot_report_a_tool_proposal_without_a_model(self):
        with self.assertRaisesRegex(LocalModelError, "подключите языковую модель"):
            self.propose("Перенеси завтрашнюю пару с ИС-21 на 14:00", model=None)

    def test_clarifies_before_deleting_and_preserves_move_destination_across_replies(self):
        for question, action in (("Удали пару", "delete"), ("Перенеси пару на 14:00", "update")):
            with self.subTest(action=action):
                history = []
                for utterance in (question, "2 декабря"):
                    result = self.propose(utterance, history=history)
                    self.assertTrue(result["calendarClarification"])
                    self.assertNotIn("calendarChanges", result)
                    history += [{"role": "user", "content": utterance}, {"role": "assistant", "content": result["answer"]}]
                change, = self.propose("у ПИ-22", history=history)["calendarChanges"]
                self.assertEqual((change["action"], change["lesson"]["id"]), (action, "catalog:2"))
                if action == "update":
                    self.assertEqual(change["lesson"]["start"], "2026-12-02T14:00:00+09:00")
                self.assertIsNone(self.propose("не надо", history=history))

    def test_creation_does_not_invent_times_or_course(self):
        history = []
        for utterance in ("Добавь пару", "3 декабря", "10:00–11:30"):
            answer = self.propose(utterance, history=history)
            self.assertTrue(answer["calendarClarification"])
            self.assertNotIn("calendarChanges", answer)
            history += [{"role": "user", "content": utterance}, {"role": "assistant", "content": answer["answer"]}]
        lesson = self.propose("Физика", history=history)["calendarChanges"][0]["lesson"]
        self.assertEqual(lesson["course"], "Физика")
        self.assertEqual(lesson["start"], "2026-12-03T10:00:00+09:00")

    def test_model_tool_arguments_are_constrained_to_grounded_target(self):
        model = Mock()
        def respond(_, tools):
            function = tools[0]["function"]
            self.assertEqual(function["name"], "propose_calendar_update")
            args = {key: prop["enum"][0] for key, prop in function["parameters"]["properties"].items()}
            return {"tool_calls": [{"function": {"name": function["name"], "arguments": json.dumps(args)}}]}
        model.complete.side_effect = respond
        answer = self.propose("Перенеси пару ПИ-22 2 декабря на 3 декабря в 14:00", model=model)
        self.assertEqual(answer["calendarChanges"][0]["lesson"]["id"], "catalog:2")
        model.complete.assert_called_once()
        model.complete.side_effect = None
        model.complete.return_value = {"tool_calls": [{"function": {"name": "propose_calendar_delete",
                                                                    "arguments": '{"lesson_id":"catalog:99"}'}}]}
        with self.assertRaises(LocalModelError):
            self.propose("Удали пару ИС-21 2 декабря", model=model)

    def test_descriptive_references_and_nonexistent_course_do_not_offer_a_change(self):
        for phrase in ("Создай презентацию о расписании", "Как удалить пару?", "Не удали пару завтра"):
            self.assertIsNone(self.propose(phrase))
        self.assertNotIn("calendarChanges", self.propose("Отмени лекцию по физике 4 декабря"))
        for phrase in ("Удали все пары за неделю", "Перенеси пару 2 декабря на 14:00 и отмени другую"):
            self.assertIn("одного занятия", self.propose(phrase)["answer"])
        moved, = self.propose("Можно передвинуть завтрашнюю пару с ИС-21 на 14:00?")["calendarChanges"]
        self.assertEqual(moved["action"], "update")
