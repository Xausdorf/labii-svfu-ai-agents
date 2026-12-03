import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from teaching_assistant.local_model import LocalModel, LocalModelError, ModelDirectory
from teaching_assistant.memory_extraction import extract_memories
from teaching_assistant.web import observation_time
from web_fixture import WebWorkflowTestCase


class ObservationTimeTests(unittest.TestCase):
    def test_new_and_retried_turns_preserve_the_original_instant(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(observation_time(None, now), now)
        earlier = int((now - timedelta(hours=3)).timestamp() * 1000)
        self.assertEqual(observation_time(earlier, now), observation_time(earlier, now + timedelta(days=1)))
        for invalid in (True, "date", -1, 10**40, int((now + timedelta(days=1)).timestamp() * 1000)):
            self.assertIsNone(observation_time(invalid, now))


class MemoryWorkflowTests(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.server.RequestHandlerClass.models = ModelDirectory(default_id="fixture", discover=False)
        self.enterContext(patch.object(LocalModel, "complete", return_value={"content": "Ответ"}))

    def profile(self):
        status, account, headers = self.call("/api/account")
        self.assertEqual(status, 200)
        return {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}

    def post(self, path, data, session):
        status, result, _ = self.call(path, data, session)
        self.assertEqual(status, 200, result)
        return result

    def test_conversation_updates_new_chats_and_decks_without_memory_commands(self):
        session, other = self.profile(), self.profile()
        subject = str(uuid4())
        self.post("/api/subjects/create", {"id": subject, "name": "Алгоритмы"}, session)
        short, detailed = "Я предпочитаю короткие ответы.", "Я предпочитаю подробные ответы."
        topic = "Мы уже прошли рекурсию."
        short_note, detailed_note = [extract_memories(s, in_subject=False)[0]["text"] for s in (short, detailed)]
        course_note = extract_memories(topic, in_subject=True)[0]["text"]
        original = {"question": short, "sentAt": 1700000000000, "model": "fixture"}
        self.post("/api/ask", original, session)
        self.post("/api/ask", {"question": topic, "subjectId": subject, "model": "fixture"}, session)
        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(LocalModel, "complete") as completion:
            def fresh_chat(who, **context):
                completion.return_value = {"content": "Ответ"}
                self.post("/api/ask", {"question": "Объясни цикл", "model": "fixture", **context}, who)
                return json.dumps(completion.call_args.args[0], ensure_ascii=False)

            personal = fresh_chat(session)
            self.assertIn(short_note, personal)
            self.assertNotIn(course_note, personal)
            self.assertIn(course_note, fresh_chat(session, subjectId=subject))
            self.assertNotIn(short_note, fresh_chat(other))
            stale = {**session, "X-Account-Id": other["X-Account-Id"]}
            self.assertEqual(self.call("/api/ask", {"question": detailed, "model": "fixture"}, stale)[0], 409)
            # An interrupted reply cannot replace the previous preference.
            completion.side_effect = LocalModelError("fixture unavailable")
            self.assertEqual(self.call("/api/ask", {"question": detailed, "model": "fixture"}, session)[0], 502)
            completion.side_effect = None
            self.assertIn(short_note, fresh_chat(session))
            self.post("/api/ask", {**original, "question": detailed, "sentAt": original["sentAt"] + 1}, session)
            self.post("/api/ask", original, session)
            revised = fresh_chat(session)
            self.assertIn(detailed_note, revised)
            self.assertNotIn(short_note, revised)

            completion.return_value = {"content": json.dumps({"slides": [{"title": "Циклы", "body": "Пример"}] * 2})}
            self.post("/api/presentations/generate", {"brief": "Повторение циклов", "model": "fixture",
                                                      "subjectId": subject}, session)
            self.assertIn(course_note, json.dumps(completion.call_args.args[0], ensure_ascii=False))

    def test_history_and_briefs_cannot_seed_a_new_profiles_memory(self):
        session = self.profile()
        subject = str(uuid4())
        self.post("/api/subjects/create", {"id": subject, "name": "Алгоритмы"}, session)
        text = "Я предпочитаю короткие ответы."
        note = extract_memories(text, in_subject=False)[0]["text"]
        self.post("/api/ask", {"question": "Привет", "model": "fixture",
                               "history": [{"role": "user", "content": text}]}, session)
        self.post("/api/ask", {"question": text, "model": "fixture", "group": "ИС-21"}, session)
        self.assertEqual(self.call("/api/memory/save", {"text": text}, session)[0], 404)
        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(LocalModel, "complete") as completion:
            completion.return_value = {"content": json.dumps({"slides": [{"title": "A", "body": "B"}] * 2})}
            self.post("/api/presentations/generate", {"brief": text, "model": "fixture"}, session)
            completion.return_value = {"content": "Ответ"}
            self.post("/api/ask", {"question": "Объясни цикл", "model": "fixture", "subjectId": subject}, session)
            self.assertNotIn(note, json.dumps(completion.call_args.args[0], ensure_ascii=False))

    def test_auxiliary_write_failure_preserves_the_answer(self):
        session = self.profile()
        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), \
                patch.object(LocalModel, "complete", return_value={"content": "Вот пример."}), \
                patch("teaching_assistant.web.AccountStore.request", side_effect=OSError("offline")), \
                self.assertLogs("teaching_assistant.web", level="WARNING") as logs:
            reply = self.post("/api/ask", {"question": "Я предпочитаю короткие ответы.", "model": "fixture"}, session)
        self.assertEqual(reply["answer"], "Вот пример.")
        self.assertNotIn("короткие ответы", str(logs.output))
