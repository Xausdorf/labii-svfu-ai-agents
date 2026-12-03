from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from uuid import uuid4

from pg_fixture import isolated_database
from teaching_assistant.account_errors import AccountError
from teaching_assistant.accounts import AccountStore
from teaching_assistant.catalog_db import PostgresCatalog, seed_demo
from teaching_assistant.db import connect, migrate


class CalendarBatchTests(TestCase):
    def setUp(self):
        dsn = isolated_database(self)
        migrate(dsn)
        seed_demo(dsn)
        self.store = AccountStore(dsn)
        profile, self.token = self.store.request("account")
        self.owner = profile["profile"]["id"]
        self.catalog = PostgresCatalog(dsn, self.token)
        self.lesson = {"course": "Механика", "group": "ИВТ-22", "room": "210",
                       "start": "2026-12-08T10:00:00+09:00", "end": "2026-12-08T11:30:00+09:00"}

    def apply(self, *changes):
        return self.store.request("apply_calendar", self.token, {"changes": list(changes)}, self.owner)[0]

    def test_import_is_atomic_deduplicated_and_account_scoped(self):
        change = {"action": "create", "lesson": self.lesson}
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(lambda _: self.apply(change), range(2)))
        self.assertCountEqual(results, [{"applied": 1, "skipped": 0}, {"applied": 0, "skipped": 1}])
        base, = self.catalog.get_schedule(day="2026-12-08")
        elsewhere = {**self.lesson, "start": "2026-12-10T14:00+09:00", "end": "2026-12-10T15:30+09:00"}
        with self.assertRaises(AccountError) as conflict:
            self.apply({"action": "create", "lesson": elsewhere},
                       {"action": "update", "lesson": {**base, "revision": 9, "room": "105"}})
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(self.catalog.get_schedule(day="2026-12-10"), [])
        self.assertEqual(self.apply({"action": "update", "lesson": {**base, **elsewhere}})["applied"], 1)
        self.assertEqual(self.apply(change)["skipped"], 1)
        self.assertFalse(self.catalog.get_schedule(day="2026-12-08"))
        moved, = self.catalog.get_schedule(day="2026-12-10")
        self.assertEqual(moved["id"], base["id"])
        self.assertEqual(self.apply({"action": "delete", "lesson": moved})["applied"], 1)
        self.assertEqual(self.apply({"action": "delete", "lesson": moved})["skipped"], 1)
        self.assertEqual(self.apply(change)["skipped"], 1)
        self.assertFalse(self.catalog.get_schedule(day="2026-12-10"))
        second, cookie = self.store.request("account")
        other = second["profile"]["id"]
        self.assertEqual(self.store.request("apply_calendar", cookie, {"changes": [change]}, other)[0]["applied"], 1)
        with self.assertRaises(AccountError):
            self.store.request("apply_calendar", cookie, {"changes": [change]}, self.owner)
        with self.assertRaises(AccountError):
            self.catalog.calendar_display_name(other)

    def test_import_detects_manually_created_and_catalog_entries(self):
        with connect(self.store.dsn) as db:
            db.execute("INSERT INTO catalog_course_access VALUES (%s, 'db')", (self.owner,))
        original, = self.catalog.get_schedule(day="2026-12-02", group="ИС-21")
        self.assertEqual(self.apply({"action": "create", "lesson": original})["skipped"], 1)
        self.store.request("save_lesson", self.token, {**self.lesson, "id": f"personal:{uuid4()}", "revision": 0}, self.owner)
        identical = {**self.lesson, "course": "  механика", "start": "2026-12-08T01:00Z"}
        self.assertEqual(self.apply({"action": "create", "lesson": identical})["skipped"], 1)
        with self.assertRaises(AccountError) as conflict:
            self.apply({"action": "create", "lesson": {**identical, "room": "209"}})
        self.assertEqual(conflict.exception.status, 409)
        with self.assertRaises(AccountError) as missing:
            self.apply({"action": "update", "lesson": {**self.lesson, "id": f"personal:{uuid4()}", "revision": 0}})
        self.assertEqual(missing.exception.status, 404)
