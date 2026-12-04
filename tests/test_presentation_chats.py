import json
import os
import unittest
from base64 import b64encode
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import uuid4

from teaching_assistant.local_model import LocalModel, ModelDirectory
from teaching_assistant.contest_model import DEFAULT_CHAT_MODEL, TOKEN_ENV, AccountModels, ContestHTTPError, ContestModel
from teaching_assistant.presentation_agent import _apply
from teaching_assistant.chat_records import cover_title
from web_fixture import WebWorkflowTestCase


def tool(name, **args):
    return {"id": str(uuid4()), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class DeckToolsTests(unittest.TestCase):
    def test_long_slide_can_be_read_in_pages_and_edited_by_passage(self):
        body = "А" * 7100 + "пример"
        slides = [{"id": str(uuid4()), "title": "   ", "body": body}]
        self.assertEqual(cover_title(slides), "Презентация")
        args, parts = {"start": 1}, []
        while args:
            page, _ = _apply(slides, "read_slides", args)
            parts.append(page["slides"][0]["body"])
            args = page["next"]
        self.assertTrue(all(len(p) <= 1400 for p in parts))
        self.assertEqual("".join(parts), body)
        _apply(slides, "replace_slide_text", {"slide": 1, "old": "пример", "new": "расчёт"})
        self.assertEqual(slides[0]["body"], body.replace("пример", "расчёт"))


class PresentationChatFlow(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.owner, self.other = self.profile(), self.profile()
        self.subject = str(uuid4())
        self.key = str(uuid4())
        self.post("/api/subjects/create", {"id": self.subject, "name": "Алгоритмы"})
        models = ModelDirectory(default_id="fixture", discover=False)
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", models))
        self.data = {"chatId": self.key, "subjectId": self.subject, "model": "fixture", "brief": "SQL JOIN"}
        self.new = self.post("/api/presentation-chats/create", self.data)

    def profile(self):
        _, state, headers = self.call("/api/account")
        return {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": state["profile"]["id"]}

    def post(self, url, data, status=200, session=None):
        code, result, _ = self.call(url, data, session or self.owner)
        self.assertEqual(code, status, result)
        return result

    def turn(self, revision, question, model="fixture"):
        return {"chatId": self.key, "question": question, "model": model, "requestId": str(uuid4()),
                "expectedRevision": revision}

    def test_scoped_create_edit_retry_revision_and_cascade(self):
        path = "/api/presentation-chats/turn"
        self.assertIsNone(self.new["presentation"])
        self.assertEqual(self.new["chat"]["type"], "presentation")
        self.assertEqual(self.post("/api/presentation-chats/create", self.data), self.new)
        self.post("/api/presentation-chats/create", {**self.data, "chatId": str(uuid4())}, 404, self.other)
        with patch.object(LocalModel, "complete", return_value={"content": "Учту при подготовке."}):
            self.post("/api/ask", {"question": "Мы уже прошли рекурсию.", "subjectId": self.subject, "model": "fixture"})
        initial = self.turn(1, "Объясни графы")
        slides = [{"title": "Графы", "body": "Вершины"}, {"title": "Пример", "body": "Исходный текст"}]
        with patch.object(LocalModel, "complete", return_value={"content": json.dumps({"slides": slides})}) as model:
            ready = self.post(path, initial)
            self.assertEqual(self.post(path, initial), ready)
            model.assert_called_once()
            prompt = json.dumps(model.call_args.args[0], ensure_ascii=False)
            self.assertIn("Алгоритмы", prompt)
            self.assertIn("рекурсию", prompt)
        first = ready["presentation"]
        self.assertEqual((self.key, self.subject, 1), (first["id"], first["subjectId"], first["revision"]))
        self.assertEqual(ready["chat"]["messages"][-1]["presentationId"], first["id"])
        self.post(path, self.turn(2, "Чужая правка"), 404, self.other)
        invalid = self.turn(2, "Исправь пример")
        with patch.object(LocalModel, "complete", return_value={"tool_calls": [
            tool("update_slide", slide=2, body="Не должен сохраниться"), tool("remove_slide", slide=700)]}):
            self.post(path, invalid, 502)
        payload = self.turn(2, "Уточни пример и вставь новый слайд")
        responses = [{"tool_calls": [tool("read_slides", start=2)]},
                     {"tool_calls": [tool("update_slide", slide=2, body="Новый текст"), tool("insert_slide", after=2, title="Шаг", body="A"),
                                     tool("move_slide", slide=3, to=2), tool("remove_slide", slide=1)]}, {"content": "Готово."}]
        with patch.object(LocalModel, "complete", side_effect=responses) as model:
            edited = self.post(path, payload)
            self.assertEqual(self.post(path, payload), edited)
            self.assertEqual(model.call_count, 3)
            self.assertIn("Исходный текст", json.dumps(model.call_args_list[1].args[0], ensure_ascii=False))
        deck = edited["presentation"]
        self.assertEqual(deck["id"], first["id"])
        self.assertEqual(deck["slides"][1], {**first["slides"][1], "body": "Новый текст"})
        self.assertEqual(deck["slides"][0]["title"], "Шаг")
        self.assertIn("Удалён слайд 1", edited["chat"]["messages"][-1]["text"])
        self.post(path, self.turn(2, "Старый запрос"), 409)
        fresh = [{**s, "body": "Ручная правка"} for s in deck["slides"]]
        self.post("/api/presentation-chats/save", {"chatId": self.key, "expectedRevision": 1, "slides": fresh}, 409)
        saved = self.post("/api/presentation-chats/save", {"chatId": self.key, "expectedRevision": 2, "slides": fresh})
        moved = self.post("/api/presentation-chats/move", {"chatId": self.key, "subjectId": None,
                                                           "expectedRevision": saved["chat"]["revision"]})
        self.assertIsNone(moved["presentation"]["subjectId"])
        self.post("/api/chats/save", {**moved["chat"], "messages": [{"role": "user", "text": "Подмена"}]}, 409)
        self.assertEqual(self.call("/api/account", headers=self.owner)[1]["presentations"], [moved["presentation"]])
        self.assertEqual(self.call("/api/account", headers=self.other)[1]["presentations"], [])
        self.post("/api/chats/delete", {"id": self.key, "revision": moved["chat"]["revision"]})
        self.assertEqual(self.call("/api/account", headers=self.owner)[1]["presentations"], [])
        self.post(path, payload, 404)
        self.post("/api/presentation-chats/create", self.data, 410)

    def test_manual_edit_while_model_works_preserves_manual_version(self):
        slides = [{"title": "JOIN", "body": "Виды соединений"}, {"title": "Задание", "body": "Сопоставьте строки."}]
        with patch.object(LocalModel, "complete", return_value={"content": json.dumps({"slides": slides})}):
            ready = self.post("/api/presentation-chats/turn", self.turn(1, "SQL JOIN"))
        deck = ready["presentation"]
        def finish_after_edit(*args, **kwargs):
            self.post("/api/presentation-chats/save", {"chatId": self.key, "expectedRevision": deck["revision"],
                      "slides": [{**deck["slides"][0], "title": "Исправил преподаватель"}]})
            return {"tool_calls": [tool("answer_teacher", text="Уточните, какую аудиторию учитывать.")]}
        with patch.object(LocalModel, "complete", side_effect=finish_after_edit):
            conflict = self.post("/api/presentation-chats/turn", self.turn(ready["chat"]["revision"], "Для какой аудитории?"), 409)
        self.assertEqual(conflict["presentation"]["title"], "Исправил преподаватель")
        self.assertEqual(conflict["chat"]["messages"], ready["chat"]["messages"])

    def test_generation_and_edit_use_only_materials_of_saved_course(self):
        status, account, headers = self.call("/api/account/register", {"login": "course-teacher", "password": token_urlsafe(24),
                                        "displayName": "Преподаватель"}, self.owner)
        self.assertEqual(status, 200, account)
        self.owner["Cookie"] = headers["Set-Cookie"].split(";")[0]
        other_subject = str(uuid4())
        self.post("/api/subjects/create", {"id": other_subject, "name": "Теория графов"})
        for subject, filename, content in ((self.subject, "Нормализация.md", "Нормализация. Результат сдать в PDF."),
                                           (other_subject, "Другой курс.md", "Нормализация. Результат сдать в CSV.")):
            self.post("/api/course-materials/upload", {"courseId": "subject:" + subject, "filename": filename,
                      "content": b64encode(content.encode()).decode()})

        def complete(messages, tools, **options):
            names = [entry["function"]["name"] for entry in tools]
            if names == ["search_course"]:
                return {"tool_calls": [tool("search_course", query="Нормализация")]}
            content = json.dumps(messages, ensure_ascii=False)
            if "Результат сдать в PDF" not in content or "Результат сдать в CSV" in content:
                return {"content": "Нет нужного материала."}
            if names == ["submit_presentation"]:
                return {"tool_calls": [tool("submit_presentation", slides=[{"title": "Нормализация", "body": "Разберите схему."},
                                                                          {"title": "Задание", "body": "Сдайте PDF."}])]}
            if any(message["role"] == "tool" for message in messages):
                return {"content": "Готово."}
            return {"tool_calls": [tool("update_slide", slide=2, body="Сдайте результат в формате PDF.")]}

        path = "/api/presentation-chats/turn"
        with patch.object(LocalModel, "complete", side_effect=complete):
            generated = self.post(path, {**self.turn(1, "Подготовь слайды по материалам предмета о нормализации"),
                                         "subjectId": other_subject})
            edited = self.post(path, self.turn(generated["chat"]["revision"], "Уточни задание по материалам предмета"))
            standalone = self.post("/api/presentations/generate", {
                "brief": "Подготовь слайды по материалам предмета о нормализации", "subjectId": self.subject, "model": "fixture",
            })
        self.assertEqual(edited["presentation"]["slides"][1]["body"], "Сдайте результат в формате PDF.")
        self.assertIn("/api/materials?source=", edited["chat"]["messages"][-1]["text"])
        self.assertEqual(standalone["slides"][1]["body"], "Сдайте PDF.")


class ContestPresentationFlow(WebWorkflowTestCase):
    def test_selected_model_survives_reload_and_retries_and_can_change_next_turn(self):
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", AccountModels()))
        self.enterContext(patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}))
        self.enterContext(patch("teaching_assistant.contest_model.HTTPSConnection", side_effect=AssertionError))
        _, guest, headers = self.call("/api/account")
        status, user, headers = self.call("/api/account/register",
            {"login": "teacher", "displayName": "Преподаватель", "password": token_urlsafe(24)},
            {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": guest["profile"]["id"]})
        self.assertEqual(status, 200)
        auth = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": user["profile"]["id"]}
        large = "GigaChat/GigaChat-4-708B-A41"
        chat_id = str(uuid4())
        status, created, _ = self.call("/api/presentation-chats/create",
            {"chatId": chat_id, "brief": "Графы", "model": large}, auth)
        self.assertEqual((status, created["chat"]["modelId"]), (200, large))
        path = "/api/presentation-chats/turn"
        request = {"chatId": chat_id, "requestId": str(uuid4()), "expectedRevision": 1, "question": "Графы"}
        with patch.object(ContestModel, "complete", side_effect=ContestHTTPError(502)) as unavailable:
            status, failed, _ = self.call(path, {**request, "requestId": str(uuid4()), "model": DEFAULT_CHAT_MODEL}, auth)
            self.assertEqual((status, failed["code"]), (503, "provider_unavailable"))
            unavailable.assert_called_once()
            _, snapshot, _ = self.call("/api/account", headers=auth)
            chat = next(item for item in snapshot["chats"] if item["id"] == chat_id)
            self.assertEqual((chat["revision"], chat["messages"], snapshot["presentations"]), (1, [], []))
        with patch.object(ContestModel, "complete", autospec=True) as complete:
            complete.return_value = {"content": json.dumps({"slides": [
                {"title": "Графы", "body": "Вершины"}, {"title": "Пример", "body": "Рёбра"}]})}
            status, generated, _ = self.call(path, request, auth)
            self.assertEqual(status, 200, generated)
            self.assertEqual(complete.call_args.args[0].identifier, large)
            self.assertEqual(self.call(path, request, auth)[1], generated)
            self.assertEqual(self.call(path, {**request, "model": DEFAULT_CHAT_MODEL}, auth)[0], 409)
            complete.assert_called_once()
            complete.return_value = {"tool_calls": [tool("answer_teacher", text="В презентации два слайда.")]}
            status, updated, _ = self.call(path, {**request, "requestId": str(uuid4()), "question": "Сколько слайдов?",
                "expectedRevision": generated["chat"]["revision"], "model": DEFAULT_CHAT_MODEL}, auth)
            self.assertEqual((status, updated["chat"]["modelId"]), (200, DEFAULT_CHAT_MODEL))
            self.assertEqual(complete.call_args.args[0].identifier, DEFAULT_CHAT_MODEL)
