import json
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from teaching_assistant.local_model import LocalModel, ModelDirectory
from teaching_assistant.memory_chat import memory_reply
from web_fixture import WebWorkflowTestCase


class MemoryCommandTests(unittest.TestCase):
    def test_only_direct_commands_save(self):
        save, read = Mock(), Mock()
        for text in ('Пример: «Запомни: предпочитаю Python»', 'Объясни слово «запомни»',
                     'Что означает команда «Запомни: ...»?', 'Запомни для этого предмета: заметка'):
            memory_reply(text, None, save=save, read=read)
        save.assert_not_called()
        read.assert_not_called()
        memory_reply('Запомни, что нужны примеры', 'subject', save=save, read=read)
        save.assert_called_once_with('нужны примеры', 'subject')
        memory_reply('Запомни для всех чатов: короткие выводы', 'subject', save=save, read=read)
        save.assert_called_with('короткие выводы', None)


class MemoryWorkflowTests(WebWorkflowTestCase):
    def profile(self):
        status, account, headers = self.call("/api/account")
        self.assertEqual(status, 200)
        return {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}

    def post(self, path, data, session):
        status, result, _ = self.call(path, data, session)
        self.assertEqual(status, 200, result)
        return result

    def test_chat_commands_recall_and_forget_across_new_dialogues_and_decks(self):
        session, other = self.profile(), self.profile()
        subject = str(uuid4())
        self.post("/api/subjects/create", {"id": subject, "name": "Алгоритмы"}, session)
        general, scoped = "Начинай с аналогии", "Группа уже изучила циклы"
        offline = {"model": "unavailable", "subjectId": subject}
        for text in (f"Запомни для всех чатов: {general}", f"Запомни: {scoped}"):
            self.post("/api/ask", {**offline, "question": text}, session)
        listing = {**offline, "question": "Что ты помнишь?"}
        self.assertIn(scoped, self.post("/api/ask", listing, session)["answer"])
        self.assertNotIn(scoped, self.post("/api/ask", {**listing, "subjectId": None}, session)["answer"])
        stale = {**session, "X-Account-Id": other["X-Account-Id"]}
        self.assertEqual(self.call("/api/ask", {**offline, "question": "Запомни: лишнее"}, stale)[0], 409)
        self.assertEqual(self.call("/api/ask", listing, stale)[0], 409)

        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(LocalModel, "complete") as complete:
            # No history is supplied: every request is the first turn of a new conversation.
            def explain(who, **extra):
                complete.reset_mock()
                complete.return_value = {"content": "Ответ"}
                self.post("/api/ask", {"question": "Объясни цикл", "model": "fixture", **extra}, who)
                return json.dumps(complete.call_args.args[0], ensure_ascii=False)

            self.assertIn(general, explain(session))
            self.assertNotIn(scoped, explain(session))
            self.assertIn(scoped, explain(session, subjectId=subject))
            self.assertNotIn(general, explain(other, subjectId=subject))
            complete.return_value = {"content": json.dumps({"slides": [{"title": "Циклы", "body": "Пример"}] * 2})}
            self.post("/api/presentations/generate", {"brief": "Повторение циклов", "model": "fixture",
                                                      "subjectId": subject}, session)
            self.assertIn(scoped, json.dumps(complete.call_args.args[0], ensure_ascii=False))
            notes = self.post("/api/memory/list", {}, session)["memories"]
            note = next(item for item in notes if item["text"] == scoped)
            self.post("/api/memory/delete", {"id": note["id"]}, session)
            after = explain(session, subjectId=subject)
            self.assertIn(general, after)
            self.assertNotIn(scoped, after)
