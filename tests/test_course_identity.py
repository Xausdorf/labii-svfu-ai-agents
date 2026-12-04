import base64
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from pg_fixture import isolated_database
from teaching_assistant.accounts import AccountError, AccountStore
from teaching_assistant.catalog_db import PostgresCatalog, seed_demo
from teaching_assistant.db import connect, migrate


class CourseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        profile, self.token = self.store.request("account")
        self.owner = profile["profile"]["id"]
        _, self.token = self.store.request("register", self.token, {
            "login": "course-teacher", "displayName": "Преподаватель", "password": uuid4().hex,
        }, self.owner)
        self.catalog = PostgresCatalog(self.dsn, self.token)
        self.lesson = {
            "course": "Дискретная математика", "group": "М-31",
            "start": "2026-12-05T09:00:00+09:00", "end": "2026-12-05T10:30:00+09:00",
            "topic": "Частичный порядок",
        }

    def request(self, action, data):
        return self.store.request(action, self.token, data, self.owner)[0]

    def subject(self, name=None):
        ident = str(uuid4())
        self.request("create_subject", {"id": ident, "name": name or self.lesson["course"]})
        return ident, "subject:" + ident

    def upload(self, course):
        return self.request("materials_upload", {
            "courseId": course, "filename": "Практикум.md",
            "content": base64.b64encode("# Частичный порядок\nРазберите диаграмму Хассе.".encode()).decode(),
        })["material"]

    def test_calendar_and_materials_share_course_after_rename(self):
        subject, course = self.subject()
        material = self.upload(course)
        self.request("save_lesson", {
            **self.lesson, "id": "personal:" + str(uuid4()), "revision": 0, "courseId": course,
        })
        self.request("rename_subject", {
            "id": subject, "expectedName": self.lesson["course"], "name": "Алгебра порядка",
        })
        lesson, = self.catalog.get_schedule(day="2026-12-05")
        self.assertEqual((lesson["course_id"], lesson["course"]), (course, "Алгебра порядка"))
        self.assertEqual(self.catalog.list_courses(), [
            {"id": course, "name": "Алгебра порядка", "group": "М-31"},
        ])
        source, = self.catalog.search_course(course_id=lesson["course_id"], query="Хассе")
        self.assertEqual(source["source_id"], material["id"] + "#1")
        self.assertEqual(self.request("materials_list", {})["courses"], [
            {"id": course, "name": "Алгебра порядка"},
        ])

    def test_same_title_courses_can_be_selected_independently_on_import(self):
        _, first = self.subject()
        _, second = self.subject()
        with self.assertRaises(AccountError) as ambiguous:
            self.request("apply_calendar", {"changes": [{"action": "create", "lesson": self.lesson}]})
        self.assertEqual(ambiguous.exception.code, "course_choice_required")
        changes = [{"action": "create", "lesson": {**self.lesson, "courseId": course}}
                   for course in (first, second)]
        self.assertEqual(self.request("apply_calendar", {"changes": changes}), {"applied": 2, "skipped": 0})
        self.assertEqual(self.request("apply_calendar", {"changes": changes}), {"applied": 0, "skipped": 2})
        rows = self.catalog.get_schedule(day="2026-12-05")
        self.assertEqual({row["course_id"] for row in rows}, {first, second})

    def test_legacy_link_preserves_document_identity_and_is_owner_scoped(self):
        subject, course = self.subject("Теория отношений")
        legacy = "personal:" + self.lesson["course"]
        with connect(self.dsn) as db:
            db.execute("""
                INSERT INTO calendar_edits (owner,id,revision,course_name,group_code,starts_at,ends_at)
                VALUES (%s,%s,1,%s,%s,%s,%s)
            """, (self.owner, "personal:" + str(uuid4()), self.lesson["course"],
                  self.lesson["group"], self.lesson["start"], self.lesson["end"]))
        material = self.upload(legacy)
        other, token = self.store.request("account")
        foreign = str(uuid4())
        self.store.request("create_subject", token, {"id": foreign, "name": self.lesson["course"]},
                           other["profile"]["id"])
        with self.assertRaises(AccountError) as denied:
            self.request("link_calendar_course", {"courseId": legacy, "subjectId": foreign})
        self.assertEqual(denied.exception.status, 404)
        link = {"courseId": legacy, "subjectId": subject}
        self.assertEqual(self.request("link_calendar_course", link), {"courseId": course})
        self.assertEqual(self.request("link_calendar_course", link), {"courseId": course})
        lesson, = self.catalog.get_schedule(day="2026-12-05")
        self.assertEqual(lesson["course_id"], course)
        self.assertEqual(self.request("materials_detail", {"id": material["id"]})["material"]["courseId"], course)
        self.assertEqual(self.catalog.get_source(material["id"] + "#1")["course_id"], course)
        options = self.request("materials_list", {})["courses"]
        self.assertEqual([option["id"] for option in options], [course])

    def test_import_retry_after_link_does_not_restore_a_moved_lesson(self):
        subject, canonical = self.subject()
        legacy = "personal:" + self.lesson["course"]
        with connect(self.dsn) as db:
            db.execute("""
                INSERT INTO calendar_edits (owner,id,revision,course_name,group_code,starts_at,ends_at)
                VALUES (%s,%s,1,%s,%s,%s,%s)
            """, (self.owner, "personal:" + str(uuid4()), self.lesson["course"], self.lesson["group"],
                  "2026-12-06T09:00:00+09:00", "2026-12-06T10:00:00+09:00"))
        changes = [{"action": "create", "lesson": {**self.lesson, "courseId": legacy}}]
        self.assertEqual(self.request("apply_calendar", {"changes": changes})["applied"], 1)
        original, = self.catalog.get_schedule(day="2026-12-05")
        self.request("save_lesson", {
            **original, "courseId": legacy, "start": "2026-12-05T13:00:00+09:00",
            "end": "2026-12-05T14:30:00+09:00",
        })
        self.request("link_calendar_course", {"courseId": legacy, "subjectId": subject})
        changes = [{"action": "create", "lesson": {**self.lesson, "courseId": canonical}}]
        self.assertEqual(self.request("apply_calendar", {"changes": changes})["skipped"], 1)
        current, = self.catalog.get_schedule(day="2026-12-05")
        self.assertEqual((current["id"], current["start"]), (original["id"], "2026-12-05T13:00:00+09:00"))

    def test_explicit_catalog_import_respects_tombstone_from_old_release(self):
        seed_demo(self.dsn)
        name = "Базы данных"
        course = "db"
        key = ["calendar/create/v1", self.owner, name.casefold(), self.lesson["group"].casefold(), self.lesson["start"]]
        old_id = "personal:" + str(uuid5(NAMESPACE_URL, json.dumps(key)))
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_access VALUES (%s, %s)", (self.owner, course))
            db.execute("INSERT INTO calendar_edits (owner,id,revision,deleted) VALUES (%s,%s,2,true)",
                       (self.owner, old_id))
        changes = [{"action": "create", "lesson": {**self.lesson, "course": name, "courseId": course}}]
        self.assertEqual(self.request("apply_calendar", {"changes": changes}), {"applied": 0, "skipped": 1})
        self.assertEqual(self.catalog.get_schedule(day="2026-12-05", course_id=course), [])

    def test_retained_calendar_lesson_does_not_inherit_same_title_private_course_after_revocation(self):
        private_id = "personal:" + str(uuid4())
        self.request("save_lesson", {**self.lesson, "id": private_id, "revision": 0})
        private, = self.catalog.get_schedule(day="2026-12-05")
        self.upload(private["course_id"])
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_courses (id,name) VALUES ('math-shared',%s)", (self.lesson["course"],))
            db.execute("INSERT INTO catalog_course_access VALUES (%s, 'math-shared')", (self.owner,))
        shared_id = "personal:" + str(uuid4())
        self.request("save_lesson", {
            **self.lesson, "id": shared_id, "revision": 0, "courseId": "math-shared", "group": "М-32",
        })
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s", (self.owner,))
        retained, = self.catalog.get_schedule(day="2026-12-05", group="М-32")
        self.assertEqual(self.catalog.search_course(course_id=retained["course_id"], query="Хассе"), [])
        self.request("save_lesson", {**retained, "courseId": retained["course_id"], "room": "404"})
        edited, = self.catalog.get_schedule(day="2026-12-05", group="М-32")
        self.assertEqual(edited["course_id"], retained["course_id"])
        self.assertNotEqual(edited["course_id"], private["course_id"])


