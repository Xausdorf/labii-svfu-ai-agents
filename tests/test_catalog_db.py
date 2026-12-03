import unittest
from datetime import date
from email.message import Message
from functools import cached_property
from secrets import token_urlsafe
from unittest.mock import patch

import psycopg

from pg_fixture import isolated_database
from teaching_assistant.accounts import AccountStore, session_key
from teaching_assistant.catalog_db import PostgresCatalog, seed_demo
from teaching_assistant.courses import Catalog
from teaching_assistant.db import connect, migrate
from teaching_assistant.demo import DATA_DIR
from teaching_assistant.provision_demo import provision_demo
from teaching_assistant.web import Handler, workspace


class PostgresCatalogTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)

    @cached_property
    def jury(self):
        password = token_urlsafe(16)
        provision_demo(self.dsn, password)
        accounts = AccountStore(self.dsn)
        _, token = accounts.request("account")
        _, token = accounts.request("login", token, {"login": "demo", "password": password})
        return PostgresCatalog(self.dsn, token)

    def test_seed_preserves_provenance_and_manual_edits_on_rerun(self):
        seed_demo(self.dsn)
        fixture = Catalog(DATA_DIR, {"analytics", "db"})
        self.assertCountEqual(self.jury.list_courses(), fixture.list_courses())
        self.assertCountEqual(self.jury.list_materials(), fixture.list_materials())
        for selection in ({"day": "2026-11-30", "days": 7}, {"day": "2026-12-02", "group": "пи-22"}):
            rows = self.jury.get_schedule(**selection)
            for row in rows:
                self.assertRegex(row.pop("id"), r"^catalog:\d+$")
                self.assertEqual(row.pop("revision"), 0)
            self.assertEqual(rows, fixture.get_schedule(**selection))
        for course in ("analytics", "db"):
            self.assertEqual(self.jury.search_course(course_id=course, query="sql JOIN"),
                             fixture.search_course(course_id=course, query="sql JOIN"))
        handout, = self.jury.search_course(course_id="db", query="SQL JOIN")
        self.assertIn(".sql", handout["text"])
        self.assertEqual(handout["source_id"], "db/practicum#practice-4")
        with connect(self.dsn) as db:
            db.execute("UPDATE catalog_sections SET content='Обновлённое описание' WHERE source_id='db/practicum#practice-4'")
            db.execute("UPDATE catalog_lessons SET room='А-301' WHERE course_id='db'")
        seed_demo(self.dsn)
        self.assertEqual(len(self.jury.list_materials()), 2)
        self.assertEqual(self.jury.search_course(course_id="db", query="описание")[0]["text"], "Обновлённое описание")
        lessons = self.jury.get_schedule(day="2026-11-30", days=7)
        self.assertEqual(len(lessons), 3)
        self.assertTrue(all(row["room"] == "А-301" for row in lessons if row["course_id"] == "db"))

    def test_find_topic_even_when_the_requested_fact_word_is_absent(self):
        seed_demo(self.dsn)
        for catalog in (self.jury, Catalog(DATA_DIR, {"db", "analytics"})):
            with self.subTest(catalog=type(catalog).__name__):
                result = catalog.search_course(course_id="db", query="SQL JOIN дедлайн")
                self.assertEqual([row["source_id"] for row in result], ["db/practicum#practice-4"])
                self.assertEqual({c["id"] for c in catalog.matching_material_courses("JOIN критерии")}, {"db", "analytics"})
                self.assertEqual({c["id"] for c in catalog.matching_material_courses("JOIN требования сдача")}, {"db", "analytics"})
                self.assertEqual(catalog.search_course(course_id="db", query="энтропия дедлайн"), [])
                self.assertEqual(catalog.search_course(course_id="db", query="дедлайн"), [])

    def test_visibility_follows_verified_unexpired_session_on_each_read(self):
        token, other_token = "a" * 43, "b" * 43
        with connect(self.dsn) as db:
            for profile, raw in [("teacher", token), ("other", other_token)]:
                db.execute("INSERT INTO profiles(id, display_name) VALUES (%s, %s)", (profile, profile))
                db.execute("INSERT INTO sessions(token_hash, owner, expires) VALUES (%s, %s, now() + interval '1 day')",
                           (session_key(raw), profile))
            db.execute("INSERT INTO catalog_courses(id, name) VALUES ('private', 'Физика')")
            db.execute("INSERT INTO catalog_course_access VALUES ('teacher', 'private')")
            db.execute("INSERT INTO catalog_groups VALUES ('Ф-11')")
            db.execute("INSERT INTO catalog_course_groups VALUES ('private', 'Ф-11')")
            db.execute("""INSERT INTO catalog_lessons(course_id, group_code, starts_at, ends_at, topic)
                          VALUES ('private', 'Ф-11', '2026-12-02T08:00+09:00', '2026-12-02T09:00+09:00', 'Оптика')""")
            db.execute("INSERT INTO catalog_documents VALUES ('private/doc', 'private', 'Лабораторная')")
            db.execute("INSERT INTO catalog_sections VALUES ('private/s1', 'private/doc', 'Оптика', 'Опишите опыт.')")

        handler = Handler.__new__(Handler)
        handler.headers = Message()
        handler.headers["X-Account-Id"] = "teacher"
        with patch("teaching_assistant.web.database_url", return_value=self.dsn):
            anonymous = handler.catalog()
            handler.headers["Cookie"] = "teaching_session=" + token
            teacher = handler.catalog()
        def assert_no_private_data(catalog):
            view = workspace(catalog, "2026-12-02")
            self.assertEqual([view["courses"], view["materials"], view["lessons"]], [[], [], []])
            self.assertEqual(catalog.get_next_lesson(after="2026-12-02T00:00:00+09:00"), [])
            with self.assertRaisesRegex(ValueError, "^Курс недоступен"):
                catalog.search_course(course_id="private", query="оптика")
        for denied in [anonymous, PostgresCatalog(self.dsn, other_token)]:
            assert_no_private_data(denied)
        self.assertEqual(teacher.get_schedule(day="2026-12-02", course_id="private")[0]["group"], "Ф-11")
        self.assertEqual(teacher.search_course(course_id="private", query="Оптика")[0]["source_id"], "private/s1")
        with connect(self.dsn) as db:
            db.execute("DELETE FROM catalog_course_access WHERE profile_id='teacher'")
        assert_no_private_data(teacher)
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_access VALUES ('teacher', 'private')")
            db.execute("UPDATE sessions SET expires=now() WHERE owner='teacher'")
        assert_no_private_data(teacher)

    def test_import_does_not_attach_demo_records_to_an_existing_private_course(self):
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_courses(id,name) VALUES ('db','Рабочий курс')")
        seed_demo(self.dsn)
        self.assertEqual([c["id"] for c in self.jury.list_courses()], ["analytics"])
        with connect(self.dsn) as db:
            self.assertEqual(db.execute("SELECT name,public_demo FROM catalog_courses WHERE id='db'").fetchone(),
                             {"name": "Рабочий курс", "public_demo": False})
            for table in ("catalog_course_groups", "catalog_lessons", "catalog_documents"):
                self.assertEqual(db.execute(f"SELECT count(*) AS n FROM {table} WHERE course_id='db'").fetchone()["n"], 0)

    def test_calendar_half_open_bounds_tied_next_lessons_and_referential_integrity(self):
        seed_demo(self.dsn)
        insert = """INSERT INTO catalog_lessons(course_id,group_code,starts_at,ends_at,topic)
                    VALUES ('db',%s,%s,%s,%s)"""
        with connect(self.dsn) as db:
            for end in ["2026-12-07T00:00+09:00", "2026-12-07T00:15+09:00"]:
                db.execute(insert, ("ИС-21", "2026-12-06T14:45Z", end, end))
        monday = date(2026, 12, 7)
        overnight, = self.jury.schedule_between(monday, monday)
        self.assertEqual((overnight["start"], overnight["end"]), ("2026-12-06T23:45:00+09:00", "2026-12-07T00:15:00+09:00"))
        self.assertEqual(self.jury.get_schedule(day=monday.isoformat()), [overnight])
        self.assertEqual(len(self.jury.get_next_lesson(after="2026-12-06T14:45Z", course_id="db")), 2)
        self.assertEqual(self.jury.schedule_between(date.max, date.max), [])
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), connect(self.dsn) as db:
            db.execute(insert, ("ПИ-22", "2026-12-06T14:45Z", "2026-12-07T00:15+09:00", "Группа другого курса"))
        with self.assertRaises(psycopg.errors.CheckViolation), connect(self.dsn) as db:
            db.execute(insert, ("ИС-21", "2026-12-06T14:45Z", "2026-12-06T14:45Z", "Нет длительности"))
