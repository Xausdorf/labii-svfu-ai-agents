import unittest
from uuid import uuid4

from pg_fixture import isolated_database
from teaching_assistant.accounts import AccountError, AccountStore
from teaching_assistant.catalog_db import PostgresCatalog, seed_demo
from teaching_assistant.db import connect, migrate
from teaching_assistant.harness import Call
from teaching_assistant.schedule_chat import describe_schedule


class CalendarEditsTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        seed_demo(self.dsn)
        self.store = AccountStore(self.dsn)
        profile, self.token = self.store.request("account")
        self.owner = profile["profile"]["id"]
        other_profile, self.other_token = self.store.request("account")
        self.other_owner = other_profile["profile"]["id"]
        self.calendar = PostgresCatalog(self.dsn, self.token)
        self.other = PostgresCatalog(self.dsn, self.other_token)
        with connect(self.dsn) as db:
            for owner in (self.owner, self.other_owner):
                db.execute("INSERT INTO catalog_course_access VALUES (%s, 'analytics')", (owner,))

    def mutate(self, action, data):
        return self.store.request(action, self.token, data, self.owner)[0]

    def test_create_retry_move_delete_and_owner_isolation(self):
        data = {"id": "personal:" + str(uuid4()), "revision": 0, "course": "Алгоритмы", "group": "ИВТ-3",
                "start": "2026-12-09T23:45:00+09:00", "end": "2026-12-10T00:15:00+09:00"}
        saved = self.mutate("save_lesson", data)
        self.assertEqual(saved, {"id": data["id"], "revision": 1})
        self.assertEqual(self.mutate("save_lesson", data), saved)
        lesson, = self.calendar.get_schedule(day="2026-12-10")
        self.assertEqual(lesson["id"], data["id"])
        reply, _ = describe_schedule(Call("get_schedule", {"day": "2026-12-10"}), [lesson])
        self.assertIn("09.12.2026 23:45–10.12.2026 00:15 · Алгоритмы, ИВТ-3", reply)
        self.assertNotIn("аудитория", reply)
        self.assertEqual(self.calendar.search_course(course_id=lesson["course_id"], query="лекция"), [])
        with self.assertRaises(ValueError):
            self.other.search_course(course_id=lesson["course_id"], query="лекция")
        self.assertEqual([c["group"] for c in self.calendar.list_courses() if c["name"] == "Алгоритмы"], ["ИВТ-3"])
        self.assertFalse(any(c["name"] == "Алгоритмы" for c in self.other.list_courses()))
        self.assertEqual(self.other.get_schedule(day="2026-12-10"), [])
        with self.assertRaises(AccountError) as missing:
            self.store.request("delete_lesson", self.other_token, saved, self.other_owner)
        self.assertEqual(missing.exception.status, 404)
        with self.assertRaises(AccountError) as changed:
            self.store.request("save_lesson", self.other_token, data, self.owner)
        self.assertEqual(changed.exception.code, "account_changed")
        with self.assertRaises(AccountError) as no_owner:
            self.store.request("save_lesson", self.token, data)
        self.assertEqual(no_owner.exception.code, "account_changed")

        moved = self.mutate("save_lesson", {**data, **saved, "start": "2026-12-13T11:00+09:00",
                                             "end": "2026-12-13T12:00+09:00"})
        self.assertEqual(self.calendar.get_schedule(day="2026-12-10"), [])
        nearest, = self.calendar.get_next_lesson(after="2026-12-09T00:00+09:00")
        self.assertEqual(nearest["start"], "2026-12-13T11:00:00+09:00")
        with self.assertRaises(AccountError) as stale:
            self.mutate("save_lesson", {**data, "room": "101"})
        self.assertEqual(stale.exception.code, "calendar_conflict")
        with self.assertRaises(AccountError) as stale_delete:
            self.mutate("delete_lesson", saved)
        self.assertEqual(stale_delete.exception.code, "calendar_conflict")
        deleted = self.mutate("delete_lesson", moved)
        self.assertEqual(self.mutate("delete_lesson", moved), deleted)
        self.assertEqual(self.calendar.get_next_lesson(after="2026-12-09T00:00+09:00"), [])
        with self.assertRaises(AccountError) as gone:
            self.mutate("save_lesson", data)
        self.assertEqual(gone.exception.code, "calendar_deleted")

    def test_catalog_edit_and_hide_are_private_even_when_moved_to_another_week(self):
        base, = self.calendar.get_schedule(day="2026-12-02", group="ПИ-22")
        edit = {**base, "start": "2026-12-11T16:00+09:00", "end": "2026-12-11T17:10+09:00",
                "room": "200", "group": "ПИ-25"}
        ref = self.mutate("save_lesson", edit)
        self.assertEqual(self.calendar.get_schedule(day="2026-12-02", group="ПИ-22"), [])
        self.assertEqual(self.other.get_schedule(day="2026-12-02", group="ПИ-22"), [base])
        self.assertEqual(self.other.get_schedule(day="2026-12-11"), [])
        edited, = self.calendar.get_schedule(day="2026-12-07", days=7, group="пи-25")
        self.assertEqual((edited["id"], edited["revision"], edited["course_id"], edited["room"]),
                         (base["id"], 1, "analytics", "200"))
        self.assertEqual(self.calendar.get_next_lesson(after="2026-12-10T00:00+09:00"), [edited])
        self.mutate("delete_lesson", ref)
        self.assertEqual(self.calendar.get_schedule(day="2026-12-02", group="ПИ-22"), [])
        self.assertEqual(self.calendar.get_schedule(day="2026-12-11"), [])
        self.assertEqual(self.other.get_schedule(day="2026-12-02", group="ПИ-22"), [base])

    def test_revoked_course_blocks_existing_edits_and_mutation_by_reference(self):
        with connect(self.dsn) as db:
            db.execute("UPDATE catalog_courses SET public_demo=false WHERE id='db'")
            db.execute("INSERT INTO catalog_course_access VALUES (%s,'db')", (self.owner,))
        base, = self.calendar.get_schedule(day="2026-12-02", course_id="db")
        saved = self.mutate("save_lesson", {**base, "group": "Особая группа", "start": "2026-12-12T09:00+09:00",
                                             "end": "2026-12-12T10:00+09:00"})
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s", (self.owner,))
        self.assertEqual(self.calendar.get_schedule(day="2026-12-12"), [])
        self.assertFalse(any(row["group"] == "Особая группа" for row in self.calendar.list_courses()))
        with self.assertRaises(AccountError) as forbidden:
            self.mutate("delete_lesson", saved)
        self.assertEqual(forbidden.exception.code, "lesson_unavailable")

    def test_existing_edit_to_formerly_public_example_remains_private_and_editable(self):
        lesson, = self.calendar.get_schedule(day="2026-12-02", course_id="analytics")
        saved = self.mutate("save_lesson", {**lesson, "room": "Моя аудитория"})
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id=%s", (self.owner,))
        own, = self.calendar.get_schedule(day="2026-12-02")
        self.assertEqual(own["room"], "Моя аудитория")
        self.assertEqual(self.calendar.list_materials(), [])
        self.assertNotEqual(self.other.get_schedule(day="2026-12-02")[0]["room"], own["room"])
        self.mutate("delete_lesson", saved)
        self.assertEqual(self.calendar.get_schedule(day="2026-12-02"), [])

    def test_calendar_validates_times_and_versions(self):
        base, = self.calendar.get_schedule(day="2026-12-02", group="ПИ-22")
        for bad in ({"end": base["start"]}, {"start": "2026-12-02T12:00"}, {"course": " "},
                    {"revision": True}, {"group": "x"*81}, {"id": "catalog:999999999999999999999"}):
            with self.subTest(bad=bad), self.assertRaises(AccountError):
                self.mutate("save_lesson", {**base, **bad})