class CourseMigrationTests(unittest.TestCase):
    def test_upgrade_preserves_ambiguity_and_brings_forward_unmatched_courses(self):
        dsn = isolated_database(self)
        migration_dir = Path(__file__).resolve().parents[1] / "teaching_assistant" / "migrations"
        previous = [path for path in migration_dir.glob("[0-9][0-9][0-9]_*.sql") if path.name < "012"]
        with patch("teaching_assistant.db.Path") as path:
            path.return_value.with_name.return_value.glob.return_value = previous
            migrate(dsn)
        store = AccountStore(dsn)
        profile, token = store.request("account")
        owner = profile["profile"]["id"]
        existing = uuid4()
        with connect(dsn) as db:
            db.execute("INSERT INTO subjects(id,owner,name) VALUES (%s,%s,%s)", (existing, owner, "Теория   графов"))
            for name in ("Теория графов", "Численные методы"):
                db.execute("""
                    INSERT INTO calendar_edits(owner,id,revision,course_name,group_code,starts_at,ends_at)
                    VALUES (%s,%s,1,%s,'М-31','2026-12-05 09:00+09','2026-12-05 10:30+09')
                """, (owner, "personal:" + str(uuid4()), name))
        migrate(dsn)
        catalog = PostgresCatalog(dsn, token)
        courses = {lesson["course"]: lesson["course_id"] for lesson in catalog.get_schedule(day="2026-12-05")}
        self.assertEqual(courses["Теория графов"], "personal:Теория графов")
        imported = courses["Численные методы"]
        self.assertTrue(imported.startswith("subject:"))
        self.assertEqual(catalog.canonical_course("personal:Численные методы"), imported)
        migrate(dsn)
        self.assertEqual(catalog.canonical_course("personal:Численные методы"), imported)
