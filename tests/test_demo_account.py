import unittest
from secrets import token_urlsafe

from pg_fixture import isolated_database
from teaching_assistant.accounts import AccountError, AccountStore
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import connect, migrate
from teaching_assistant.provision_demo import provision_demo
from teaching_assistant.web import workspace


class DemoAccountTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        self.guest, self.token = self.store.request("account")
        self.password = token_urlsafe(24)
        self.credentials = {"login": "demo", "password": self.password}

    def test_jury_login_starts_with_course_data_and_an_empty_chat_history(self):
        self.assertTrue(provision_demo(self.dsn, self.password))
        guest_owner = self.guest["profile"]["id"]
        private, _ = self.store.request("save", self.token, {"id": "private", "title": "Гостевой урок",
            "messages": [{"role": "user", "text": "Черновик"}]}, guest_owner)
        jury, token = self.store.request("login", self.token, self.credentials, guest_owner)
        profile = jury["profile"]
        self.assertTrue(profile["demo"])
        self.assertFalse(profile["guest"])
        self.assertEqual(jury["chats"], [])
        catalog = PostgresCatalog(self.dsn, token)
        self.assertEqual(workspace(catalog, clock_mode="demo")["now"], "2026-12-02T08:00:00+09:00")
        week = catalog.get_schedule(day="2026-11-30", days=7)
        self.assertEqual([(r["course"], r["group"], r["topic"], r["kind"], r["room"], r["start"], r["end"][11:16])
                          for r in week], [
            ("Базы данных", "ИС-21", "SQL JOIN", "практика", "А-305", "2026-12-02T09:00:00+09:00", "10:30"),
            ("Анализ данных", "ПИ-22", "SQL JOIN", "практика", "Б-204", "2026-12-02T11:00:00+09:00", "12:30"),
            ("Базы данных", "ИС-21", "Агрегация", "практика", "А-305", "2026-12-04T14:00:00+09:00", "15:30"),
        ])
        with connect(self.dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) AS n FROM homework_assignments WHERE owner=%s AND published_at IS NOT NULL",
                                        (profile["id"],)).fetchone()["n"], 0)
            db.execute("INSERT INTO catalog_courses(id,name) VALUES ('private','Рабочий курс')")
            db.execute("INSERT INTO catalog_course_access VALUES (%s, 'private')", (profile["id"],))
        self.assertEqual({course["id"] for course in catalog.list_courses()}, {"db", "analytics"})
        self.assertEqual(catalog.request_profile(profile["id"]), {"guest": False, "demo": True})
        with self.assertRaises(AccountError) as changed:
            catalog.request_profile(guest_owner)
        self.assertEqual(changed.exception.code, "account_changed")

        conversation, _ = self.store.request("save", token, {"id": "jury-chat", "title": "Вопрос",
            "messages": [{"role": "user", "text": "Расписание"}]}, profile["id"])
        self.assertFalse(provision_demo(self.dsn, token_urlsafe(24)))
        guest, guest_token = self.store.request("logout", token, {}, profile["id"])
        self.assertFalse(guest["profile"]["demo"])
        self.assertEqual(guest["chats"], [private["chat"]])
        self.assertEqual(catalog.request_profile(), {"guest": True, "demo": False})
        self.assertEqual(catalog.list_courses(), [])
        returned, _ = self.store.request("login", guest_token, self.credentials)
        self.assertEqual(returned["chats"], [conversation["chat"]])

    def test_reserved_login_rejects_registration_and_body_cannot_create_demo_membership(self):
        for login in ("demo", "DeMo"):
            with self.assertRaises(AccountError) as reserved:
                self.store.request("register", self.token, {**self.credentials, "login": login, "displayName": "Гость"})
            self.assertEqual(reserved.exception.code, "login_taken")
        provision_demo(self.dsn, self.password)
        registered, token = self.store.request("register", self.token, {**self.credentials, "login": "teacher",
            "displayName": "demo", "demo": True})
        self.assertFalse(registered["profile"]["demo"])
        teacher = PostgresCatalog(self.dsn, token)
        self.assertEqual(teacher.request_profile(registered["profile"]["id"]), {"guest": False, "demo": False})
        for catalog in (teacher, PostgresCatalog(self.dsn)):
            self.assertEqual(catalog.list_courses(), [])
            self.assertEqual(catalog.get_schedule(day="2026-12-02"), [])
            self.assertEqual(catalog.list_materials(), [])
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_access VALUES (%s, 'db')", (registered["profile"]["id"],))
        self.assertEqual({c["id"] for c in teacher.list_courses()}, {"db"})

    def test_existing_regular_account_with_reserved_name_is_never_promoted(self):
        with connect(self.dsn) as db:
            db.execute("INSERT INTO profiles(id,login,display_name,password_hash) VALUES ('old','demo','Имя','legacy')")
        with self.assertRaisesRegex(AccountError, "обычной учётной записью"):
            provision_demo(self.dsn, self.password)
        with connect(self.dsn) as db:
            self.assertEqual(db.execute("SELECT id,password_hash FROM profiles WHERE login='demo'").fetchone(),
                             {"id": "old", "password_hash": "legacy"})
            self.assertFalse(db.execute("SELECT 1 FROM demo_accounts").fetchall())
