import os
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from json import dumps, loads
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from teaching_assistant.contest_model import AccountModels, CHAT_MODELS, ContestModel, DEFAULT_CHAT_MODEL, TOKEN_ENV
from teaching_assistant.db import connect
from teaching_assistant.local_model import LocalModel, ModelDirectory
from web_fixture import WebWorkflowTestCase


def model_draft(content, *, include_lesson_plan=True, rejected_versions=(), invalid_plan=None):
    """Emulate tool selection and read actual tool results returned by the HTTP handler."""
    def complete(messages, tools, **kwargs):
        if kwargs.get("json_mode"):
            assert include_lesson_plan
            context = loads(messages[-1]["content"])
            minutes = context["duration_minutes"]
            plan = [{"title": "Разбор примера", "activity": "Сопоставить результаты с примером.", "minutes": 15},
                    {"title": "Практика", "activity": "Обсудить решения в группе.", "minutes": minutes - 15}]
            if invalid_plan and "correction" not in context:
                plan = invalid_plan
            return {"content": dumps({"learningOutcomes": ["объяснить результат упражнения"], "plan": plan})}
        assert kwargs["require_tool"]
        assert {t["function"]["name"] for t in tools} == {"get_schedule", "search_course", "save_draft"}
        results = [loads(m["content"]) for m in messages if m["role"] == "tool"]
        if not results:
            name, args = "get_schedule", {"include_lesson_plan": include_lesson_plan}
        elif len(results) == 1:
            lesson = results[0]
            assert "room" not in lesson
            name, args = "search_course", {"course_id": lesson["course_id"]}
        else:
            lesson = results[0]
            assert isinstance(results[1]["sources"], list)
            fields = next(tool["function"]["parameters"]["properties"] for tool in tools
                          if tool["function"]["name"] == "save_draft")
            assert "duration_minutes" not in lesson
            assert "plan" not in fields and "learningOutcomes" not in fields
            name, args = "save_draft", {**content, "lesson_id": lesson["id"]}
            failures = sum("error" in result for result in results)
            if failures < len(rejected_versions):
                args.update(rejected_versions[failures])
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"step-{len(results)}", "type": "function",
                "function": {"name": name, "arguments": dumps(args, ensure_ascii=False)}}]}
    return complete


