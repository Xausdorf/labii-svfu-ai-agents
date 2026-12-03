from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from web_fixture import WebWorkflowTestCase


class HomeworkWorkflow(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.profile()
        self.other = self.profile()

    def profile(self):
        _, state, headers = self.call("/api/account")
        return {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": state["profile"]["id"]}

    def post(self, action, data, status=200, session=None):
        code, result, _ = self.call("/api/" + action, data, session or self.owner)
        self.assertEqual(code, status, result)
        return result

    def draft(self, **fields):
        return self.post("homework/save", {
            "id": str(uuid4()), "version": 0, "title": "JOIN", "courseId": "db", "group": "ИС-21",
            "body": "Два запроса", "format": ".sql", "criteria": [{"title": "Запросы", "max": 6}],
            **fields,
        })["assignment"]

    def test_scoped_preview_cancel_revise_and_replay(self):
        draft = self.draft()
        self.assertEqual(self.post("homework/list", {}, session=self.other)["assignments"], [])
        self.post("homework/detail", {"id": draft["id"]}, 404, self.other)
        self.post("homework/preview", {"id": draft["id"], "version": draft["version"]}, 422)
        revised = self.post("homework/save", {**draft, "dueAt": "2026-12-06T09:00:00Z"})["assignment"]
        ref = {"id": revised["id"], "version": revised["version"]}
        first = self.post("homework/preview", ref)
        self.assertEqual(first["assignment"]["dueAt"], "2026-12-06T18:00:00+09:00")
        self.post("homework/cancel", {**ref, "token": first["token"]})
        self.post("homework/confirm", {**ref, "token": first["token"]}, 409)
        fresh = self.post("homework/preview", ref)
        edited = self.post("homework/save", {**revised, "body": "Актуальное условие"})["assignment"]
        self.post("homework/confirm", {**ref, "token": fresh["token"]}, 409)
        self.post("homework/save", {**revised, "body": "Старая версия"}, 409)
        ref["version"] = edited["version"]
        current = self.post("homework/preview", ref)
        payload = {**ref, "token": current["token"]}
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: self.post("homework/confirm", payload), range(2)))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0]["assignment"]["publicationId"], draft["id"])
        self.assertEqual(outcomes[0]["assignment"]["body"], "Актуальное условие")
        self.post("homework/save", edited, 409)

    def test_chat_draft_and_review(self):
        chat = {"question": "Подготовь практику по JOIN для ИС-21", "model": "demo", "day": "2026-12-02",
                "homeworkRequestId": str(uuid4())}
        result = self.post("ask", chat)
        self.assertEqual(result["homeworkId"], self.post("ask", chat)["homeworkId"])
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertIn("90 минут", result["answer"])
        self.assertEqual([criterion["max"] for criterion in draft["criteria"]], [6, 4])
        self.assertEqual(draft["sourceIds"], ["db/practicum#practice-4"])
        source = "SELECT * FROM a INNER JOIN b ON a.id=b.id;"
        review = self.post("homework/analyze", {"id": draft["id"], "version": draft["version"],
                                               "model": "demo", "text": source, "filename": "test.sql"})["review"]
        self.assertEqual(review["items"][0]["lines"], [1])
        self.assertIn("LEFT JOIN", review["items"][0]["comment"])
        self.assertIsNone(review["items"][0]["score"])
        review["items"][0]["score"] = 3
        saved = self.post("homework/save-review", {**review, "summary": "Добавьте второй запрос."})["review"]
        self.assertEqual(saved["items"][0]["score"], 3)
        self.assertEqual(saved["assignmentVersion"], 1)
        self.assertEqual([item["id"] for item in self.post("homework/detail", {"id": draft["id"]})["reviews"]],
                         [saved["id"]])
        self.assertEqual(self.post("homework/get-review", {"assignmentId": draft["id"], "id": saved["id"]})["review"],
                         saved)

    def test_wrong_recipient_and_conflicting_sources(self):
        self.post("homework/save", {"id": str(uuid4()), "version": 0, "title": "JOIN", "courseId": "db",
                                    "group": "ПИ-22", "body": "Текст", "format": ".sql", "criteria": []}, 404)
        choice = self.post("ask", {"question": "Подготовь задание по JOIN", "model": "demo", "day": "2026-12-02"})
        self.assertEqual(choice["choices"], ["ИС-21", "ПИ-22"])
        self.assertNotIn("homeworkId", choice)
