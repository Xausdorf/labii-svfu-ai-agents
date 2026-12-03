import base64
import json
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from teaching_assistant.account_errors import AccountError
from teaching_assistant.chat_attachments import ChatAttachments
from teaching_assistant.document_chat import DocumentTools, discuss_attachment, pasted_table
from teaching_assistant.web import Handler


def call(name, **args):
    return {"role": "assistant", "tool_calls": [{"id": "test-call", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}


class DocumentChatTests(unittest.TestCase):
    rows = [
        ["Общий поток", 1, ["Дата", "Время", "Предмет", "Преподаватель"]],
        ["Общий поток", 2, ["17.03.2027", "11:30–13:00", "Керамика", "Усова О. В."]],
        ["Общий поток", 3, ["18.03.2027", "08:40–10:10", "Теория цвета", "Соколов Ю. С."]],
    ]

    def setUp(self):
        self.store = ChatAttachments()
        self.scope = ("session", "profile", str(uuid4()))
        self.key, self.doc = self.store.put(self.scope, "Потоки.xlsx", self.rows)
        self.model = Mock()

    def discuss(self, question, profile_name="Ольга Усова"):
        result = discuss_attachment(self.doc, question, profile_name, self.model, "2027-03-01")
        if result is not None:
            self.doc.remember(question, result["answer"])
        return result

    def test_summary_request_is_not_an_import_and_topic_change_returns_to_normal_chat(self):
        self.model.complete.return_value = {"content": "В файле две дисциплины."}
        self.assertFalse(self.discuss("Что в таблице?")["calendarChanges"])
        self.model.complete.return_value = call("continue_chat")
        self.assertIsNone(self.discuss("Какая у меня пара завтра по календарю?"))

    def test_calendar_keeps_profile_name_on_server_and_checks_all_rows_without_a_name_prompt(self):
        self.model.complete.return_value = call("preview_teacher_timetable")
        result = self.discuss("Выдели мои пары и подготовь их к добавлению")
        self.assertEqual([x["lesson"]["course"] for x in result["calendarChanges"]], ["Керамика"])
        messages = self.model.complete.call_args.args[0]
        self.assertNotIn("Ольга Усова", json.dumps(messages, ensure_ascii=False))
        initial = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.assertTrue(initial["profile_has_teacher"])
        self.assertNotIn("profile_match_lines", initial)
        source = DocumentTools(self.rows, "Ольга Усова", [])
        self.assertEqual(source.read(match_profile=True)["profile_match_lines"], [1])
        self.assertEqual([e["tool"] for e in result["trace"]], ["preview_teacher_timetable"])

    def test_unknown_profile_and_followup_with_name_given_by_user(self):
        self.model.complete.return_value = call("preview_teacher_timetable", teacher="Усова О. В.")
        initial = self.discuss("Разнеси мои пары", "Гость")
        self.assertFalse(initial["calendarChanges"])
        self.assertIn("имя", initial["answer"])
        result = self.discuss("Ведомости подписаны Усова Ольга Васильевна.", "Гость")
        self.assertEqual(result["calendarChanges"][0]["lesson"]["course"], "Керамика")

    def test_arbitrary_layout_personal_source_followup_supplies_missing_dates(self):
        rows = [["Письмо", 1, ["среда", "Поток В"]], ["Письмо", 2, ["09:00 — 10:30"]],
                ["Письмо", 3, ["Этнография"]]]
        _, self.doc = self.store.put(self.scope, "Письмо.txt", rows)
        prompt = "Это моё личное расписание. Перенеси его в календарь."
        self.model.complete.return_value = {"content": "На какие даты приходится этот поток?"}
        self.assertFalse(self.discuss(prompt)["calendarChanges"])
        self.model.complete.return_value = call("preview_timetable_entries",
            personal_statement="Это моё личное расписание", entries=[
                {"lines": [0, 1, 2], "weekday": "среда", "course": "Этнография", "start": "09:00", "end": "10:30",
                 "from": "01.03.2027", "until": "10.03.2027", "group": "Поток В"}])
        res = self.discuss("С 01.03.2027 до 10.03.2027.")
        self.assertEqual([x["lesson"]["start"][:10] for x in res["calendarChanges"]], ["2027-03-03", "2027-03-10"])

    def test_unrelated_teacher_rows_and_invented_times_cannot_produce_a_change(self):
        source = DocumentTools(self.rows, "Ольга Усова", ["Это мой файл"])
        entry = {"lines": [1], "teacher": "Усова О. В.", "course": "Керамика",
                 "date": "17.03.2027", "start": "01:25", "end": "13:00"}
        self.assertIn("issue", source.entries([entry]))
        entry.update(lines=[1, 2], start="11:30", course="Теория цвета")
        self.assertIn("issue", source.entries([entry], personal_statement="Это мой файл"))
        entry.update(lines=[200])
        with self.assertRaises(ValueError):
            source.entries([entry])

    def test_selected_course_and_adjacent_periods_with_a_shared_date_heading(self):
        source = DocumentTools(self.rows, "Ольга Усова", [])
        self.assertIn("issue", source.for_teacher(course="Теория цвета"))
        raw = [["Записка", 1, ["15 марта 2027"]],
               ["Записка", 2, ["12:00–13:30", "Архитектура"]],
               ["Записка", 3, ["14:00–15:30", "Перспектива"]]]
        source = DocumentTools(raw, "", ["Это моё расписание"])
        entries = [{"lines": [0, 1, 2], "course": row[2][1], "kind": "лекция", "topic": "15 марта 2027"}
                   for row in raw[1:]]
        result = source.entries(entries, personal_statement="Это моё расписание")
        classes = [item["lesson"] for item in result["calendarChanges"]]
        self.assertEqual([x["start"] for x in classes], ["2027-03-15T12:00:00+09:00", "2027-03-15T14:00:00+09:00"])
        self.assertTrue(all(not x["kind"] and not x["topic"] for x in classes))

    def test_pasted_table_leaves_the_instruction_outside_the_document(self):
        table = "Проверь мои пары\nДата;Время;Предмет;Преподаватель\n17.03.2027;11:30–13:00;Керамика;Усова О. В."
        question, rows = pasted_table(table)
        self.assertEqual(question, "Проверь мои пары")
        self.assertEqual(DocumentTools(rows, "Ольга Усова", []).for_teacher()["calendarChanges"][0]["lesson"]["course"],
                         "Керамика")
        self.assertIsNone(pasted_table("Что сдавать?\nИ когда?"))
        prompt = "Это моё расписание. Внеси занятия\nНеделя. 15 марта 2027\nПонедельник\n12:00–13:30  Геология"
        request, rows = pasted_table(prompt)
        source = DocumentTools(rows, "", [request])
        res = source.entries([{"lines": [2], "course": "Геология"}], personal_statement="Это моё расписание")
        self.assertEqual(res["calendarChanges"][0]["lesson"]["start"], "2027-03-15T12:00:00+09:00")

    def test_lookup_binds_session_profile_and_chat_and_expires_on_idle(self):
        clock = Mock(return_value=4)
        cache = ChatAttachments(capacity=1, ttl=20, clock=clock)
        key, doc = cache.put(self.scope, "Лист", self.rows)
        for item in range(3):
            other = list(self.scope)
            other[item] = "another"
            with self.assertRaises(AccountError) as error:
                cache.get(tuple(other), key)
            self.assertEqual(error.exception.status, 410)
        clock.return_value = 22
        self.assertIs(cache.get(self.scope, key)[1], doc)
        clock.return_value = 43
        with self.assertRaises(AccountError):
            cache.get(self.scope, key)

    def test_normal_ask_attachment_entry_point_upload_once_then_clarify(self):
        handler = object.__new__(Handler)
        handler.jury_request = False
        handler.attachments, handler.headers = ChatAttachments(), {"X-Account-Id": "owner"}
        catalog = Mock(token_hash=b"session")
        catalog.calendar_display_name.return_value = "Соколов Юрий Сергеевич"
        data = "\n".join(";".join(cells) for _, _, cells in self.rows).encode()
        payload = {"attachment": {"filename": "Пары.csv", "content": base64.b64encode(data).decode()},
                   "chatId": self.scope[2]}
        initial = handler.ask_about_attachment(catalog, payload, self.model)
        self.assertFalse(initial["calendarChanges"])
        self.model.complete.return_value = call("preview_teacher_timetable")
        with patch("teaching_assistant.web.read_attachment") as reread:
            parsed = handler.ask_about_attachment(catalog, {"chatId": self.scope[2],
                "attachmentId": initial["attachmentId"], "question": "Собери мои занятия"}, self.model)
            reread.assert_not_called()
        self.assertEqual(parsed["calendarChanges"][0]["lesson"]["course"], "Теория цвета")
        catalog.calendar_display_name.assert_called_with("owner")

    def test_chat_reviews_sql_against_the_current_assignment_and_can_discuss_the_answer(self):
        handler = object.__new__(Handler)
        handler.jury_request = False
        handler.attachments, handler.headers = ChatAttachments(), {"X-Account-Id": "owner"}
        assignment_id = str(uuid4())
        handler.homework_action = Mock(return_value={"assignment": {
            "id": assignment_id, "version": 1, "title": "Практика по JOIN", "group": "ИС-21", "course": "Базы данных",
            "body": "Сравните результаты двух соединений.", "format": "SQL",
            "criteria": [{"title": "Сравнение результатов", "max": 4}],
        }})
        catalog = Mock(token_hash=b"session")
        catalog.calendar_display_name.return_value = "Преподаватель"
        sql = "-- Решение\n\nSELECT 'a;b' AS label;"

        def feedback(messages, tools, **_):
            source = json.loads(messages[1]["content"].split("\n", 1)[1])
            self.assertEqual(source["numbered_sql"], "1\t-- Решение\n3\tSELECT 'a;b' AS label;")
            self.assertEqual({item["function"]["name"] for item in tools}, {"read_attachment", "continue_chat", "find_homework"})
            if messages[-1]["role"] != "tool":
                return call("find_homework")
            assignment = json.loads(messages[-1]["content"])["assignment"]
            self.assertEqual(assignment["criteria"], [{"title": "Сравнение результатов", "max": 4}])
            return {"content": "На строке 3 приведён запрос. Добавьте сравнение результатов соединений."}

        self.model.complete.side_effect = feedback
        context = {"chatId": self.scope[2], "attachmentHomeworkId": assignment_id}
        result = handler.ask_about_attachment(catalog, {
            **context, "question": "Проверь ДЗ",
            "attachment": {"filename": "ответ.SQL", "content": base64.b64encode(sql.encode()).decode()},
        }, self.model)
        self.assertIn("Добавьте сравнение", result["answer"])
        self.assertFalse(result["calendarChanges"])
        followup = handler.ask_about_attachment(catalog, {
            **context, "attachmentId": result["attachmentId"], "question": "Что именно сравнить?",
        }, self.model)
        self.assertEqual(followup["attachmentId"], result["attachmentId"])
        self.assertEqual((followup["homeworkId"], followup["homeworkVersion"]), (assignment_id, 1))

        condition = "Верните число уникальных клиентов."
        self.model.complete.side_effect = [call("find_homework", provided_condition=condition),
                                           {"content": "Сопоставьте число клиентов с результатом запроса."}]
        freeform = handler.ask_about_attachment(catalog, {
            **context, "attachmentId": result["attachmentId"], "question": "Проверь по другому условию: " + condition,
        }, self.model)
        self.assertNotIn("homeworkId", freeform)
        self.assertTrue(freeform["homeworkReviewUnbound"])
        self.assertEqual(handler.attachments.review_context((catalog.token_hash, "owner", self.scope[2]), result["attachmentId"]),
                         {"homeworkReviewUnbound": True})

    def test_contest_document_review_requires_a_new_confirmation_before_inference(self):
        from teaching_assistant.contest_model import AccountModels

        handler = object.__new__(Handler)
        handler.models, handler.jury_request = AccountModels(), False
        handler.attachments, handler.headers = ChatAttachments(), {"X-Account-Id": "owner"}
        handler.homework_action = Mock(return_value={"assignments": []})
        catalog = Mock(token_hash=b"session")
        catalog.calendar_display_name.return_value = "Преподаватель"
        self.model.complete.side_effect = [call("find_homework"), {"content": "Проверьте второй шаг решения."}]
        context = {"chatId": self.scope[2], "model": handler.models.default_id}
        payload = {**context, "question": "Проверь, пожалуйста!",
                   "attachment": {"filename": "решение.txt", "content": base64.b64encode(b"2 + 2 = 5").decode()}}
        with self.assertRaises(AccountError) as denied:
            handler.ask_about_attachment(catalog, payload, self.model)
        self.assertEqual(denied.exception.code, "synthetic_work_required")
        self.model.complete.assert_not_called()
        checked = handler.ask_about_attachment(catalog, {**payload, "synthetic": True}, self.model)
        self.assertIn("второй шаг", checked["answer"])
        with self.assertRaises(AccountError) as denied:
            handler.ask_about_attachment(catalog, {
                **context, "attachmentId": checked["attachmentId"], "question": "Объясни подробнее",
            }, self.model)
        self.assertEqual(denied.exception.code, "synthetic_work_required")
        self.assertEqual(self.model.complete.call_count, 2)
