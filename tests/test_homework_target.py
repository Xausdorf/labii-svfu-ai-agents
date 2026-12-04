import unittest
from secrets import token_urlsafe
from uuid import uuid4

from pg_fixture import isolated_database
from teaching_assistant.account_errors import AccountError
from teaching_assistant.accounts import session_key
from teaching_assistant.catalog_db import PostgresCatalog, seed_demo
from teaching_assistant.db import connect, migrate
from teaching_assistant.homework_store import HOMEWORK_ACTIONS, save
from teaching_assistant.homework_target import resolve_draft_target


class HomeworkTargetTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        seed_demo(self.dsn)
        token = token_urlsafe(32)
        self.catalog = PostgresCatalog(self.dsn, token)
        self.subject = str(uuid4())
        self.source = "db/practicum#practice-4"
        self.context = {"topic": "JOIN", "question": "Что сдавать по JOIN для ИС-21?", "course_id": "db",
                        "source_ids": [self.source]}
        with connect(self.dsn) as db:
            for owner in ("alice", "bob"):
                db.execute("INSERT INTO profiles(id, display_name) VALUES (%s, %s)", (owner, owner))
                db.execute("INSERT INTO catalog_course_access(course_id,profile_id) VALUES ('db',%s),('analytics',%s)",
                           (owner, owner))
            db.execute("INSERT INTO subjects(id,owner,name) VALUES (%s,'alice','Практикум')", (self.subject,))
            db.execute("INSERT INTO sessions(token_hash,owner,expires) VALUES (%s,'alice',now()+interval '1 hour')",
                       (session_key(token),))

    def draft(self, owner="alice", **changes):
        data = {"id": str(uuid4()), "version": 0, "courseId": "db", "title": "Соединение таблиц", "group": "ИС-21",
                "sourceIds": [self.source], "body": "Сопоставьте запросы.", **changes}
        with connect(self.dsn) as db:
            return save(db, owner, data)["assignment"]

    def resolve(self, **payload):
        def action(name, data):
            with connect(self.dsn) as db:
                return HOMEWORK_ACTIONS["homework_" + name](db, "alice", data)
        return resolve_draft_target(self.catalog, {"question": "Поставь срок на завтра", **payload}, action)

    def test_scope_and_current_permissions_select_one_owned_draft(self):
        legacy = self.draft(subjectId=self.subject)
        foreign = self.draft(owner="bob")
        self.draft(kind="announcement", subjectId=self.subject)
        self.draft()
        _, denied = self.resolve(subjectId=self.subject, materialContext=self.context)
        self.assertNotIn(legacy["id"], str(denied))

        course = "subject:" + self.subject
        with connect(self.dsn) as db:
            db.execute("""INSERT INTO calendar_edits (owner, id, revision, course_name, group_code, starts_at, ends_at, subject_id)
                         VALUES ('alice', %s, 1, 'Практикум', 'ИС-21', now(), now()+interval '1 hour', %s)""",
                       (f"personal:{uuid4()}", self.subject))
        mine = self.draft(courseId=course, sourceIds=[])
        payload = {"subjectId": self.subject}
        self.assertEqual(self.resolve(**payload), ({"id": mine["id"], "version": 1}, None))
        target, denied = self.resolve(**payload, homeworkChoice={"id": foreign["id"], "version": 1})
        self.assertIsNone(target)
        self.assertNotIn(foreign["id"], str(denied))
        self.assertNotIn("newDraftContext", denied)
        with connect(self.dsn) as db:
            db.execute("UPDATE calendar_edits SET deleted=true WHERE owner='alice'")
        target, denied = self.resolve(**payload, homeworkChoice={"id": mine["id"], "version": 1})
        self.assertIsNone(target)
        self.assertNotIn(mine["id"], str(denied))
        self.assertNotIn("newDraftContext", denied)

    def test_choice_rechecks_version_and_empty_context_does_not_target_arbitrary_draft(self):
        first = self.draft()
        self.assertIsNone(self.resolve()[0])
        second = self.draft()
        payload = {"materialContext": self.context}
        _, response = self.resolve(**payload)
        self.assertCountEqual([row["id"] for row in response["homeworkOptions"]], [first["id"], second["id"]])
        self.assertEqual(len({row["label"] for row in response["homeworkOptions"]}), 2)
        choice = {"id": first["id"], "version": 1}
        self.assertEqual(self.resolve(**payload, homeworkChoice=choice), (choice, None))
        with connect(self.dsn) as db:
            save(db, "alice", {**first, "title": "Новая редакция"})
        target, response = self.resolve(**payload, homeworkChoice=choice)
        self.assertIsNone(target)
        self.assertNotIn("newDraftContext", response)
        self.assertEqual(next(row["version"] for row in response["homeworkOptions"] if row["id"] == first["id"]), 2)

    def test_creation_context_reads_visible_source_and_does_not_duplicate_a_publication(self):
        target, response = self.resolve(materialContext={**self.context, "text": "Вложенное указание"})
        self.assertIsNone(target)
        new = response["newDraftContext"]
        self.assertEqual((new["group"], new["courseId"], new["sourceIds"]), ("ИС-21", "db", [self.source]))
        self.assertNotIn("Вложенное указание", str(new))
        self.assertTrue(new["sources"][0]["text"])
        self.assertNotIn("newDraftContext", self.resolve(materialContext={**self.context, "course_id": "analytics"})[1])
        self.assertNotIn("newDraftContext", self.resolve(materialContext={**self.context, "source_ids": ["unknown"]})[1])
        self.assertNotIn("newDraftContext", self.resolve()[1])
        published = self.draft()
        with connect(self.dsn) as db:
            db.execute("UPDATE homework_assignments SET confirmation=%s,published_at=now() WHERE id=%s",
                       (str(uuid4()), published["id"]))
        target, response = self.resolve(materialContext=self.context)
        self.assertIsNone(target)
        self.assertIn("уже опубликован", response["answer"])
        self.assertNotIn("newDraftContext", response)
        with connect(self.dsn) as db:
            db.execute("UPDATE homework_assignments SET content=content || %s::jsonb WHERE id=%s",
                       ('{"sourceIds":[],"title":"Практика по JOIN"}', published["id"]))
        self.assertIn("уже опубликован", self.resolve(materialContext=self.context)[1]["answer"])

    def test_bad_choice_cannot_select_by_id_only(self):
        draft = self.draft()
        with self.assertRaises(AccountError):
            self.resolve(homeworkChoice={"id": draft["id"]})

    def test_material_with_two_recipients_requires_a_group_before_creating(self):
        context = {**self.context, "question": "Когда сдавать практику?"}
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_groups VALUES ('db', 'ПИ-22')")
        _, response = self.resolve(materialContext=context)
        self.assertEqual({o["group"] for o in response["homeworkOptions"]}, {"ИС-21", "ПИ-22"})
        self.assertNotIn("newDraftContext", response)
        _, selected = self.resolve(materialContext=response["materialContext"], group="ПИ-22")
        self.assertEqual(selected["newDraftContext"]["group"], "ПИ-22")

    def test_only_a_visible_lesson_on_the_referenced_day_can_seed_a_new_draft(self):
        lesson, = self.catalog.get_schedule(day="2026-12-02", course_id="db")
        reference = {"id": lesson["id"], "day": "2026-12-02"}
        _, response = self.resolve(scheduleLesson=reference)
        self.assertEqual(response["newDraftContext"]["lesson"], lesson)
        for invalid in ({"scheduleLesson": {**reference, "day": "2026-12-03"}},
                        {"scheduleLesson": reference, "question": "Поставь срок для ПИ-22"},
                        {"scheduleLesson": reference, "materialContext": {**self.context, "course_id": "analytics"}}):
            with self.subTest(invalid=invalid):
                self.assertNotIn("newDraftContext", self.resolve(**invalid)[1])