class HomeworkWorkflow(WebWorkflowTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.profile()
        self.other = self.profile()
        fixture = ClassroomFixtureModel()
        self.server.RequestHandlerClass.models = ModelDirectory(default_id=fixture.identifier, discover=False)
        model = patch.object(LocalModel, "complete", side_effect=fixture.complete)
        model.start()
        self.addCleanup(model.stop)

    def profile(self, *, registered=True):
        _, state, headers = self.call("/api/account")
        owner = state["profile"]["id"]
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": owner}
        if registered:
            status, state, headers = self.call("/api/account/register",
                                               {"login": "test-" + uuid4().hex, "password": "test fixture password",
                                                "displayName": "Преподаватель"}, session)
            self.assertEqual(status, 200, state)
            session["Cookie"] = headers["Set-Cookie"].split(";")[0]
            with connect(self.dsn) as db:
                db.execute("INSERT INTO catalog_course_access(course_id, profile_id) VALUES ('db', %s), ('analytics', %s)",
                           (owner, owner))
        return session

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

    def test_unrecognized_deadline_timezone_cannot_modify_or_publish_the_draft(self):
        draft = self.draft(dueAt="2026-12-10T18:00:00+09:00")
        for question in ("Опубликуй это задание со сроком 6 декабря в 18:00 по Берлину.",
                         "Срок 6 декабря в 18:00 по Берлину. Опубликуй."):
            with self.subTest(question=question), patch.object(LocalModel, "complete") as model:
                reply = self.post("ask", {"model": ClassroomFixtureModel.identifier,
                                          "homeworkId": draft["id"], "question": question}, 422)
                self.assertIn("часовой пояс", reply["error"])
                model.assert_not_called()
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)
        with connect(self.dsn) as db:
            row = db.execute("SELECT confirmation, published_at FROM homework_assignments WHERE id=%s", (draft["id"],)).fetchone()
            self.assertIsNone(row["confirmation"])
            self.assertIsNone(row["published_at"])

    def test_scoped_preview_cancel_revise_and_replay(self):
        journal = self.enterContext(patch.object(self.server.RequestHandlerClass, "log_message"))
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
        events = [entry.args[1:] for entry in journal.call_args_list
                  if entry.args[0] == "request_id=%s trace_id=%s tool=%s status=%s"]
        self.assertIn(("cancel_publication", "ok"), [event[2:] for event in events])
        self.assertIn(("preview_publication", "http_422"), [event[2:] for event in events])
        self.assertCountEqual([status for _, _, tool, status in events if tool == "publish"],
                              ["http_409", "http_409", "published", "already_published"])
        self.assertEqual(len({request for request, *_ in events}), len(events))
        self.assertEqual(len({trace for _, trace, *_ in events}), 1)
        for request, trace, _, _ in events:
            self.assertRegex(request + trace, r"^[0-9a-f]{64}$")
        for private in (payload["token"], self.owner["Cookie"], revised["body"], edited["body"]):
            self.assertNotIn(private, str(journal.call_args_list))

    def test_chat_requires_confirmation_for_the_shown_assignment_and_deadline(self):
        draft = self.draft()
        ref = {"id": draft["id"]}
        chat = {"model": ClassroomFixtureModel.identifier, "day": "2026-12-02", "homeworkId": ref["id"]}
        mismatch = self.post("ask", {**chat, "question": "Опубликуй для ПИ-22, срок сдачи 6 декабря 2026 в 18:00"})
        self.assertIn("ИС-21", mismatch["answer"])
        self.assertNotIn("homeworkPreviewVersion", mismatch)
        self.assertEqual(self.post("homework/detail", ref)["assignment"], draft)
        request = {**chat, "question": "Опубликуй это задание для ИС-21, дата сдачи 6 декабря 2026, 18:00"}
        self.post("ask", request, 404, self.other)
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.post("ask", request), range(2)))
        saved = self.post("homework/detail", ref)["assignment"]
        self.assertEqual(saved["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(saved["publishedAt"])
        self.assertIsNone(saved["publicationId"])
        self.assertEqual(saved["version"], draft["version"] + 1)
        for response in responses:
            self.assertEqual(response["homeworkPreviewVersion"], saved["version"])
            self.assertNotIn("publicationId", response)
        ref["version"] = saved["version"]
        preview = self.post("homework/preview", ref)
        self.assertEqual(preview["assignment"], saved)
        confirmation = {**ref, "token": preview["token"]}
        self.post("homework/confirm", confirmation, 404, session=self.other)
        self.post("homework/confirm", {**ref, "token": str(uuid4())}, 409)
        self.assertIsNone(self.post("homework/detail", ref)["assignment"]["publishedAt"])
        with ThreadPoolExecutor(2) as pool:
            published = list(pool.map(lambda _: self.post("homework/confirm", confirmation)["assignment"], range(2)))
        self.assertEqual(published[0], published[1])
        self.assertEqual(published[0]["publicationId"], saved["id"])
        self.assertEqual(published[0]["version"], preview["assignment"]["version"])
        with connect(self.dsn) as db:
            count = db.execute("SELECT COUNT(*) AS n FROM homework_assignments WHERE owner=%s AND published_at IS NOT NULL",
                               (self.owner["X-Account-Id"],)).fetchone()["n"]
            self.assertEqual(count, 1)
        already = self.post("ask", {**chat, "question": "Публикуй"})
        self.assertNotIn("homeworkPreviewVersion", already)
        self.assertEqual(self.post("homework/detail", ref)["assignment"], published[0])

    def test_chat_asks_for_a_deadline_with_or_without_a_later_lesson(self):
        for course, group in (("db", "ИС-21"), ("analytics", "ПИ-22")):
            with self.subTest(course=course):
                with connect(self.dsn) as db:
                    lesson = db.execute("SELECT id FROM catalog_lessons WHERE course_id=%s ORDER BY starts_at LIMIT 1",
                                        (course,)).fetchone()["id"]
                draft = self.draft(courseId=course, group=group, lessonId=f"catalog:{lesson}")
                with patch("teaching_assistant.web.server_time",
                           return_value=datetime.fromisoformat("2026-12-02T18:00:00+09:00")):
                    result = self.post("ask", {"question": "Публикуй", "model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"]})
                self.assertRegex(result["answer"].casefold(), r"срок|дат[еу] и врем")
                self.assertNotIn("homeworkPreviewVersion", result)
                self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_chat_previews_a_manually_saved_deadline_without_altering_it(self):
        draft = self.draft(courseId="analytics", group="ПИ-22", dueAt="2026-12-08T15:00:00+09:00")
        result = self.post("ask", {"model": ClassroomFixtureModel.identifier, "question": "Опубликуй этот черновик для ПИ-22",
                                   "homeworkId": draft["id"]})
        self.assertEqual(result["homeworkPreviewVersion"], draft["version"])
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_chat_leaves_incomplete_draft_unchanged(self):
        draft = self.draft(criteria=[])
        result = self.post("ask", {"question": "Опубликуй это задание до 6 декабря 2026 в 18:00",
                                   "model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"]})
        self.assertIn("Критерии", result["answer"])
        self.assertNotIn("publicationId", result)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_bare_publication_requires_a_complete_owned_draft(self):
        question = {"model": ClassroomFixtureModel.identifier, "question": "публикуй"}
        self.assertIn("Сначала подготовьте", self.post("ask", question)["answer"])
        draft = self.draft(body="")
        question["homeworkId"] = draft["id"]
        self.post("ask", question, 404, session=self.other)
        self.assertIn("Условие", self.post("ask", question)["answer"])
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)
        complete = self.draft(dueAt="2026-12-08T15:00:00+09:00")
        reply = self.post("ask", {**question, "homeworkId": complete["id"]})
        self.assertEqual(reply["homeworkPreviewVersion"], complete["version"])
        self.assertEqual(self.post("homework/detail", {"id": complete["id"]})["assignment"], complete)

    def test_deadline_after_reading_materials_creates_a_draft_and_requires_current_confirmation(self):
        source_id = "db/practicum#practice-4"
        question = "Опубликуй этот дз со сроком сдачи до 06.12.2026 18:00"
        chat = {"model": ClassroomFixtureModel.identifier, "question": question, "homeworkRequestId": str(uuid4()),
                "materialContext": {"question": "дедлайн практики для ИС-21", "source_ids": [source_id]},
                "attachmentId": "previous-turn"}
        proposal = {"title": "Сопоставление таблиц", "body": "Сопоставьте таблицы двумя запросами и объясните разницу строк.",
                    "format": "Один SQL-файл с запросами и комментариями.", "criteria": []}
        with patch.object(LocalModel, "complete", return_value={"content": "{"}) as malformed:
            self.post("ask", chat, 502)
        self.assertEqual(malformed.call_count, 3)
        self.assertEqual(self.post("homework/list", {})["assignments"], [])
        with patch.object(LocalModel, "complete", return_value={"content": dumps(proposal)}) as generate:
            response = self.post("ask", chat)
        generate.assert_called_once()
        observed = loads(generate.call_args.args[0][-1]["content"])
        self.assertIn("INNER JOIN", observed["sources"][0]["text"].upper())
        first = response["homeworkPreview"]
        draft = first["assignment"]
        self.assertEqual((draft["body"], draft["sourceIds"], draft["courseId"], draft["group"]),
                         (proposal["body"], [source_id], "db", "ИС-21"))
        self.assertEqual(draft["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(draft["publicationId"])
        stale = {"id": draft["id"], "version": draft["version"], "token": first["token"]}
        self.post("homework/cancel", stale)
        with patch.object(LocalModel, "complete", side_effect=AssertionError("An existing draft needs no new content")):
            changed = self.post("ask", {**chat, "question": "Поставь срок 7 декабря 2026 в 10:30."})
        self.assertEqual(changed["homeworkId"], draft["id"])
        self.assertNotIn("homeworkPreview", changed)
        self.post("homework/confirm", stale, 409)
        records = self.post("homework/list", {})["assignments"]
        self.assertEqual([(i["id"], i["publicationId"]) for i in records], [(draft["id"], None)])
        again = self.post("ask", {"question": "Опубликуй ДЗ", "model": chat["model"], "homeworkId": draft["id"]})
        preview = again["homeworkPreview"]
        self.assertEqual(preview["assignment"]["dueAt"], "2026-12-07T10:30:00+09:00")
        accepted = {"id": draft["id"], "version": again["homeworkPreviewVersion"], "token": preview["token"]}
        for _ in range(2):
            published = self.post("homework/confirm", accepted)["assignment"]
            self.assertEqual(published["publicationId"], draft["id"])
            self.assertEqual(published["dueAt"], "2026-12-07T10:30:00+09:00")
        self.assertEqual([i["publicationId"] for i in self.post("homework/list", {})["assignments"]], [draft["id"]])

    def test_reply_with_time_keeps_draft_deadline_and_preview_intent_separate(self):
        draft = self.draft()
        chat = {"model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"]}
        partial = self.post("ask", {**chat, "question": "Поставь срок 8 декабря 2026 и опубликуй ДЗ"})
        self.assertEqual(partial["homeworkDeadlinePrompt"], "preview")
        self.assertNotIn("homeworkPreview", partial)
        answer = self.post("ask", {**chat, "question": "В 19:45", "homeworkDeadlinePrompt": "preview",
                                   "homeworkVersion": partial["homeworkVersion"]})
        self.assertEqual(answer["homeworkPreview"]["assignment"]["dueAt"], "2026-12-08T19:45:00+09:00")
        self.assertIsNone(answer["homeworkPreview"]["assignment"]["publicationId"])

    def test_explicit_deadline_edit_survives_an_incomplete_publication_preview(self):
        draft = self.draft(criteria=[])
        result = self.post("ask", {"model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"],
                                   "question": "Добавь для ДЗ срок 06.12.2026 18:00. Опубликуй ДЗ"})
        self.assertNotIn("homeworkPreview", result)
        self.assertIn("Критерии", result["answer"])
        saved = self.post("homework/detail", {"id": draft["id"]})["assignment"]
        self.assertEqual(saved["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(saved["publicationId"])

    def test_deadline_before_the_publication_command_targets_the_existing_draft(self):
        draft = self.draft()
        chat = {"model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"]}
        for question in ("Срок 06.12.2026 в 18:00. Не публикуй", "Какой срок сдачи?",
                         "Опубликуй завтра в 18:00", "Что произойдёт, если я напишу «публикуй»?"):
            result = self.post("ask", {**chat, "question": question})
            self.assertNotIn("homeworkPreviewVersion", result)
            self.assertIsNone(self.post("homework/detail", {"id": draft["id"]})["assignment"]["publicationId"])
        request = {**chat, "question": "срок 06.12.2026 в 18:00.\nОпубликуй"}
        prepared = self.post("ask", request)
        self.assertEqual(prepared["homeworkId"], draft["id"])
        saved = self.post("homework/detail", {"id": draft["id"]})["assignment"]
        self.assertEqual(prepared["homeworkPreviewVersion"], saved["version"])
        self.assertEqual(saved["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(saved["publicationId"])
        self.post("ask", request)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], saved)

    def test_chat_can_prepare_and_preview_in_one_request(self):
        result = self.post("ask", {
            "question": "Подготовь практику по JOIN для ИС-21 до 6 декабря 2026 в 18:00 и опубликуй задание",
            "model": ClassroomFixtureModel.identifier, "day": "2026-12-02", "homeworkRequestId": str(uuid4()),
        })
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(result["homeworkPreviewVersion"], draft["version"])
        self.assertEqual(draft["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(draft["publicationId"])

    def test_chat_requires_an_immediate_command_for_the_referenced_draft(self):
        draft = self.draft(title="Агрегация", dueAt="2026-12-08T15:00:00+09:00")
        for question in (
            "«Опубликуй это задание до 6 декабря 2026 в 18:00» — так правильно написать?",
            "Опубликуй это задание только после моего подтверждения",
            "Опубликуй задание по JOIN",
        ):
            with self.subTest(question=question):
                result = self.post("ask", {"question": question, "model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"]})
                self.assertNotIn("publicationId", result)
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"], draft)

    def test_chat_keeps_publication_words_in_assignment_text_as_data(self):
        for instructions in (" с текстом «Сравни результаты и опубликуй задание»",
                             ". Студенту скажи: сравни результаты и опубликуй отчёт"):
            result = self.post("ask", {
                "question": "Подготовь практику по JOIN для ИС-21" + instructions,
                "model": ClassroomFixtureModel.identifier, "day": "2026-12-02",
            })
            draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
            self.assertIsNone(draft["publicationId"])

    def test_chat_does_not_publish_an_edit_made_during_generation(self):
        identifier = str(uuid4())
        original_action = self.server.RequestHandlerClass.homework_action

        def action(handler, name, data):
            if name == "generated":
                result = original_action(handler, name, data)
                draft = self.post("homework/detail", {"id": identifier})["assignment"]
                self.post("homework/save", {**draft, "body": "Изменённое условие"})
                return result
            return original_action(handler, name, data)

        with patch.object(self.server.RequestHandlerClass, "homework_action", action):
            self.post("ask", {
                "question": "Подготовь задание по JOIN для ИС-21 до 6 декабря 2026 в 18:00 и опубликуй",
                "model": ClassroomFixtureModel.identifier, "day": "2026-12-02", "homeworkRequestId": identifier,
            }, 409)
        draft = self.post("homework/detail", {"id": identifier})["assignment"]
        self.assertEqual(draft["body"], "Изменённое условие")
        self.assertIsNone(draft["publicationId"])

    def test_delete_is_versioned_and_invalidates_submission_links(self):
        draft = self.draft(dueAt=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat())
        ref = {"id": draft["id"], "version": draft["version"]}
        self.post("homework/delete", {**ref, "published": False}, 404, self.other)
        self.post("homework/delete", {**ref, "published": False, "version": 0}, 409)
        token = self.post("homework/preview", ref)["token"]
        self.post("homework/confirm", {**ref, "token": token})
        self.post("homework/delete", {**ref, "published": False}, 409)
        ref["published"] = True
        link = self.post("homework/create-link", {"id": draft["id"], "label": "Студент"})
        student = {"token": link["token"]}
        self.post("submit/view", student)
        self.post("homework/delete", ref)
        self.post("homework/delete", ref, 404)
        self.assertEqual(self.post("homework/list", {})["assignments"], [])
        self.post("homework/detail", {"id": draft["id"]}, 404)
        self.post("homework/confirm", {**ref, "token": token}, 404)
        self.post("submit/view", student, 404)
        self.post("submit/work", {**student, "text": "SELECT 1"}, 404)

    def test_delete_still_works_after_removing_the_last_lesson(self):
        lesson = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Физкультура", "group": "ИС-21", "start": "2026-12-10T09:00:00+09:00",
            "end": "2026-12-10T10:30:00+09:00"})
        draft = self.draft(courseId="personal:Физкультура")
        self.post("calendar/delete", lesson)
        self.assertIn(draft["id"], {row["id"] for row in self.post("homework/list", {})["assignments"]})
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"]["course"], "Физкультура")
        ref = {"id": draft["id"], "version": draft["version"]}
        self.post("homework/preview", ref, 404)
        self.post("homework/delete", {**ref, "published": False})
        self.post("homework/detail", {"id": draft["id"]}, 404)

    def test_short_lesson_plan_request_returns_and_saves_a_grounded_assignment(self):
        question = {"question": "план и задание по JOIN для ИС-21", "model": "fixture",
                    "day": "2026-12-02", "homeworkRequestId": str(uuid4())}
        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), patch.object(
            LocalModel, "complete", side_effect=model_draft({
                "title": "Магазин", "body": "Выполните два запроса INNER JOIN и LEFT JOIN и поясните различия.",
                "format": "Сдайте работу в SQL-файле.", "criteria": [],
            }),
        ) as generation:
            result = self.post("ask", question)
            self.assertEqual(self.post("ask", question)["homeworkId"], result["homeworkId"])
        assignment = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertIsNone(assignment["publicationId"])
        self.assertEqual(generation.call_count, 8)
        self.assertEqual(assignment["learningOutcomes"], ["объяснить результат упражнения"])
        self.assertEqual(sum(stage["minutes"] for stage in assignment["plan"]), 90)
        self.assertEqual([item["max"] for item in assignment["criteria"]], [6, 4])
        self.assertEqual(assignment["sourceIds"], ["db/practicum#practice-4"])
        for expected in ("09:00–10:30", "15 мин · Разбор примера", "75 мин · Практика", "два запроса", "INNER JOIN", "LEFT JOIN",
                         "SQL-файле", "поясните", "Корректность запросов — 6", "Сравнение результатов — 4",
                         "[Практикум по базам данных, Практика 4](/api/materials?source=db%2Fpracticum%23practice-4)"):
            self.assertIn(expected, result["answer"])
        self.assertEqual([e["tool"] for e in result["trace"]], ["get_schedule", "search_course", "save_draft"])
        self.assertEqual(result["trace"][0]["lesson_id"], assignment["lessonId"])
        self.assertEqual(result["trace"][1]["source_ids"], assignment["sourceIds"])
        edited = self.post("homework/save", {**assignment, "title": "Подготовка к занятию"})["assignment"]
        self.assertEqual(edited["plan"], assignment["plan"])

    def test_homework_retries_teacher_agenda_and_missing_rubric_before_persisting(self):
        lesson = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Физика жидкостей", "group": "Ф-31", "topic": "Температура воды",
            "start": "2026-12-03T09:00:00+09:00", "end": "2026-12-03T10:30:00+09:00"})
        body = ("Измеряйте температуру воды каждые 10 минут. Постройте график и обоснуйте, "
                "на каком участке вода остывала быстрее всего.")
        criteria = [{"title": "График построен по измерениям студента", "max": 4},
                    {"title": "Вывод подкреплён сравнением двух участков", "max": 3}]
        valid = {"title": "Остывание воды", "body": body, "format": "Отчёт с таблицей и графиком", "criteria": criteria}
        agenda = "\n\nЭтапы (минуты, сумма 90):\n1. Разбор цели — 15 мин.\n2. Обсуждение на паре — 75 мин."
        for include_plan, request in ((False, "Составь домашнее задание"), (True, "Составь план практики и домашнее задание")):
            with self.subTest(include_plan=include_plan):
                invalid = [{"body": body + agenda}, {"criteria": []}, {"format": "Оформите отчёт в течение занятия."}]
                with patch.object(LocalModel, "complete", side_effect=model_draft(
                        valid, include_lesson_plan=include_plan, rejected_versions=invalid)):
                    reply = self.post("ask", {"question": request + " по теме «Температура воды» для Ф-31",
                                              "model": ClassroomFixtureModel.identifier, "day": "2026-12-03"})
                self.assertIn("homeworkId", reply, reply)
                assignment = self.post("homework/detail", {"id": reply["homeworkId"]})["assignment"]
                self.assertEqual(assignment["lessonId"], lesson["id"])
                self.assertEqual(assignment["body"], body)
                self.assertEqual(assignment["format"], valid["format"])
                self.assertEqual(assignment["criteria"], criteria)
                self.assertIn("Сверьте шкалу перед публикацией", reply["answer"])
                self.assertNotIn("Источник критериев", reply["answer"])
                self.assertIn("Черновик домашнего задания", reply["answer"])
                self.assertIsNone(assignment["dueAt"])
                self.assertIsNone(assignment["publicationId"])
                self.assertEqual(bool(assignment.get("plan")), include_plan)
                self.assertEqual(bool(assignment.get("learningOutcomes")), include_plan)
                self.assertEqual("План занятия" in reply["answer"], include_plan)
                self.assertEqual([e["status"] for e in reply["trace"] if e["tool"] == "save_draft"],
                                 ["invalid_arguments", "invalid_arguments", "invalid_arguments", "ok"])
        self.assertEqual(len(self.post("homework/list", {})["assignments"]), 2)

    def test_source_controls_homework_rubric_and_deliverables_in_both_student_fields(self):
        sql_body = ("Напишите INNER JOIN и LEFT JOIN к одним таблицам. В комментариях к запросам объясните, "
                    "какие строки встречаются только во втором результате.")
        csv_body = ("Сдайте в CSV результат SQL JOIN таблиц продаж и товаров по ключам products.id и sales.item_id "
                    "по данным из исходного файла raw.xlsx.")
        unofficial_rubric = ("\nКритерии (максимум 10 баллов): INNER JOIN — 4 балла, LEFT JOIN — 4 балла, "
                             "пояснение — 2 балла.")
        proposed = [{"title": "Соединение по идентификатору товара", "max": 4}]
        source_rubric = [{"title": "Корректность запросов", "max": 6}, {"title": "Сравнение результатов", "max": 4}]
        for group, body, file_format, invalid, rubric in (
            ("ИС-21", sql_body, ".sql", [{"body": sql_body + unofficial_rubric},
                                        {"format": "SQL-файл (.sql) + текстовый отчёт до 200 слов."},
                                        {"format": "SQL-файл с запросами и отдельным текстовым пояснением (до 1 страницы)."}],
             source_rubric),
            ("ПИ-22", csv_body, "CSV", [{"body": csv_body + " Отдельно приложите запрос в файле query.txt."},
                                       {"body": csv_body + " Сдайте CSV и приложите исходный файл raw.xlsx."}], proposed),
        ):
            with self.subTest(group=group):
                valid = {"title": "Соединение таблиц", "body": body, "format": file_format, "criteria": rubric}
                with patch.object(LocalModel, "complete", side_effect=model_draft(
                        valid, include_lesson_plan=False, rejected_versions=invalid)):
                    reply = self.post("ask", {"question": f"Составь домашнее задание по JOIN для {group}",
                                              "model": ClassroomFixtureModel.identifier, "day": "2026-12-02"})
                self.assertIn("homeworkId", reply, reply)
                self.assertEqual([e["status"] for e in reply["trace"] if e["tool"] == "save_draft"],
                                 ["invalid_arguments"] * len(invalid) + ["ok"])
                draft = self.post("homework/detail", {"id": reply["homeworkId"]})["assignment"]
                self.assertEqual(draft["version"], 1)
                self.assertEqual(draft["body"], body)
                self.assertEqual(draft["criteria"], rubric)
                self.assertIn(file_format.casefold(), draft["format"].casefold())
                if group == "ИС-21":
                    self.assertEqual(draft["format"], "Сдайте оба запроса в одном SQL-файле (.sql).")
                for forbidden in ("4 балла, left join", "текстовый отчёт", "query.txt"):
                    self.assertNotIn(forbidden, reply["answer"].casefold())
                    self.assertNotIn(forbidden, draft["format"].casefold())
                self.assertIsNone(draft["publicationId"])
        self.assertEqual(len(self.post("homework/list", {})["assignments"]), 2)

    def test_chat_draft_and_review(self):
        chat = {"question": "Подготовь практику по JOIN для ИС-21", "model": ClassroomFixtureModel.identifier, "day": "2026-12-02",
                "homeworkRequestId": str(uuid4())}
        result = self.post("ask", chat)
        self.assertEqual(result["homeworkId"], self.post("ask", chat)["homeworkId"])
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertIn("90 минут", result["answer"])
        self.assertEqual([criterion["max"] for criterion in draft["criteria"]], [6, 4])
        self.assertIn("## План занятия (90 минут)", result["answer"])
        self.assertIn("**Тема:** SQL JOIN", result["answer"])
        self.assertIn("**Этапы и работа студентов**", result["answer"])
        self.assertIn("## Черновик домашнего задания", result["answer"])
        self.assertIn("**Условие · предложение преподавателю**", result["answer"])
        self.assertIn("Источник критериев и формата сдачи — [", result["answer"])
        self.assertIn("максимум 10 б.", result["answer"])
        self.assertTrue(result["answer"].endswith("К какой дате и времени студентам нужно сдать работу?"))
        self.assertEqual(draft["sourceIds"], ["db/practicum#practice-4"])
        source = "SELECT * FROM a INNER JOIN b ON a.id=b.id;"
        review = self.post("homework/analyze", {"id": draft["id"], "version": draft["version"],
                                               "model": ClassroomFixtureModel.identifier, "text": source, "filename": "test.sql"})["review"]
        self.assertEqual(review["items"][0]["lines"], [1])
        self.assertIn("LEFT JOIN", review["items"][0]["comment"])
        self.assertEqual([item["score"] for item in review["items"]], [3, 0])
        review["items"][0]["score"] = 2
        saved = self.post("homework/save-review", {**review, "summary": "Добавьте второй запрос."})["review"]
        self.assertEqual(saved["items"][0]["score"], 2)
        self.assertEqual(saved["assignmentVersion"], 1)
        self.assertEqual([item["id"] for item in self.post("homework/detail", {"id": draft["id"]})["reviews"]],
                         [saved["id"]])
        self.assertEqual(self.post("homework/get-review", {"assignmentId": draft["id"], "id": saved["id"]})["review"],
                         saved)

    def test_class_time_cannot_be_allocated_to_homework_done_after_class(self):
        condition = {"title": "Сопоставление", "body": "Выполните два запроса и сравните строки.",
                     "format": ".sql", "criteria": []}
        home_stage = {"title": "Выполнить задание вне аудитории", "activity": "Самостоятельно написать запросы.",
                      "minutes": 90}
        in_class = {"body": "Что сделать на занятии (работа в паре): выполните два запроса и сравните результаты."}
        with patch.object(LocalModel, "complete", side_effect=model_draft(
                condition, invalid_plan=[home_stage], rejected_versions=[in_class])):
            reply = self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21",
                                      "model": ClassroomFixtureModel.identifier, "day": "2026-12-02"})
        self.assertEqual([step["status"] for step in reply["trace"] if step["tool"] == "save_draft"],
                         ["invalid_arguments", "ok"])
        record = self.post("homework/detail", {"id": reply["homeworkId"]})["assignment"]
        self.assertEqual(sum(stage["minutes"] for stage in record["plan"]), 90)
        self.assertNotIn(home_stage, record["plan"])
        self.assertEqual(record["body"], condition["body"])
        self.assertIn("Обсудить решения в группе", reply["answer"])

    def test_chat_finds_group_lesson_outside_selected_day(self):
        now = datetime.fromisoformat("2026-12-03T17:28:53+09:00")
        with patch("teaching_assistant.web.server_time", return_value=now):
            result = self.post("ask", {"question": "Подготовь практику по JOIN для ПИ-22",
                                       "model": ClassroomFixtureModel.identifier, "day": "2026-12-03"})
        self.assertIn("homeworkId", result, result)
        self.assertIn("02.12.2026", result["answer"])
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual((draft["courseId"], draft["group"]), ("analytics", "ПИ-22"))
        self.assertEqual(draft["sourceIds"], ["analytics/guide#topic-4"])
        self.assertIsNone(draft["dueAt"])
        self.assertRegex(result["answer"].casefold(), r"срок|дат[еу] и врем")
        self.assertIsNone(draft["publicationId"])

    def test_chat_offers_dated_options_and_keeps_chosen_lesson(self):
        future = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ИС-21", "topic": "SQL JOIN",
            "start": "2026-12-07T10:00:00+09:00", "end": "2026-12-07T11:05:00+09:00"})
        prompt = {"question": "Подготовь практику по JOIN для ИС-21 до 8 декабря в 18:00",
                  "model": ClassroomFixtureModel.identifier, "day": "2026-12-04"}
        options = self.post("ask", prompt)
        self.assertNotIn("homeworkId", options)
        self.assertEqual(len(options["homeworkOptions"]), 2, options)
        old, new = options["homeworkOptions"]
        self.assertIn("02.12.2026", old["label"])
        self.assertIn("07.12.2026", new["label"])
        self.assertEqual(new["lesson"], future["id"])
        result = self.post("ask", {**prompt, "homeworkLesson": new["lesson"]})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["lessonId"], future["id"])
        self.assertEqual(draft["dueAt"], "2026-12-08T18:00:00+09:00")
        self.assertIn("65 минут", result["answer"])

    def test_chat_respects_explicit_lesson_date_and_group(self):
        prompt = {"model": ClassroomFixtureModel.identifier, "day": "2026-12-03"}
        dated = self.post("ask", {**prompt, "question": "Подготовь практику по JOIN для ИС-21 на 2 декабря"})
        self.assertIn("homeworkId", dated, dated)
        for question in (
            "Подготовь практику по JOIN для ИС-21 на завтра",
            "Подготовь практику по JOIN для ПИ-22 в пятницу",
            "Подготовь практику по JOIN для ИС-21 на следующей неделе",
            "Подготовь практику по JOIN для ИС-21 и ПИ-22",
            "Подготовь практику по JOIN для ИС-22",
        ):
            with self.subTest(question=question):
                result = self.post("ask", {**prompt, "question": question})
                self.assertNotIn("homeworkId", result)
                self.assertEqual(result["homeworkOptions"], [])

    def test_chat_prefers_requested_topic_to_an_unrelated_lesson_today(self):
        lesson = self.post("calendar/save", {"id": "personal:" + str(uuid4()), "revision": 0,
            "course": "Базы данных", "group": "ИС-21", "topic": "Нормализация",
            "start": "2026-12-07T10:00:00+09:00", "end": "2026-12-07T11:05:00+09:00"})
        condition = {"title": "Нормализация", "body": "Разложите таблицу на две и укажите ключи.",
                     "format": "Схема таблиц с пояснением", "criteria": [{"title": "Определены ключи таблиц", "max": 3}]}
        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), patch.object(
            LocalModel, "complete", side_effect=model_draft(condition),
        ):
            result = self.post("ask", {"question": "Подготовь практику по нормализации для ИС-21",
                                       "model": "fixture", "day": "2026-12-04"})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["lessonId"], lesson["id"])
        self.assertIn("65 минут", result["answer"])

    def test_chat_searches_only_the_named_course_on_other_dates(self):
        result = self.post("ask", {"question": "Подготовь практику по JOIN по курсу «Анализ данных»",
                                   "model": ClassroomFixtureModel.identifier, "day": "2026-12-03"})
        self.assertIn("homeworkId", result, result)
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual((draft["courseId"], draft["group"]), ("analytics", "ПИ-22"))

    def test_live_planning_note_cannot_be_saved_as_a_student_exercise(self):
        lesson = {"id": "personal:" + str(uuid4()), "revision": 0, "course": "Учебный курс", "group": "ИС-21",
                  "topic": "JOIN", "room": "404", "start": "2026-12-03T23:51:00+09:00",
                  "end": "2026-12-04T01:21:00+09:00"}
        self.post("calendar/save", lesson)
        planned = {"title": "Практика по JOIN", "body": "Подготовить черновик практического задания по теме JOIN. "
                    "Конкретные материалы будут добавлены после согласования источников.",
                    "format": "", "criteria": []}
        models = ModelDirectory(default_id="fixture", discover=False)
        prompt = {"question": "Подготовь практику\nпо JOIN для ИС-21", "day": "2026-12-03"}
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(
            LocalModel, "complete", side_effect=model_draft(planned),
        ):
            self.post("ask", {**prompt, "model": "fixture"}, 502)
        self.assertEqual(self.post("homework/list", {})["assignments"], [])

    def test_student_facing_model_condition_is_kept(self):
        condition = "Напишите INNER JOIN и LEFT JOIN для таблиц из практикума и сравните результаты."
        ready = {"title": "Практика SQL", "body": condition, "format": "Один файл .sql",
                 "criteria": [{"title": "Корректность запросов", "max": 6}, {"title": "Сравнение результатов", "max": 4}]}
        with patch.object(self.server.RequestHandlerClass, "models", ModelDirectory(default_id="fixture", discover=False)), patch.object(
            LocalModel, "complete", side_effect=model_draft(ready),
        ):
            result = self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21", "day": "2026-12-02",
                                       "model": "fixture"})
        draft = self.post("homework/detail", {"id": result["homeworkId"]})["assignment"]
        self.assertEqual(draft["body"], condition)
        self.assertEqual(draft["criteria"], ready["criteria"])
        self.assertEqual(draft["sourceIds"], ["db/practicum#practice-4"])

    def test_live_tools_require_the_selected_course_and_the_scheduled_duration(self):
        condition = {"title": "Сопоставление", "body": "Выполните два запроса и сравните наборы строк.",
                     "format": ".sql", "criteria": []}
        generate = model_draft(condition)
        attempted_minutes = []
        def attempts(messages, tools, **kwargs):
            if kwargs.get("json_mode"):
                response = generate(messages, tools, **kwargs)
                generated = loads(response["content"])
                if not attempted_minutes:
                    generated["plan"][0]["minutes"] += 1
                attempted_minutes.append(sum(stage["minutes"] for stage in generated["plan"]))
                return {"content": dumps(generated)}
            results = [loads(m["content"]) for m in messages if m["role"] == "tool"]
            if not results:
                return {"role": "assistant", "tool_calls": [{"id": "early", "type": "function",
                        "function": {"name": "search_course", "arguments": '{"course_id":"db"}'}}]}
            # The fixture that generates well-formed calls reads observations, as a real model would.
            successes = [m for m in messages if m["role"] != "tool" or "error" not in loads(m["content"])]
            response = generate(successes, tools, **kwargs)
            fn = response["tool_calls"][0]["function"]
            args = loads(fn["arguments"])
            if len(results) == 2:
                args["course_id"] = "analytics"
            fn["arguments"] = dumps(args, ensure_ascii=False)
            return response
        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(LocalModel, "complete", side_effect=attempts):
            result = self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21",
                                       "model": "fixture", "day": "2026-12-02"})
        self.assertEqual([(e["tool"], e["status"]) for e in result["trace"]], [
            ("search_course", "invalid_arguments"), ("get_schedule", "ok"), ("search_course", "invalid_arguments"),
            ("search_course", "ok"), ("save_draft", "ok")])
        self.assertEqual(attempted_minutes, [91, 90])
        self.assertEqual(len(self.post("homework/list", {})["assignments"]), 1)

    def test_live_plain_text_claim_cannot_create_a_draft(self):
        models = ModelDirectory(default_id="fixture", discover=False)
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(
            LocalModel, "complete", return_value={"role": "assistant", "content": "Готово, я всё сохранил."},
        ):
            self.post("ask", {"question": "Подготовь практику по JOIN для ИС-21",
                              "model": "fixture", "day": "2026-12-02"}, 502)
        self.assertEqual(self.post("homework/list", {})["assignments"], [])

    def test_wrong_recipient_and_conflicting_sources(self):
        self.post("homework/save", {"id": str(uuid4()), "version": 0, "title": "JOIN", "courseId": "db",
                                    "group": "ПИ-22", "body": "Текст", "format": ".sql", "criteria": []}, 404)
        choice = self.post("ask", {"question": "Подготовь задание по JOIN", "model": ClassroomFixtureModel.identifier, "day": "2026-12-02"})
        self.assertEqual(choice["choices"], ["ИС-21", "ПИ-22"])
        self.assertNotIn("homeworkId", choice)

    def test_guest_and_conflict_with_methodical_source(self):
        self.post("homework/list", {}, 401, self.profile(registered=False))
        with connect(self.dsn) as db:
            document = db.execute("SELECT id FROM catalog_documents WHERE course_id='db'").fetchone()["id"]
            db.execute("INSERT INTO catalog_sections(source_id, document_id, heading, content) VALUES (%s,%s,%s,%s)",
                       ("db/practicum#pdf", document, "Версия PDF", "SQL JOIN. Сдайте работу в формате PDF."))
        prompt = {"question": "Подготовь практику по JOIN для ИС-21 на 02.12.2026 в 09:00",
                  "model": ClassroomFixtureModel.identifier, "day": "2026-12-02"}
        pending = self.post("ask", prompt)
        self.assertNotIn("homeworkId", pending)
        self.assertEqual(len(pending["sources"]), 2)
        with patch("teaching_assistant.web.server_time", return_value=datetime.fromisoformat("2026-12-02T08:30:00+09:00")):
            saved = self.post("ask", {**prompt, "homeworkSource": "db/practicum#practice-4"})
        draft = self.post("homework/detail", {"id": saved["homeworkId"]})["assignment"]
        self.assertIsNone(draft["dueAt"])
        change = self.post("ask", {
            "question": "Назначь срок сдачи 06.12.2026 в 18:00 и опубликуй задание",
            "model": ClassroomFixtureModel.identifier, "homeworkId": draft["id"],
        })
        self.assertEqual(change["homeworkId"], draft["id"])
        draft = self.post("homework/detail", {"id": draft["id"]})["assignment"]
        self.assertEqual(change["homeworkPreviewVersion"], draft["version"])
        self.assertEqual(draft["dueAt"], "2026-12-06T18:00:00+09:00")
        self.assertIsNone(draft["publicationId"])

    def test_selecting_the_uploaded_join_material_sets_pdf_and_preserves_its_heading(self):
        body = "# Вариант практики по JOIN\n\nСравните результаты двух запросов. Сохраните результат в PDF."
        upload = self.post("course-materials/upload", {
            "courseId": "db", "filename": "Практика.md", "content": b64encode(body.encode()).decode(),
        })["material"]
        pdf_id = upload["id"] + "#1"
        prompt = {"question": "Подготовь практику по JOIN для ИС-21 на 02.12.2026 в 09:00",
                  "model": ClassroomFixtureModel.identifier, "day": "2026-12-02"}
        pending = self.post("ask", prompt)
        self.assertNotIn("homeworkId", pending)
        choices = {option["source"]: option for option in pending["homeworkOptions"]}
        self.assertEqual(set(choices), {"db/practicum#practice-4", pdf_id})
        submitted_format = "Отчёт в формате PDF, до двух страниц"
        model = model_draft({"title": "Сравнение JOIN", "body": "Выполните два запроса и сравните результаты.",
                             "format": submitted_format, "criteria": [{"title": "Сопоставлены результаты", "max": 4}]})
        with patch.object(LocalModel, "complete", side_effect=model):
            saved = self.post("ask", {**prompt, "homeworkLesson": choices[pdf_id]["lesson"], "homeworkSource": pdf_id})
        detail = self.post("homework/detail", {"id": saved["homeworkId"]})
        self.assertEqual(detail["assignment"]["format"], submitted_format)
        self.assertEqual(detail["sources"], [
            {"id": pdf_id, "document": "Практика.md", "section": "Вариант практики по JOIN"},
        ])

    def test_partial_deadline_survives_manual_edits_and_a_separate_publication_request(self):
        draft = self.post("ask", {"model": ClassroomFixtureModel.identifier, "day": "2026-12-02",
                                  "question": "Подготовь практику по JOIN для ИС-21 до 10 декабря 2026."})
        ref = {"id": draft["homeworkId"]}
        assignment = self.post("homework/detail", ref)["assignment"]
        self.assertEqual(assignment.pop("requestedDueDate"), "2026-12-10")
        self.post("homework/save", {**assignment, "title": "Сравнение JOIN"})
        response = self.post("ask", {"model": ClassroomFixtureModel.identifier, "homeworkId": ref["id"], "question": "Опубликуй"})
        self.assertIn("На какое время 10.12.2026", response["answer"])
        assignment = self.post("homework/detail", ref)["assignment"]
        self.assertIsNone(assignment["dueAt"])
        self.assertIsNone(assignment["publicationId"])

    def test_contest_reviews_require_explicit_synthetic_attestation_on_every_request(self):
        draft = self.draft()
        models = AccountModels()
        payload = {"id": draft["id"], "version": draft["version"], "text": "SELECT 1;", "filename": "synthetic.sql"}
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(models, "select") as select:
            for marker in (None, False, 1, "true"):
                for identifier in (None, "demo", *CHAT_MODELS):
                    request = {**payload, "model": identifier}
                    if marker is not None:
                        request["synthetic"] = marker
                    self.assertEqual(self.post("homework/analyze", request, 422)["code"], "synthetic_work_required")
            self.post("homework/analyze", {**payload, "model": "not-allowed", "synthetic": True}, 422)
            self.post("homework/analyze", {**payload, "model": DEFAULT_CHAT_MODEL, "synthetic": True}, 404, self.other)
            self.post("homework/analyze", {**payload, "version": 999, "synthetic": True}, 409)
            select.assert_not_called()
        result = {"items": [{"criterion": 1, "strengths": [{"finding": "Запрос прочитан.", "quote": "SELECT 1;"}],
                             "shortcomings": "", "score": 6}]}
        with (patch.object(self.server.RequestHandlerClass, "models", models),
              patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}),
              patch.object(ContestModel, "complete", autospec=True, return_value={"content": dumps(result)}) as provider):
            for identifier in CHAT_MODELS:
                saved = self.post("homework/analyze", {**payload, "model": identifier, "synthetic": True})["review"]
                selected, messages, _ = provider.call_args.args
                self.assertEqual(selected.identifier, identifier)
                self.assertEqual(loads(messages[-1]["content"])["submission"]["numbered_text"], "1\tSELECT 1;")
                self.assertNotIn(payload["filename"], messages[-1]["content"])
                self.assertEqual(saved["items"], [{"comment": "Выполнено\nЗапрос прочитан.\n«SELECT 1;»",
                                                   "score": 6, "lines": [1]}])
            self.assertEqual(provider.call_count, len(CHAT_MODELS))

    def test_jury_reviews_are_limited_to_the_jury_model(self):
        draft = self.draft()
        models = AccountModels("local-test", hosted_mode="mixed")
        with connect(self.dsn) as db:
            db.execute("INSERT INTO demo_accounts(profile_id) VALUES (%s)", (self.owner["X-Account-Id"],))
        payload = {"id": draft["id"], "version": draft["version"], "text": "SELECT 1"}
        with (patch.object(self.server.RequestHandlerClass, "models", models),
              patch.object(models, "select", return_value=ClassroomFixtureModel()) as select):
            for model in (*[k for k in CHAT_MODELS if k != DEFAULT_CHAT_MODEL], models.local_id):
                self.assertEqual(self.post("homework/analyze", {**payload, "model": model, "synthetic": True}, 422)["code"],
                                 "homework_model")
            self.post("homework/analyze", payload, 422)
            select.assert_not_called()
            self.post("homework/analyze", {**payload, "synthetic": True})
            select.assert_called_once_with(DEFAULT_CHAT_MODEL)

    def test_revoked_course_cannot_send_a_historical_assignment_for_review(self):
        draft = self.draft()
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s AND course_id='db'",
                       (self.owner["X-Account-Id"],))
        self.assertEqual(self.post("homework/detail", {"id": draft["id"]})["assignment"]["id"], draft["id"])
        models = AccountModels()
        with patch.object(self.server.RequestHandlerClass, "models", models), patch.object(models, "select") as select:
            self.post("homework/analyze", {"id": draft["id"], "version": draft["version"], "text": "SELECT 1",
                                           "model": DEFAULT_CHAT_MODEL, "synthetic": True}, 404)
            select.assert_not_called()

    def test_chat_finds_owned_homework_and_keeps_the_selected_assignment_for_the_attachment(self):
        first = self.draft(title="Практика 4 — JOIN", group="ИС-21", body="Критерии для ИС-21.")
        second = self.draft(title="Практика 4 — JOIN", courseId="analytics", group="ПИ-22", body="Критерии для ПИ-22.")
        self.draft(title="Практика 40 — SQL")
        self.post("homework/save", {
            "id": str(uuid4()), "version": 0, "title": "Практика 4 — чужое задание", "courseId": "db",
            "group": "ИС-21", "body": "Чужое условие", "criteria": [],
        }, session=self.other)

        def complete(messages, tools, **options):
            observations = [loads(message["content"]) for message in messages if message["role"] == "tool"]
            if observations:
                self.assertEqual(observations[-1]["assignment"]["group"], "ПИ-22")
                self.assertEqual(observations[-1]["assignment"]["body"], "Критерии для ПИ-22.")
                return {"content": "Для этого задания нужен второй запрос."}
            self.assertTrue(options["require_tool"])
            question = messages[-1]["content"]
            args = {"query": "практика 4"} if "практику" in question else {}
            if "ПИ-22" in question:
                args["group"] = "ПИ-22"
            return {"role": "assistant", "tool_calls": [{"id": "search", "type": "function",
                    "function": {"name": "find_homework", "arguments": dumps(args)}}]}

        with patch.object(LocalModel, "complete", side_effect=complete):
            ctx = {"chatId": str(uuid4()), "homeworkId": first["id"], "homeworkVersion": first["version"]}
            choices = self.post("ask", {**ctx, "question": "Проверь практику 4",
                                "attachment": {"filename": "work.sql", "content": b64encode(b"SELECT 1;").decode()}})
            self.assertIn("ИС-21", choices["answer"])
            self.assertIn("ПИ-22", choices["answer"])
            self.assertNotIn("чужое", choices["answer"])
            self.assertNotIn("Практика 40", choices["answer"])
            self.assertTrue(choices["homeworkReviewUnbound"])
            number = next(line.split(".", 1)[0] for line in choices["answer"].splitlines() if "ПИ-22" in line)
            ctx["attachmentId"] = choices["attachmentId"]
            unbound = self.post("ask", {**ctx, "question": "Установи срок для ПИ-22 на 9 декабря 2030 в 12:00"})
            self.assertIn(second["id"], [option["id"] for option in unbound["homeworkOptions"]])
            self.assertNotIn("homeworkId", unbound)
            reviewed = self.post("ask", {**ctx, "question": number})
            self.assertIn("Для этого задания нужен второй запрос.", reviewed["answer"])
            self.assertIn("ПИ-22", reviewed["answer"])
            self.assertEqual(reviewed["attachmentId"], ctx["attachmentId"])
            self.assertEqual((reviewed["homeworkId"], reviewed["homeworkVersion"]), (second["id"], second["version"]))
            clarified = self.post("ask", {**ctx, "question": "Какой второй запрос?"})
            self.assertIn("Для этого задания нужен второй запрос.", clarified["answer"])
            by_group = self.post("ask", {"chatId": str(uuid4()), "question": "Проверь практику 4 для ПИ-22",
                                "attachment": {"filename": "work.txt", "content": b64encode(b"SELECT 1;").decode()}})
            self.assertIn("Для этого задания нужен второй запрос.", by_group["answer"])

            # Even an older client can still send the first draft ID after selecting the second by number.
            changed = self.post("ask", {**ctx, "question": "Установи срок сдачи на 9 декабря 2030 в 12:00"})
            self.assertEqual(changed["homeworkId"], second["id"])
            self.assertIsNone(self.post("homework/detail", {"id": first["id"]})["assignment"]["dueAt"])
            ref = {"id": second["id"], "version": changed["homeworkVersion"]}
            preview = self.post("homework/preview", ref)
            self.assertEqual(preview["assignment"]["dueAt"], "2030-12-09T12:00:00+09:00")
            published = self.post("homework/confirm", {**ref, "token": preview["token"]})["assignment"]
            self.post("ask", {**ctx, "question": "Какой второй запрос?"})
            refused = self.post("ask", {**ctx, "question": "Установи срок на 10 декабря 2030 в 14:00"})
            self.assertEqual(refused["publicationId"], published["id"])
            latest = self.post("homework/detail", {"id": second["id"]})["assignment"]
            self.assertEqual((latest["dueAt"], latest["version"]), (published["dueAt"], published["version"]))
            self.assertIsNone(self.post("homework/detail", {"id": first["id"]})["assignment"]["dueAt"])
            # The cache can no longer establish which assignment the attachment was reviewing.
            with patch.object(self.server.RequestHandlerClass.attachments, "clock", return_value=float("inf")):
                expired = self.post("ask", {**ctx, "question": "Установи срок для ИС-21 на 11 декабря 2030 в 11:00"})
            self.assertIn(first["id"], [option["id"] for option in expired["homeworkOptions"]])
            self.assertNotIn("homeworkId", expired)
            self.assertIsNone(self.post("homework/detail", {"id": first["id"]})["assignment"]["dueAt"])

    def test_chat_reviews_latest_available_homework_when_no_assignment_is_named(self):
        self.draft(title="Предыдущее задание")
        self.draft(title="Последнее задание", body="Сравните результаты соединений.")
        self.draft(title="Новое объявление", kind="announcement")
        self.post("homework/save", {
            "id": str(uuid4()), "version": 0, "title": "Чужое задание", "courseId": "db",
            "group": "ИС-21", "body": "Чужое условие", "criteria": [],
        }, session=self.other)

        def complete(messages, tools, **options):
            if messages[-1]["role"] == "tool":
                result = loads(messages[-1]["content"])
                self.assertEqual(result["assignment"]["title"], "Последнее задание")
                self.assertEqual(result["assignment"]["body"], "Сравните результаты соединений.")
                return {"content": "Добавьте сравнение результатов."}
            self.assertTrue(options["require_tool"])
            return {"role": "assistant", "tool_calls": [{"id": "latest", "type": "function",
                    "function": {"name": "find_homework", "arguments": "{}"}}]}

        with patch.object(LocalModel, "complete", side_effect=complete):
            response = self.post("ask", {"chatId": str(uuid4()), "question": "Проверь ДЗ",
                                 "attachment": {"filename": "work.sql", "content": b64encode(b"SELECT 1;").decode()}})
        self.assertIn("Задание «Последнее задание»", response["answer"])
        self.assertIn("Добавьте сравнение результатов.", response["answer"])

    def published(self, **fields):
        due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        draft = self.draft(dueAt=due, **fields)
        ref = {"id": draft["id"], "version": draft["version"]}
        token = self.post("homework/preview", ref)["token"]
        return self.post("homework/confirm", {**ref, "token": token})["assignment"]

    def test_student_link_is_scoped_single_use_and_visible_only_to_owner(self):
        draft = self.draft()
        self.post("homework/create-link", {"id": draft["id"], "label": "ИС-21-01"}, 409)
        assignment = self.published()
        other_assignment = self.published()
        data = {"id": assignment["id"], "label": "ИС-21-01"}
        self.post("homework/create-link", data, 404, self.other)
        created = self.post("homework/create-link", data)
        token = created["token"]
        code, result, headers = self.call("/api/submit/view", {"token": token}, self.other)
        self.assertEqual(code, 200, result)
        self.assertEqual(set(result["assignment"]), {"title", "body", "format", "dueAt", "criteria"})
        self.assertEqual(result["status"], "ready")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn(data["label"], str(result))
        record = {"token": token, "text": "SELECT 1;", "filename": "example.sql"}
        code, _, _ = self.call("/api/submit/work", record, {"Origin": "https://example.invalid"})
        self.assertEqual(code, 403)
        self.assertEqual(self.call("/api/submit/work", {**record, "filename": "example.html"})[0], 400)
        self.assertEqual(self.call("/api/submit/work", {**record, "id": other_assignment["id"]})[0], 400)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.call("/api/submit/work", record)[:2], range(2)))
        self.assertEqual(results, [(200, {"status": "submitted"})] * 2)
        self.assertEqual(self.call("/api/submit/work", {**record, "text": "SELECT 2;"})[0], 409)
        self.assertEqual(self.call("/api/submit/view", {"token": token})[1], {"status": "submitted"})
        links = self.post("homework/links", {"id": assignment["id"]})["links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["status"], "submitted")
        self.assertNotIn("token", links[0])
        self.assertNotIn("text", links[0])
        ref = {"id": assignment["id"], "linkId": links[0]["id"]}
        self.post("homework/submission", ref, 404, self.other)
        self.post("homework/submission", {**ref, "id": other_assignment["id"]}, 404)
        self.assertEqual(self.post("homework/submission", ref)["submission"]["text"], "SELECT 1;")

    def test_revoked_and_expired_links_have_no_public_payload(self):
        assignment = self.published()
        ref = {"id": assignment["id"], "label": "ИС-21-02"}
        issued = self.post("homework/create-link", ref)
        self.post("homework/revoke-link", {"id": assignment["id"], "linkId": issued["link"]["id"]})
        expired = self.post("homework/create-link", ref)
        with connect(self.dsn) as db:
            db.execute("UPDATE homework_submission_links SET expires_at = now() - interval '1 minute' WHERE id=%s",
                       (expired["link"]["id"],))
        failure = self.call("/api/submit/view", {"token": "invalid"})[:2]
        self.assertEqual(failure[0], 404)
        for token in (issued["token"], expired["token"]):
            self.assertEqual(self.call("/api/submit/view", {"token": token})[:2], failure)
            self.assertEqual(self.call("/api/submit/work", {"token": token, "text": "SELECT 1;"})[:2], failure)
        third = self.post("homework/create-link", {**ref, "label": "ИС-21-03"})
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s AND course_id='db'",
                       (self.owner["X-Account-Id"],))
        self.assertEqual(self.call("/api/submit/view", {"token": third["token"]})[:2], failure)

    def test_student_page_has_own_entry_point_and_strict_response_headers(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "submit"
            path.mkdir()
            (path / "index.html").write_text("<!doctype html><title>Студенческая форма</title>", encoding="utf-8")
            with patch("teaching_assistant.web.STATIC", Path(directory)):
                connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
                try:
                    connection.request("GET", "/submit/")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
                    self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
                    self.assertIsNone(response.getheader("Set-Cookie"))
                    self.assertIn("Студенческая форма", response.read().decode("utf-8"))
                finally:
                    connection.close()
